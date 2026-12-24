"""Envoi des runs au fil de l'eau : un petit fichier par lot de runs terminés, écrit sur le partage toutes les heures (ADR 0020 pour le
partage en clair ; conception : `docs/superpowers/specs/2026-12-12-envoi-par-run-design.md`).

    runs/<pc>/000001.db.gz     petite base SQLite au schéma complet, qui ne contient que ces runs et ce qui en dépend
    runs/<pc>/000001.json      écrit EN DERNIER : empreinte, taille, runs, champions, repères des registres, fichiers joints

Pourquoi : la publication complète réécrit 8 Go et refuse de tourner pendant un entraînement ou tant que le partage n'est pas fusionné.
Le 12/12/2026, 2 341 runs terminés n'existaient que sur un PC. Un lot ne fait que LIRE la base locale : il part pendant un entraînement.

Ce qui est déjà parti se lit sur le partage (photo complète + `.json` de tous les PC), pas dans un état local : un envoi coupé, un état
perdu ou une base restaurée se réparent tout seuls. Chaque PC n'écrit que dans SON dossier ; un lot n'est jamais réécrit ni supprimé.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import sqlite3
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from patrick.core import settings as settings_mod
from patrick.sync import core
from patrick.sync import merge as sync_merge
from patrick.sync import tree as sync_tree

FORMAT = 1
DIR = "runs"
KEY_SYNC_PACKETS = "sync_packets"
MAX_RUNS = 50                            # par lot ; 180 runs fusionnés d'un coup bloquaient 13 s les autres écritures, PATRICK en tolère 30
MAX_REGISTER_ROWS = 20_000               # par lot et par registre : le premier envoi en compte 600 000, l'autre PC les écrira par petites transactions
REGISTERS_ALONE_HOURS = 24               # sans run ni champion nouveau, les registres (journal des prédictions...) partent une fois par jour
NO_JOB_MARGIN_HOURS = 1                  # un run sans `job` (ligne de commande) : délai après sa fin, le duel des champions peut encore le supprimer
CACHE_NAME = "sync_packets_cache.json"
NAME_RE = re.compile(r"(\d{6})\.(?:json|db\.gz)")


class PacketRefused(core.SyncError):
    """Le lot contient le nom d'utilisateur du PC. `selection` : ce qu'il portait, `tables` : où le nom a été trouvé."""

    def __init__(self, leak: core.UsernameLeak, selection: Selection):
        self.selection, self.tables = selection, leak.tables
        super().__init__(str(leak))


@dataclass
class Shared:
    """Ce que le partage contient déjà. `marks` et `last_at` : ceux du dernier lot de CE PC."""
    runs: set[str] = field(default_factory=set)
    jobs: set[str] = field(default_factory=set)
    champions: set[tuple] = field(default_factory=set)             # (cible, horizon, run, date de promotion)
    marks: dict[str, list] = field(default_factory=dict)           # registre -> [plus grande clé partie, témoin de cette ligne]
    last_at: str | None = None
    last_number: int = 0                                           # plus grand numéro pris, lots coupés compris
    previous: int = 0                                              # dernier lot entier, celui que le suivant annonce

    def add(self, meta: dict) -> None:
        self.runs.update(meta["runs"])
        self.jobs.update(meta["jobs"])
        self.champions.update(_champion_key(c) for c in meta["champions"])


@dataclass
class Selection:
    runs: list[str]
    jobs: list[str]
    champions: list[dict]
    registers: dict[str, int]                                      # registre -> clé après laquelle recopier (0 : tout)

    @property
    def empty(self) -> bool:
        return not (self.runs or self.jobs or self.champions or self.registers)


@dataclass
class Packet:
    selection: Selection
    meta: dict
    files: list[tuple[Path, str]]                                  # modèles et cours à joindre : (fichier local, chemin dans le partage)


def enabled() -> bool:
    return bool(settings_mod.load().get(KEY_SYNC_PACKETS))


# --------------------------------------------------------------------------
# Choix de ce qui part
# --------------------------------------------------------------------------

def _champion_key(c: dict) -> tuple:
    return (c["target"], int(c["horizon"]), c["run_id"], c["promoted_at"])


def waiting_runs(conn: sqlite3.Connection, schema: str, shared: Shared) -> list[str]:
    """Runs terminés jamais publiés, du plus ancien au plus récent. Un run est « done » AVANT le duel des champions, qui peut encore le
    supprimer ou le changer en ombre (`pipeline/engine.py`) : il n'est pris qu'une fois son `job` fini."""
    rows = conn.execute(
        f"SELECT r.run_id FROM {schema}.run r LEFT JOIN {schema}.job j ON j.job_id = r.job_id "
        "WHERE r.status IN ('done', 'failed') AND CASE WHEN j.job_id IS NULL "
        "THEN COALESCE(r.finished_at, r.started_at) <= datetime('now', ?) ELSE j.status NOT IN ('queued', 'running') END "
        "ORDER BY COALESCE(r.finished_at, r.started_at), r.run_id", (f"-{NO_JOB_MARGIN_HOURS} hours",))
    return [run_id for (run_id,) in rows if run_id not in shared.runs]


def _jobs_to_send(conn: sqlite3.Connection, schema: str, shared: Shared, runs: list[str], limit: int, skip: set[str]) -> list[str]:
    """Les `job` des runs du lot ou, s'il n'y a plus de run à envoyer, les `job` finis sans run : un entraînement par renforcement n'a pas de
    ligne `run`, son résultat est dans `job.result_json`. Celui dont un run reste à envoyer partira avec lui."""
    chosen = set(runs)
    of_batch: list[str] = []
    held: set[str] = set()
    for run_id, job_id in conn.execute(f"SELECT run_id, job_id FROM {schema}.run WHERE job_id IS NOT NULL"):
        if run_id in chosen:
            of_batch.append(job_id)
        elif run_id not in shared.runs:
            held.add(job_id)
    if runs:
        return sorted(set(of_batch) - shared.jobs)
    finished = conn.execute(f"SELECT job_id FROM {schema}.job WHERE status IN ('done', 'error') ORDER BY finished_at, job_id")
    return [j for (j,) in finished if j not in shared.jobs and j not in held and j not in skip][:limit]


def _registers_to_send(conn: sqlite3.Connection, schema: str, shared: Shared) -> tuple[dict[str, int], bool]:
    """Registres qui ont des lignes au-delà du dernier lot, et s'il en reste assez pour remplir un lot. Si la ligne du repère n'est plus la
    même (base restaurée ou remplacée, numéros repartis en arrière), tout repart : la réception dédoublonne."""
    out, full = {}, False
    for table, (key, witness) in sync_merge.REGISTERS.items():
        start = 0
        if mark := shared.marks.get(table):
            row = conn.execute(f"SELECT {witness} FROM {schema}.{table} WHERE {key} = ?", (mark[0],)).fetchone()
            if row is not None and row[0] == mark[1]:
                start = int(mark[0])
        waiting = conn.execute(f"SELECT COUNT(*) FROM (SELECT 1 FROM {schema}.{table} s {_register_where(table, start)} LIMIT ?)",
                               (MAX_REGISTER_ROWS,)).fetchone()[0]
        if waiting:
            out[table] = start
        full = full or waiting >= MAX_REGISTER_ROWS
    return out, full


def _register_where(table: str, start: int) -> str:
    where = f"WHERE s.{sync_merge.REGISTERS[table][0]} > {int(start)}"
    # Journal des prédictions : chaque PC ne publie que SA chaîne, jamais celle qu'il a reçue de l'autre.
    return where + (" AND s.imported_from IS NULL" if table == "prediction_journal" else "")


def _registers_alone_too_soon(shared: Shared) -> bool:
    if not shared.last_at:
        return False
    try:
        return datetime.now(UTC) - datetime.fromisoformat(shared.last_at) < timedelta(hours=REGISTERS_ALONE_HOURS)
    except ValueError:
        return False


def select(conn: sqlite3.Connection, schema: str, shared: Shared, limit: int = MAX_RUNS,
           skip: Iterable[str] = ()) -> Selection:
    """Contenu du prochain lot. `schema` : celui de la base locale dans `conn` ; `skip` : runs et `job` refusés pendant ce passage."""
    skip = set(skip)
    runs = [r for r in waiting_runs(conn, schema, shared) if r not in skip][:limit]
    jobs = _jobs_to_send(conn, schema, shared, runs, limit, skip)
    known = shared.runs.union(runs)
    keys = ("target", "horizon", "run_id", "promoted_at", "reason", "holdout_f1_dir")
    champions = [dict(zip(keys, row, strict=True)) for row in conn.execute(
        f"SELECT {', '.join(keys)} FROM {schema}.champion ORDER BY promoted_at, target, horizon")]
    # Un champion voyage avec son run ou après lui ; celui d'un run pas encore parti attend ce run.
    champions = [c for c in champions if c["run_id"] in known and _champion_key(c) not in shared.champions]
    registers, full = _registers_to_send(conn, schema, shared)
    if not (runs or jobs or champions or full) and _registers_alone_too_soon(shared):
        registers = {}
    return Selection(runs, jobs, champions, registers)


# --------------------------------------------------------------------------
# Construction d'un lot
# --------------------------------------------------------------------------

def _copy_selection(conn: sqlite3.Connection, sel: Selection) -> dict[str, int]:
    """Recopie la sélection de `src` vers `main` ; lignes copiées par table (les champions n'y sont pas, voir `build`)."""
    for (table,) in conn.execute("SELECT name FROM main.sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'").fetchall():
        if table != "schema_version":                        # lignes semées par les migrations (`excluded_symbol`) : elles ne viennent pas d'ici
            conn.execute(f'DELETE FROM main."{table}"')
    for name, ids in (("_runs", sel.runs), ("_jobs", sel.jobs)):
        conn.execute(f"CREATE TEMP TABLE {name} (id TEXT PRIMARY KEY)")
        conn.executemany(f"INSERT INTO {name} VALUES (?)", [(i,) for i in ids])
    of_runs = "WHERE s.run_id IN (SELECT id FROM temp._runs)"
    of_snapshots = "WHERE s.snapshot_id IN (SELECT snapshot_id FROM src.run WHERE run_id IN (SELECT id FROM temp._runs))"
    of_trials = "WHERE s.trial_id IN (SELECT trial_id FROM src.trial WHERE run_id IN (SELECT id FROM temp._runs))"
    plan = {"snapshot": of_snapshots, "data_quality_issue": of_snapshots, "job": "WHERE s.job_id IN (SELECT id FROM temp._jobs)",
            "run": of_runs, "trial": of_runs, **dict.fromkeys(sync_merge.TRIAL_KEYED, of_trials),
            **dict.fromkeys((*sync_merge.RUN_KEYED, *sync_merge.RUN_SERIAL), of_runs),
            **{table: f"{_register_where(table, start)} ORDER BY s.{sync_merge.REGISTERS[table][0]} LIMIT {MAX_REGISTER_ROWS}"
               for table, start in sel.registers.items()}}
    return {table: core._copy_table(conn, table, where) for table, where in plan.items()}


def _new_marks(conn: sqlite3.Connection, sel: Selection, shared: Shared) -> dict[str, list]:
    marks = dict(shared.marks)
    for table in sel.registers:
        key, witness = sync_merge.REGISTERS[table]
        row = conn.execute(f"SELECT {key}, {witness} FROM main.{table} ORDER BY {key} DESC LIMIT 1").fetchone()
        if row is not None:
            marks[table] = list(row)
    return marks


def _cited_prices(store_root: str, snapshot_ids: set[str]) -> tuple[list[tuple[Path, str]], dict, list[str]]:
    """Fichiers de cours que citent des runs (`run.snapshot_id`, le seul qu'un run relit : `analysis/frames.load_levels`,
    `data/ingest.load_snapshot`). Retourne (fichiers à publier, entrées d'index aux chemins relatifs, identifiants sans fichier ici).

    Le fichier se trouve par son nom (`<jour>__<reste>` -> `snapshot=<jour>/<reste>.parquet`, `data/store.py`), pas par l'index : le
    13/12/2026, 27 des 862 fichiers cités n'y avaient plus de ligne, alors qu'ils étaient bien sur le disque."""
    from patrick.data.store import DataStore, snapshot_rel  # ce module charge pandas

    root = Path(store_root)
    files: list[tuple[Path, str]] = []
    rels: dict[str, str] = {}
    for snapshot_id in sorted(snapshot_ids):
        rel = snapshot_rel(snapshot_id)
        if (root / rel).is_file():
            rels[snapshot_id] = rel
            files.append((root / rel, f"store/{rel}"))
    index: dict = {}
    if rels:
        for key, value in DataStore(str(root)).info().items():
            entries = [{**e, "path": rels[e["snapshot_id"]]} for e in value.get("snapshots", []) if e["snapshot_id"] in rels]
            if entries:
                index[key] = {**value, "snapshots": entries}
    return files, index, sorted(snapshot_ids - rels.keys())


def build(db_path: str, work: Path, shared: Shared, *, models_roots: list[str], store_root: str, limit: int = MAX_RUNS,
          skip: Iterable[str] = ()) -> Packet | None:
    """Construit dans `work` la base du prochain lot, ou None s'il n'y a rien à envoyer. Lecture seule sur `db_path`, en une transaction :
    le lot montre un seul instant de la base. Les champions sont dans `meta`, pas dans la table `champion` : promu après le départ de son
    run, un champion y pointerait vers un run absent du lot. Lève `PacketRefused` si le nom d'utilisateur du PC y figure."""
    with core._export_connection(db_path, work) as conn:
        sel = select(conn, "src", shared, limit, skip)
        if sel.empty:
            return None
        rows = _copy_selection(conn, sel)
        marks = _new_marks(conn, sel, shared)
    copy = sqlite3.connect(work)
    try:
        files, models, missing = core._collect_models_by_content(copy, models_roots)
        try:
            core._check_username(copy)
        except core.UsernameLeak as leak:
            raise PacketRefused(leak, sel) from leak
        snapshots = {s for (s,) in copy.execute("SELECT DISTINCT snapshot_id FROM run")}
        version = copy.execute("SELECT COALESCE(MAX(version), 0) FROM schema_version").fetchone()[0]
    finally:
        copy.close()
    prices, index, absent = _cited_prices(store_root, snapshots)
    meta = {"format": FORMAT, "schema_version": version, "runs": sel.runs, "jobs": sel.jobs, "champions": sel.champions, "marks": marks,
            "rows": {table: n for table, n in rows.items() if n}, "models": {"included": len(models), "missing": missing},
            "store": {"files": len(prices), "missing": absent}, "store_index": index}
    return Packet(sel, meta, [*files, *prices])


# --------------------------------------------------------------------------
# Ce qui est déjà sur le partage
# --------------------------------------------------------------------------

def _cache_path() -> Path:
    return core.state_path().with_name(CACHE_NAME)


def _load_cache(folder: str) -> dict:
    """Ce que les fichiers du partage (jamais réécrits) ont déjà appris à ce PC, pour ne pas tous les relire chaque heure. Se refait tout
    seul : le perdre ou changer de dossier ne coûte qu'une relecture."""
    try:
        data = json.loads(_cache_path().read_text(encoding="utf-8"))
        if data["folder"] == str(folder):
            return {"folder": str(folder), "share": dict(data["share"]), "packets": dict(data["packets"])}
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return {"folder": str(folder), "share": {}, "packets": {}}


def _save_cache(cache: dict) -> None:
    path = _cache_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(cache), encoding="utf-8")
    os.replace(tmp, path)


