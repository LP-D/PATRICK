"""Réception des runs au fil de l'eau : range dans la base d'ici les lots que les autres PC ont écrits sur le partage (`sync.packets` les envoie ;
conception : `docs/superpowers/specs/2026-12-12-envoi-par-run-design.md`, §5 et §12).

La publication complète ne se fusionne que PATRICK fermé et sans entraînement. Un lot, lui, se range à chaque passage de la tâche horaire, même
PATRICK ouvert : petites transactions (`merge.merge_packet`), modèles et cours copiés avant les runs qui s'en servent.

Ce qui est déjà rangé est écrit dans la base (`sync_received`), avec les runs : une base restaurée reçoit de nouveau ce qui lui manque. Les lots
d'un PC se rangent dans l'ordre (la chaîne du journal des prédictions se contrôle dans l'ordre d'arrivée) ; celui qui ne peut pas être rangé
attend le passage suivant et retient ceux de son PC, pas ceux des autres. Rien n'est jamais écrit sur le partage."""
from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from patrick.core import paths
from patrick.sync import core, packets
from patrick.sync import merge as sync_merge
from patrick.sync import tree as sync_tree
from patrick.tracking import backup as backup_mod
from patrick.tracking import db as trackdb

# Un fichier du Drive coûte surtout l'attente de sa réponse (0,45 s par fichier le 13/12/2026, deux à quatre fichiers par run).
COPIES_AT_ONCE = 8


class Waits(core.SyncError):
    """Ce lot ne peut pas encore être rangé : il le sera à un prochain passage."""


@dataclass
class Lot:
    pc: str
    number: int
    meta: dict

    @property
    def previous(self) -> int:
        """Lot qui le précède (0 : aucun). Un numéro peut manquer : celui d'un envoi coupé n'est pas repris. Les premiers lots ne le disaient
        pas, ils se suivent."""
        return int(self.meta.get("previous", self.number - 1))


# --------------------------------------------------------------------------
# Ce qui attend
# --------------------------------------------------------------------------

def _received(db_path: str) -> set[tuple[str, int]]:
    if not os.path.exists(db_path):
        return set()
    conn = sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True)
    try:
        return set(conn.execute("SELECT pc, number FROM sync_received"))
    except sqlite3.OperationalError:                             # base pas encore migrée (0072)
        return set()
    finally:
        conn.close()


def waiting(folder: str, received: set[tuple[str, int]]) -> dict[str, list[Lot]]:
    """Lots des autres PC pas encore rangés ici, dans l'ordre de leurs numéros. Un `.json` illisible n'est pas un lot : ou bien il n'est pas
    encore recopié, et le suivant le réclame (`previous`), ou bien son envoi a été coupé, et ses runs sont repartis dans un autre."""
    root, out = Path(folder) / packets.DIR, {}
    for path in sorted(root.glob("*/*.json")) if root.is_dir() else []:
        pc, name = path.parent.name, packets.NAME_RE.fullmatch(path.name)
        if pc == core.pc_name() or not name or (pc, int(name[1])) in received:
            continue
        try:
            meta = json.loads(path.read_text(encoding="utf-8"))
            packets.summary(meta)                                # toutes les clés attendues sont là
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
        out.setdefault(pc, []).append(Lot(pc, int(name[1]), meta))
    return out


# --------------------------------------------------------------------------
# Un lot
# --------------------------------------------------------------------------

def _open(lot: Lot, folder: Path, tmp: Path) -> Path:
    """La base du lot, contrôlée, dans `tmp`, au schéma d'ici."""
    source = folder / packets.DIR / lot.pc / f"{lot.number:06d}.db.gz"
    if not source.is_file() or source.stat().st_size != lot.meta["size"]:
        raise Waits("pas encore entièrement recopié par le dossier partagé")
    gz, work = tmp / source.name, tmp / "lot.db"
    sync_tree.copy_file(source, gz, free_bytes=core._free_bytes, floor=core.MIN_FREE_BYTES, low_space=lambda: core._disk_full_message(tmp),
                        expect_sha=lot.meta["sha256"])
    core._gunzip_file(gz, work)
    with contextlib.closing(sqlite3.connect(work)) as conn:      # pas une base : refusée ici, sans garder le fichier ouvert
        conn.execute("SELECT MAX(version) FROM schema_version")
    trackdb.connect(str(work)).close()                           # un lot écrit par une version plus ancienne passe au schéma d'ici
    conn = sqlite3.connect(work)
    try:
        if {r for (r,) in conn.execute("SELECT run_id FROM run")} != set(lot.meta["runs"]):
            raise core.SyncError("ne contient pas les runs qu'il annonce")
        if conn.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise core.SyncError("a des lignes sans leur run ou leur essai")
    finally:
        conn.close()
    return work


