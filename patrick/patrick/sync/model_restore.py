"""Rapporte du partage les fichiers de modèle qui manquent sur ce PC (`patrick champions restore-models`, ADR 0049).

Le 22/12/2026, 432 des 5 601 champions en titre ici n'avaient pas leur fichier. 394 étaient arrivés par les lots 1 à 14 de l'autre PC, partis
sans aucun modèle. La publication complète du même PC les contient tous.

Un modèle n'est rapporté que s'il est prouvé être le bon :

- son run est dans la base du partage, et l'index du partage dit quel fichier est celui de son essai gagnant ;
- le contenu porte l'empreinte qui donne son nom au dossier (`models/<16 premiers caractères du sha256>/`) ;
- sa fiche (`*_meta.json`) décrit l'essai d'ici : algorithme, nombre de variables, rééchantillonnage, régime, horizon.

Le fichier va là où la base d'ici l'attend déjà (`trial.artifact_path`, dossier propre à l'essai) : la base n'est alors pas modifiée. Un
essai dont le chemin est relatif (`runs/...`, dossier partagé par plusieurs runs) reçoit un dossier à lui dans le dossier des modèles, et
son chemin est corrigé. Chaque fichier est copié sous un nom provisoire, contrôlé, puis renommé, la fiche d'abord : une coupure ne laisse
jamais un modèle à moitié écrit, et relancer la commande reprend où elle s'était arrêtée. Rien n'est jamais remplacé ni supprimé.
"""
from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Callable
from pathlib import Path

from patrick.config.targets import is_withdrawn_target
from patrick.sync import core
from patrick.sync import tree as sync_tree
from patrick.tracking import usage

# (champ de la fiche, champ de l'essai) : ce qui distingue le modèle d'un run de celui d'un autre
_IDENTITY = (("algo", "algo"), ("N", "n_features"), ("sampler", "sampler"), ("regime", "regime"), ("horizon", "horizon"))
_TRIAL = "t.trial_id, r.run_id, r.target, r.horizon, t.algo, t.n_features, t.sampler, t.regime, t.artifact_path"
_FIELDS = ("trial_id", "run_id", "symbol", "horizon", "algo", "n_features", "sampler", "regime", "artifact_path")


def _trials(conn: sqlite3.Connection, where: str, *args) -> list[dict]:
    rows = conn.execute(f"SELECT {_TRIAL} FROM trial t JOIN run r USING (run_id) WHERE t.artifact_path IS NOT NULL AND {where} "
                        "ORDER BY r.target, r.horizon, t.trial_id", args)
    return [dict(zip(_FIELDS, row, strict=True)) for row in rows]


def missing_models(conn: sqlite3.Connection, *, every_run: bool = False) -> tuple[list[dict], int]:
    """Essais dont le fichier de modèle n'est pas ici, et nombre d'essais regardés. Par défaut les champions, en titre ou en attente de leur
    modèle (`sync_champion_pending`) ; `every_run` : l'essai gagnant de tous les runs."""
    where = "t.is_best = 1" if every_run else (
        "(t.trial_id IN (SELECT trial_id FROM champion) OR (t.is_best = 1 AND t.run_id IN (SELECT run_id FROM sync_champion_pending)))")
    trials, roots = _trials(conn, where), usage.artifact_roots()
    return [t for t in trials if usage.find_model(t["artifact_path"], roots) is None], len(trials)


def lost_for_good(conn: sqlite3.Connection, folder: str | None = None) -> list[dict]:
    """Champions sans fichier de modèle nulle part (DN23), avec `launch` : `relaunch` (relancer leur run, sa configuration est dans la base), `new` (run sans
    configuration : en préparer un neuf) ou `none` (cible retirée, plus rien à entraîner). Sans `folder`, seul ce PC est regardé. Lecture seule."""
    if folder:
        found = plan(conn, folder)
        lost = [*found["absent"], *found["refused"]]
    else:
        lost = missing_models(conn)[0]
    with_config = {t["run_id"] for t in lost
                   if (row := conn.execute("SELECT config_json FROM run WHERE run_id = ?", (t["run_id"],)).fetchone()) and row[0]}
    return [{**t, "launch": "none" if is_withdrawn_target(t["symbol"]) else "relaunch" if t["run_id"] in with_config else "new"} for t in lost]