def _full_share(folder: str, known: dict) -> dict:
    """Runs, `job` et champions de la photo complète du partage : `{"sha", "runs", "jobs", "champions"}`, `{}` s'il n'y en a pas. La base
    (8 Go sur le Drive) n'est ouverte qu'une fois par publication. Tant qu'elle n'est pas entièrement recopiée, la liste précédente
    (`known`) sert encore : elle est seulement plus courte, des runs partiraient une fois de trop, jamais une fois de moins."""
    if not Path(folder).is_dir():
        # Google Drive arrêté (lecteur F: absent) : « pas de photo complète » effacerait du cache la liste des runs déjà partagés, et tous
        # les runs d'ici passeraient pour « en attente » (Réglages > Partage les compte dans ce cache).
        raise core.SyncError(f"dossier partagé introuvable ({folder}) : Google Drive est-il lancé ?")
    path = Path(folder) / core.MANIFEST
    if not path.exists():
        return {}
    manifest = core._read_manifest(path)
    if not sync_tree.is_tree(manifest):
        raise core.SyncError("le partage est encore à l'ancien format (archives) : fais d'abord une publication complète")
    entry = core._db_entry(manifest)
    if known.get("sha") == entry["sha256"]:
        return known
    db = Path(folder) / sync_tree.DB_REL
    problem = "la base du partage n'est pas encore entièrement recopiée par le dossier partagé"
    if db.is_file() and db.stat().st_size == entry["size"]:
        conn = sqlite3.connect(db.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
        try:
            return {"sha": entry["sha256"], "runs": [r for (r,) in conn.execute("SELECT run_id FROM run")],
                    "jobs": [j for (j,) in conn.execute("SELECT job_id FROM job")],
                    "champions": [_brief(c) for c in conn.execute("SELECT target, horizon, run_id, promoted_at FROM champion")]}
        except sqlite3.Error as exc:                         # réécrite par l'autre PC pendant la lecture
            problem = f"la base du partage est illisible pour l'instant ({exc})"
        finally:
            conn.close()
    if known:
        return known
    raise core.SyncError(problem)


def _brief(row: Iterable) -> dict:
    return dict(zip(("target", "horizon", "run_id", "promoted_at"), row, strict=True))


def summary(meta: dict) -> dict:
    """Ce que le cache garde d'un `.json` de lot."""
    return {"runs": list(meta["runs"]), "jobs": list(meta["jobs"]), "marks": dict(meta["marks"]), "created_at": meta["created_at"],
            "champions": [{k: c[k] for k in ("target", "horizon", "run_id", "promoted_at")} for c in meta["champions"]]}


def _read_shared(folder: str) -> tuple[Shared, dict]:
    cache = _load_cache(folder)
    before = json.dumps(cache, sort_keys=True)
    cache["share"] = _full_share(folder, cache["share"])
    shared, own = Shared(), core.pc_name()
    if cache["share"]:
        shared.add(cache["share"])
    root = Path(folder) / DIR
    for path in sorted(root.glob("*/*.json")) if root.is_dir() else []:
        if not NAME_RE.fullmatch(path.name):
            continue                                         # copie en conflit du service de partage : « 000001 (1).json »
        rel = f"{path.parent.name}/{path.name}"
        if rel not in cache["packets"]:
            try:
                cache["packets"][rel] = summary(json.loads(path.read_text(encoding="utf-8")))
            except (ValueError, KeyError, TypeError, AttributeError):
                continue                                     # coupé en pleine écriture : ce lot n'a jamais existé, ses runs repartent
            except OSError as exc:
                if path.parent.name == own:
                    raise core.SyncError(f"lot {rel} illisible pour l'instant ({exc})") from exc
                continue                                     # lot d'un autre PC pas encore recopié : relu au prochain passage
        info = cache["packets"][rel]
        shared.add(info)
        if path.parent.name == own:                          # trié par numéro : le dernier lu est le plus récent
            shared.marks, shared.last_at, shared.previous = info["marks"], info["created_at"], int(path.stem)
    # Un numéro n'est jamais repris : ni celui d'un lot coupé avant son `.json`, ni celui d'un lot que le dossier ne montre plus.
    names = [p.name for p in (root / own).iterdir()] if (root / own).is_dir() else []
    names += [rel.split("/", 1)[1] for rel in cache["packets"] if rel.startswith(own + "/")]
    shared.last_number = max((int(m[1]) for m in map(NAME_RE.fullmatch, names) if m), default=0)
    if json.dumps(cache, sort_keys=True) != before:
        _save_cache(cache)
    return shared, cache


def read_shared(folder: str) -> Shared:
    """Ce que le partage contient déjà : la photo complète et les lots de tous les PC."""
    return _read_shared(folder)[0]


# --------------------------------------------------------------------------
# Envoi
# --------------------------------------------------------------------------

def _publish(folder: str, packet: Packet, work: Path, number: int, previous: int) -> dict:
    """Écrit un lot sur le partage : modèles et cours manquants, base compressée, puis le `.json` qui l'annonce. `previous` dit au PC qui reçoit
    si un numéro manquant est en retard (il l'attend) ou sauté (envoi coupé)."""
    root = Path(folder)
    space = {"free_bytes": core._free_bytes, "floor": core.FOLDER_MIN_FREE_BYTES, "low_space": lambda: core._disk_full_message(root)}
    pc, name = core.pc_name(), f"{number:06d}"
    gz = work.with_name(f"{name}.db.gz")
    core._gzip_file(work, gz)
    tree, _files, written = sync_tree.copy_missing(root, packet.files, **space)
    sha = sync_tree.copy_file(gz, root / DIR / pc / gz.name, **space)
    size = gz.stat().st_size
    meta = {"pc": pc, "number": number, "previous": previous, "created_at": datetime.now(UTC).isoformat(timespec="seconds"), "sha256": sha, "size": size,
            **packet.meta, "tree": tree, "uploaded": written + size}
    (root / DIR / pc / f"{name}.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")          # en dernier
    return meta


def _send_all(folder: str, db_path: str, *, store_root: str, models_roots: list[str], sent: list[dict], refused: list[str]) -> None:
    shared, cache = _read_shared(folder)
    skip: set[str] = set()
    limit = MAX_RUNS
    while True:
        with tempfile.TemporaryDirectory() as tmp_s:
            work = Path(tmp_s) / "work.db"
            core._require_space(tmp_s, 1 << 30, "préparer l'envoi des runs")
            try:
                packet = build(db_path, work, shared, models_roots=models_roots, store_root=store_root, limit=limit, skip=skip)
            except PacketRefused as exc:
                # Un seul run fautif ne bloque pas les autres : le lot rétrécit jusqu'à l'isoler, puis il est laissé de côté. Le
                # 31/10/2026, deux lignes portant le nom d'utilisateur avaient arrêté toute publication, 142 fois de suite.
                items = exc.selection.runs or exc.selection.jobs
                if not items or exc.tables & set(sync_merge.REGISTERS):
                    raise
                if len(items) > 1:
                    limit = len(items) // 2
                else:
                    skip.add(items[0])
                    refused.append(f"{items[0]} : {exc}")
                    limit = MAX_RUNS
                continue
            if packet is None:
                return
            meta = _publish(folder, packet, work, shared.last_number + 1, shared.previous)
        sent.append(meta)
        shared.add(meta)
        shared.marks, shared.last_at = meta["marks"], meta["created_at"]
        shared.last_number = shared.previous = meta["number"]
        cache["packets"][f"{meta['pc']}/{meta['number']:06d}.json"] = summary(meta)
        _save_cache(cache)


def send(folder: str, db_path: str, out: dict, *, store_root: str | None = None, models_roots: list[str] | None = None) -> None:
    """Envoie sur le partage tout ce qui y manque, lot par lot, même pendant un entraînement (lecture seule sur la base locale). Ne lève
    jamais : un échec est noté dans `out["skipped"]` et repris au prochain passage, là où l'envoi s'est arrêté."""
    sent: list[dict] = []
    refused: list[str] = []
    try:
        with core.exchange_lock():
            _send_all(folder, db_path, store_root=store_root or core._default_store_root(),
                      models_roots=models_roots if models_roots is not None else core._default_models_roots(), sent=sent, refused=refused)
    except (core.SyncError, sync_tree.TreeError, sqlite3.Error, OSError) as exc:
        out["skipped"].append(f"envoi des runs : {exc}")
    except Exception as exc:  # noqa: BLE001 -- un défaut d'ici ne doit retenir ni les fonds, ni le patrimoine, ni la publication complète
        out["skipped"].append(f"envoi des runs, erreur inattendue : {type(exc).__name__} : {exc}")
    out["skipped"] += [f"envoi des runs, laissé de côté : {line}" for line in refused]
    if lost := sum(len(m["models"]["missing"]) for m in sent):
        # Le 18/12/2026, 704 runs sont partis sans un seul modèle, et rien ne le disait.
        out["skipped"].append(f"envoi des runs : {lost} modèle(s) introuvable(s) depuis {core._project_dir()}, runs envoyés sans leur fichier "
                              "(l'autre PC garde ses champions). Vérifier que la synchronisation est lancée depuis le PATRICK qui entraîne")
    if sent:
        size = f"{sum(m['uploaded'] for m in sent) / 1e6:.1f}".replace(".", ",")
        runs, jobs = sum(len(m["runs"]) for m in sent), sum(len(m["jobs"]) for m in sent)
        what = f"{runs} run(s)" if runs or not jobs else f"{jobs} entraînement(s)"
        out["actions"].append(f"envoi au fil de l'eau : {what} en {len(sent)} lot(s), {size} Mo")


def status(folder: str, db_path: str) -> dict:
    """Où en est l'envoi : `{"enabled", "waiting_runs", "last_number", "last_at"}`. Rien n'est écrit, ni dans la base ni sur le partage."""
    shared = read_shared(folder)
    waiting = 0
    if os.path.exists(db_path):
        conn = sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True)
        try:
            waiting = len(waiting_runs(conn, "main", shared))
        finally:
            conn.close()
    return {"enabled": enabled(), "waiting_runs": waiting, "last_number": shared.last_number, "last_at": shared.last_at}