def _models(lot: Lot, work: Path, here: set[str], models_dir: Path) -> tuple[list[tuple[str, Path, int]], dict[int, str]]:
    """Modèles des runs que ce PC n'a pas : `[(chemin dans le partage, chemin ici, taille)]` et `{essai du lot: chemin ici}`. Un dossier par
    essai : supprimer un run efface ses fichiers, jamais ceux d'un autre. Un modèle que l'autre PC n'avait plus garde ce chemin, qui ne
    mène à rien ; l'ancien, relatif, pourrait désigner ici le modèle d'un autre run."""
    files, artifacts, tree = [], {}, lot.meta["tree"]
    conn = sqlite3.connect(work)
    try:
        rows = conn.execute("SELECT trial_id, run_id, artifact_path FROM trial WHERE artifact_path IS NOT NULL").fetchall()
    finally:
        conn.close()
    for trial_id, run_id, arc in rows:
        arc = arc.replace("\\", "/")
        folder = models_dir / f"{lot.pc}-{lot.number:06d}-{int(trial_id)}"
        artifacts[int(trial_id)] = str(folder / arc.rsplit("/", 1)[-1])
        if run_id in here or arc not in tree:
            continue
        prefix = sync_tree.safe_rel(arc).rsplit("/", 1)[0] + "/"
        files += [(rel, core._local_target(folder, rel[len(prefix):]), info["size"]) for rel, info in tree.items() if rel.startswith(prefix)]
    return files, artifacts


def _prices(lot: Lot, store) -> tuple[list[tuple[str, Path, int]], dict[str, dict]]:
    """Fichiers de cours cités par le lot, et leurs lignes d'index aux chemins d'ici. Une version que l'index d'ici connaît n'est pas recopiée."""
    root = Path(store.root)
    known = {e["snapshot_id"] for value in store.info().values() for e in value.get("snapshots", [])}
    entries = {key: {**value, "snapshots": [{**e, "path": str(root.joinpath(*sync_tree.safe_rel(e["path"]).split("/")))}
                                            for e in value["snapshots"] if e["snapshot_id"] not in known]}
               for key, value in lot.meta["store_index"].items()}
    skip = {f"store/{e['path']}" for value in lot.meta["store_index"].values() for e in value["snapshots"] if e["snapshot_id"] in known}
    files = [(rel, core._local_target(root, rel[len("store/"):]), info["size"]) for rel, info in lot.meta["tree"].items()
             if rel.startswith("store/") and rel not in skip]
    return files, entries


def _volume(path: Path) -> int:
    path = path.absolute()
    while not path.exists() and path != path.parent:
        path = path.parent
    return path.stat().st_dev


def _copy_files(files: list[tuple[str, Path, int]], folder: Path, db_path: str, backup_dir: str | None) -> None:
    """Copie ce qui manque, si tout est arrivé sur le partage et si le disque garde la place de la prochaine sauvegarde. Sans cette place, la
    sauvegarde de la nuit est refusée, puis la mise à jour, qui en exige une récente."""
    missing = [(folder / sync_tree.safe_rel(rel), target, size) for rel, target, size in files
               if not target.exists() or target.stat().st_size != size]
    if late := [source.name for source, _target, size in missing if not source.is_file() or source.stat().st_size != size]:
        raise Waits(f"{len(late)} fichier(s) pas encore recopié(s) par le dossier partagé, dont {late[0]}")
    backups = _volume(Path(backup_dir or paths.backups_dir()))
    for volume in {_volume(target) for _source, target, _size in missing}:
        here = [(target, size) for _source, target, size in missing if _volume(target) == volume]
        keep = core.MIN_FREE_BYTES
        if volume == backups:
            keep += os.path.getsize(db_path) + backup_mod.MIN_FREE_MARGIN_BYTES
        needed, free = sum(size for _target, size in here), core._free_bytes(here[0][0])
        if free - needed < keep:
            raise Waits(f"{needed / 1e9:.1f} Go à copier pour {free / 1e9:.1f} Go libres : il faut en garder {keep / 1e9:.1f}"
                        + (" pour la sauvegarde de la nuit" if volume == backups else ""))
    with ThreadPoolExecutor(COPIES_AT_ONCE) as pool:
        for copy in [pool.submit(core._copy_from_share, *file) for file in missing]:
            copy.result()


