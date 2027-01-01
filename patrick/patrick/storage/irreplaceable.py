"""Ce qui ne se rachète pas et qui vit HORS de la base : la sauvegarde de nuit, qui ne copie que la base, ne le contenait pas (DN21).

Trois ensembles : l'archive des chaînes d'options (aucune source gratuite n'en donne le passé), le registre des réglages de stratégies essayés et l'historique des
écarts achat-vente relevés. Chacun est recopié sur L'AUTRE emplacement : ce qui vit sous la racine de données part dans le dossier maison, et l'inverse. Quand
ces deux dossiers sont sur deux disques, la panne d'un seul ne prend plus les deux exemplaires.

Une copie ne recule jamais : rien n'y est supprimé, et un fichier devenu plus court que sa copie (coupé, vidé) ne la remplace pas ; il est signalé."""
from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

from patrick.core import atomic, paths
from patrick.data import option_chains
from patrick.fund import spread_log
from patrick.strategylab import trials

FOLDER = "irreplaceable"
# Tables de la base qui ne se recalculent pas ; seule une sauvegarde de la base les protège.
TABLES = ("user_decision", "user_decision_review", "prediction_journal")


def sets() -> dict[str, list[tuple[Path, Path]]]:
    """`{nom: [(fichier, sa copie)]}`."""
    home, backups = paths.home_dir() / FOLDER, paths.backups_dir() / FOLDER
    chains = option_chains.folder()
    return {"options": [(p, home / "option_chains" / p.relative_to(chains)) for p in sorted(chains.glob("*/*.parquet"))],
            "trials": [(trials.path(), home / trials.path().name)] if trials.path().is_file() else [],
            "spreads": [(spread_log.history_path(), backups / spread_log.history_path().name)] if spread_log.history_path().is_file() else []}


def _state(src: Path, copy: Path) -> str:
    """`ok`, `missing` (jamais copié), `behind` (la copie est plus ancienne) ou `shorter` (le fichier a rétréci : la copie est gardée)."""
    if not copy.is_file():
        return "missing"
    a, b = src.stat(), copy.stat()
    if a.st_size < b.st_size:
        return "shorter"
    return "ok" if a.st_size == b.st_size and a.st_mtime_ns <= b.st_mtime_ns else "behind"


def audit() -> dict[str, dict]:
    """Par ensemble : nombre de fichiers et état de leur copie. Lecture seule."""
    out = {}
    for name, pairs in sets().items():
        states = [_state(src, copy) for src, copy in pairs]
        out[name] = {"files": len(pairs), "bytes": sum(src.stat().st_size for src, _ in pairs),
                     **{s: states.count(s) for s in ("ok", "missing", "behind", "shorter")}}
    return out


def protect() -> dict[str, dict]:
    """Recopie ce qui manque ou a changé, puis rend `audit()`."""
    for pairs in sets().values():
        for src, copy in pairs:
            if _state(src, copy) in ("missing", "behind"):
                atomic.write(copy, lambda tmp, s=src: shutil.copy2(s, tmp))
    return audit()


def in_backup(backup: Path, live: sqlite3.Connection) -> list[dict]:
    """`{table, live, backup}` : numéro de la dernière ligne (ces tables ne perdent jamais de ligne) ici et dans une sauvegarde de la base, ouverte sans rien écrire à côté."""
    conn = sqlite3.connect(backup.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
    try:
        return [{"table": t, "live": _last(live, t), "backup": _last(conn, t)} for t in TABLES]
    finally:
        conn.close()


def _last(conn: sqlite3.Connection, table: str) -> int | None:
    """None : la table n'existe pas encore dans cette base. Un `COUNT(*)` relirait toute la table : plus d'une minute et demie sur la sauvegarde réelle."""
    try:
        return conn.execute(f"SELECT MAX(rowid) FROM {table}").fetchone()[0] or 0
    except sqlite3.OperationalError:
        return None