def _shared_models(folder: Path, run_ids: set[str]) -> tuple[dict, dict[str, list[dict]]]:
    """`(manifeste, {run: essais gagnants du partage avec leur modèle, clé "arc"})` de la publication complète, pour `run_ids` : la base du
    partage (11 Go sur Google Drive) n'est lue qu'à ces runs, par leur index (98 s pour lire tous ses essais, le 23/12/2026)."""
    if not (folder / core.MANIFEST).exists():
        raise core.SyncError(f"Aucune publication complète dans {folder}.")
    manifest = core._read_manifest(folder / core.MANIFEST)
    if not sync_tree.is_tree(manifest) or sync_tree.MODELS_INDEX_REL not in manifest["files"]:
        raise core.SyncError("La publication complète ne contient aucun modèle en clair.")
    db = folder / sync_tree.DB_REL
    if not db.exists() or db.stat().st_size != core._db_entry(manifest)["size"]:
        raise core.SyncError("La publication complète n'est pas encore entièrement recopiée par le dossier partagé.")
    index = sync_tree.read_json(folder, sync_tree.MODELS_INDEX_REL)
    # `immutable` : lue sur place sans rien écrire à côté (ni verrou ni journal), le partage n'est pas à nous
    conn = sqlite3.connect(db.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
    try:
        by_run = {run_id: [{**trial, "arc": sync_tree.safe_rel(index[str(trial["trial_id"])])}
                           for trial in _trials(conn, "t.is_best = 1 AND t.run_id = ?", run_id) if str(trial["trial_id"]) in index]
                  for run_id in sorted(run_ids)}
    finally:
        conn.close()
    return manifest, by_run


def _destination(trial: dict, models_dir: Path) -> tuple[Path, bool]:
    """Où ranger le modèle, et s'il faut corriger le chemin de l'essai."""
    path = Path(trial["artifact_path"].replace("\\", "/"))
    if path.is_absolute() and path.resolve().is_relative_to(models_dir.resolve()):
        return path, False
    return models_dir / str(trial["trial_id"]) / path.name, True


def _meta_of(path: Path) -> Path:
    return path.with_name(path.stem + "_meta.json")


def plan(conn: sqlite3.Connection, folder: str, *, models_dir: str | None = None, every_run: bool = False) -> dict:
    """Ce qui manque ici et ce que le partage en a, sans rien écrire : `{"examined", "found": [...], "absent": [...], "refused": [...],
    "created_at"}`. Un élément de `found` porte `arc`, `size`, `path` (où le ranger) et `move` ; un élément de `refused`, `problem`. Le contenu des
    modèles n'est pas encore lu : `run` le contrôle."""
    missing, examined = missing_models(conn, every_run=every_run)
    out: dict = {"examined": examined, "found": [], "absent": [], "refused": [], "created_at": None}
    if not missing:
        return out
    root = Path(models_dir) if models_dir else core.paths.models_dir()
    manifest, shared = _shared_models(Path(folder), {t["run_id"] for t in missing})
    out["created_at"] = manifest["created_at"]
    tree = manifest.get("tree", {})
    for trial in missing:
        theirs = shared.get(trial["run_id"], [])
        same = [s for s in theirs if all(s[key] == trial[key] for _meta, key in _IDENTITY)]
        if not theirs:
            out["absent"].append(trial)
        elif len({s["arc"] for s in same}) != 1:
            out["refused"].append({**trial, "problem": "le partage n'a pas ce run avec le même essai gagnant"})
        elif same[0]["arc"] not in tree:
            out["refused"].append({**trial, "problem": "annoncé dans l'index du partage, mais pas dans la liste de ses fichiers"})
        else:
            target, move = _destination(trial, root)
            out["found"].append({**trial, "arc": same[0]["arc"], "size": tree[same[0]["arc"]]["size"], "path": target, "move": move})
    return out


def _read_meta(folder: Path, item: dict) -> bytes:
    """La fiche du modèle, si elle décrit bien l'essai d'ici."""
    source = _meta_of(folder / item["arc"])
    try:
        raw = source.read_bytes()
        meta = json.loads(raw)
    except (OSError, ValueError) as exc:
        raise core.SyncError(f"fiche illisible sur le partage ({type(exc).__name__})") from exc
    wrong = [name for name, key in _IDENTITY if name in meta and meta[name] != item[key]]
    if wrong or "algo" not in meta:
        raise core.SyncError("le modèle du partage n'est pas celui de ce run (" + (", ".join(wrong) or "fiche sans algorithme") + ")")
    return raw


def _expect(item: dict, sha: str) -> None:
    folder = item["arc"].split("/")[1]
    if len(folder) < 16 or not sha.startswith(folder):
        raise core.SyncError("contenu différent de son empreinte : fichier abîmé ou pas entièrement recopié")


def check(folder: str, item: dict) -> None:
    """Contrôle le modèle du partage (fiche et empreinte) sans rien écrire. Lève `SyncError` avec le motif s'il ne convient pas."""
    _read_meta(Path(folder), item)
    try:
        sha = sync_tree.sha256_file(Path(folder) / item["arc"])
    except OSError as exc:
        raise core.SyncError(f"fichier illisible sur le partage ({type(exc).__name__})") from exc
    _expect(item, sha)


def _bring(folder: Path, item: dict) -> None:
    """Copie la fiche puis le modèle, chacun sous un nom provisoire renommé une fois contrôlé."""
    raw, target = _read_meta(folder, item), item["path"]
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".partial")
    try:
        sha = sync_tree.copy_file(folder / item["arc"], partial, free_bytes=core._free_bytes, floor=core.MIN_FREE_BYTES,
                                  low_space=lambda: core._disk_full_message(target.parent))
        _expect(item, sha)
        meta_partial = target.with_name(_meta_of(target).name + ".partial")
        meta_partial.write_bytes(raw)
        os.replace(meta_partial, _meta_of(target))
        os.replace(partial, target)
    finally:
        partial.unlink(missing_ok=True)


def run(conn: sqlite3.Connection, folder: str, *, write: bool = False, models_dir: str | None = None, every_run: bool = False,
        progress: Callable[[int, int], None] | None = None) -> dict:
    """Le plan, chaque modèle contrôlé et, avec `write`, copié. Un modèle qui ne passe pas le contrôle rejoint `refused` ; les autres
    continuent. La base n'est écrite que pour un essai dont le chemin change (`move`)."""
    result = plan(conn, folder, models_dir=models_dir, every_run=every_run)
    good = []
    for n, item in enumerate(result["found"], start=1):
        try:
            if write:
                _bring(Path(folder), item)
                if item["move"]:
                    with conn:
                        conn.execute("UPDATE trial SET artifact_path = ? WHERE trial_id = ?", (str(item["path"]), item["trial_id"]))
            else:
                check(folder, item)
            good.append(item)
        except core.SyncError as exc:
            result["refused"].append({**item, "problem": str(exc)})
        if progress:
            progress(n, len(result["found"]))
    return {**result, "found": good}