def preview(conn: sqlite3.Connection, shared: Shared, *, models_roots: list[str] | None = None, store_root: str | None = None,
            limit: int = MAX_RUNS) -> dict:
    """AM44 : ce que contiendrait le prochain lot, sans le construire ni toucher au partage : `{"runs": [{"run_id", "target", "horizon", "status"}],
    "jobs", "champions", "registers": {registre: lignes}, "models", "prices", "bytes", "missing", "waiting", "lots"}`. `bytes` : modèles et cours joints ;
    un fichier déjà sur le partage ne repart pas, et la base du lot (compressée, connue seulement une fois construite) s'y ajoute."""
    from patrick.data.store import snapshot_rel

    sel = select(conn, "main", shared, limit)
    roots = models_roots if models_roots is not None else core._default_models_roots()
    root = Path(store_root or core._default_store_root())
    files: dict[str, dict[Path, int]] = {"models": {}, "prices": {}}
    runs, missing = [], 0
    for run_id in sel.runs:
        target, horizon, status_, snapshot_id = conn.execute("SELECT target, horizon, status, snapshot_id FROM run WHERE run_id = ?", (run_id,)).fetchone()
        runs.append({"run_id": run_id, "target": target, "horizon": horizon, "status": status_})
        found = [("prices", root / snapshot_rel(snapshot_id))] if snapshot_id else []
        for (path,) in conn.execute("SELECT artifact_path FROM trial WHERE run_id = ? AND COALESCE(artifact_path, '') != ''", (run_id,)):
            file = core._resolve_model(path, roots)
            missing += file is None
            found += [("models", file)] if file is not None else []
        for kind, file in found:
            with contextlib.suppress(OSError):
                files[kind][file] = file.stat().st_size
    registers = {table: conn.execute(f"SELECT COUNT(*) FROM (SELECT 1 FROM {table} s {_register_where(table, start)} LIMIT ?)", (MAX_REGISTER_ROWS,)).fetchone()[0]
                 for table, start in sel.registers.items()}
    waiting = len(waiting_runs(conn, "main", shared)) if len(sel.runs) >= limit else len(sel.runs)
    return {"runs": runs, "jobs": len(sel.jobs), "champions": len(sel.champions), "registers": registers, "models": len(files["models"]),
            "prices": len(files["prices"]), "bytes": sum(size for group in files.values() for size in group.values()), "missing": missing,
            "waiting": waiting, "lots": -(-waiting // limit)}


def shared_from_cache(cache: dict, own: str) -> Shared:
    """Ce que le partage contient, d'après le cache de l'envoi seul (Drive arrêté compris)."""
    shared = Shared()
    if cache.get("share"):
        shared.add(cache["share"])
    for rel, info in sorted((cache.get("packets") or {}).items()):
        shared.add(info)
        if rel.startswith(own + "/"):
            shared.marks, shared.last_at = info["marks"], info["created_at"]
    return shared