def _receive_lot(lot: Lot, folder: Path, db_path: str, *, store_root: str, models_dir: Path, backup_dir: str | None) -> dict:
    from patrick.data.store import DataStore  # ces modules chargent pandas
    from patrick.storage import store_index

    if lot.meta["format"] > packets.FORMAT or lot.meta["schema_version"] > core.latest_code_version():
        raise Waits("vient d'une version plus récente de PATRICK : il sera rangé après la mise à jour de ce PC")
    receipt = {"pc": lot.pc, "number": lot.number, "sha256": lot.meta["sha256"], "created_at": lot.meta["created_at"]}
    with tempfile.TemporaryDirectory() as tmp_s:
        core._require_space(tmp_s, 1 << 30, "recevoir les runs de l'autre PC")
        try:
            work = _open(lot, folder, Path(tmp_s))
        except Exception:
            # Un lot abîmé sur le Drive retiendrait tous les suivants de son PC, pour toujours. La publication complète apporte les mêmes runs :
            # une fois fusionnée ici, il n'a plus rien à donner que ses champions, qui sont dans le `.json`.
            known = sync_merge.close_known_packet(
                db_path, receipt=receipt, champions=lot.meta["champions"], runs=lot.meta["runs"], jobs=lot.meta["jobs"],
                marks={table: mark for table, mark in lot.meta["marks"].items() if lot.meta["rows"].get(table)})
            if known is None:
                raise
            return known
        core._require_space(db_path, work.stat().st_size, "recevoir les runs de l'autre PC")
        conn = sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True)
        try:
            # Un run écarté ici n'est pas repris (`sync_merge.discarded_here`) : son modèle ne doit pas être recopié pour rien.
            here = {r for (r,) in conn.execute("SELECT run_id FROM run")} | sync_merge.discarded_here(conn)
        finally:
            conn.close()
        models, artifacts = _models(lot, work, here, models_dir)
        store = DataStore(store_root)
        prices, entries = _prices(lot, store)
        _copy_files([*models, *prices], folder, db_path, backup_dir)
        if any(value["snapshots"] for value in entries.values()):
            store_index.adopt(store, entries)
        return sync_merge.merge_packet(db_path, str(work), champions=lot.meta["champions"], artifacts=artifacts, receipt=receipt)


# --------------------------------------------------------------------------
# Un passage
# --------------------------------------------------------------------------

def _keep_replaced(db_path: str, replaced: list[dict]) -> None:
    """Champions d'ici remplacés : seule donnée locale que la réception réécrit, gardée à côté comme lors d'une fusion complète."""
    if replaced:
        dest = Path(db_path).parent / "sync_undo"
        dest.mkdir(parents=True, exist_ok=True)
        name = f"champion-{datetime.now():%Y%m%d_%H%M%S_%f}.json"  # noqa: DTZ005 -- heure locale lue par l'utilisateur
        (dest / name).write_text(json.dumps(replaced, indent=1), encoding="utf-8")


def receive(folder: str, db_path: str, out: dict, *, store_root: str | None = None, models_dir: str | None = None,
            backup_dir: str | None = None) -> None:
    """Range tous les lots arrivés des autres PC. Ne lève jamais : un échec est noté dans `out["skipped"]` et repris au prochain passage."""
    done: dict[str, list[dict]] = {}
    late_champions = 0
    with _noted(out, "réception des runs"), core.exchange_lock():
        trackdb.connect(db_path).close()                         # crée ou migre la base d'ici
        replaced, late_champions = sync_merge.apply_pending_champions(db_path)
        _keep_replaced(db_path, replaced)
        received = _received(db_path)
        for pc, lots in waiting(folder, received).items():
            for lot in lots:
                ok = False
                with _noted(out, f"réception des runs de {pc} : lot n° {lot.number}"):
                    if lot.previous and (pc, lot.previous) not in received:
                        raise Waits(f"attend le n° {lot.previous}, pas encore recopié par le dossier partagé")
                    result = _receive_lot(lot, Path(folder), db_path, store_root=store_root or core._default_store_root(),
                                          models_dir=Path(models_dir or paths.models_dir()), backup_dir=backup_dir)
                    _keep_replaced(db_path, result["replaced"])
                    done.setdefault(pc, []).append(result)
                    received.add((pc, lot.number))
                    ok = True
                if not ok:
                    break
    for pc, results in done.items():
        runs, champions = sum(len(r["new_run_ids"]) for r in results), sum(r["champions"] for r in results)
        out["actions"].append(f"réception au fil de l'eau : {runs} run(s) et {champions} champion(s) de {pc}, en {len(results)} lot(s)")
    if late_champions:
        out["actions"].append(f"réception au fil de l'eau : {late_champions} champion(s) annoncé(s) plus tôt, dont le run est arrivé")


@contextlib.contextmanager
def _noted(out: dict, what: str):
    try:
        yield
    except (core.SyncError, sync_tree.TreeError, sqlite3.Error, OSError) as exc:
        out["skipped"].append(f"{what} : {exc}")
    except Exception as exc:  # noqa: BLE001 -- un défaut d'ici ne doit retenir ni les fonds, ni le patrimoine, ni la publication complète
        out["skipped"].append(f"{what}, erreur inattendue : {type(exc).__name__} : {exc}")


def status(folder: str, db_path: str) -> dict:
    """Où en est la réception : `{"received", "last_at", "waiting", "waiting_champions"}` (lots, date du dernier, lots à ranger, champions dont
    le run n'est pas encore ici). Rien n'est écrit."""
    received = _received(db_path)
    out = {"received": len(received), "last_at": None, "waiting": sum(len(lots) for lots in waiting(folder, received).values()),
           "waiting_champions": 0}
    if received:
        conn = sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True)
        try:
            out["last_at"] = conn.execute("SELECT MAX(received_at) FROM sync_received").fetchone()[0]
            out["waiting_champions"] = conn.execute("SELECT COUNT(*) FROM sync_champion_pending").fetchone()[0]
        finally:
            conn.close()
    return out
