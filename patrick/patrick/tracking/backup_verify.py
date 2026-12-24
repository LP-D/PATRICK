"""Vérification qu'une sauvegarde se restaure (A29) : une sauvegarde jamais relue n'est qu'une promesse.

La plus récente sauvegarde complète (`patrick_backup_*.db`, `tracking/backup.py`) est ouverte en lecture seule absolue (`immutable=1` : SQLite
ne crée ni `-wal` ni `-shm` à côté et n'écrit rien). Contrôles légers, en quelques secondes sur des dizaines de Go :
- l'en-tête annonce exactement les pages du fichier (sauvegarde non tronquée) ;
- la version de schéma est celle d'une base connue ;
- chaque table clé se lit, et n'est pas vide quand la base vivante a des lignes. Une sauvegarde peut en avoir PLUS que la base vivante : le
  duel de fin d'entraînement supprime le run perdant après la copie (15/12/2026 : 8 590 runs sauvegardés, 8 587 en base, faux « PROBLÈME ») ;
- `prediction` (des dizaines de millions de lignes) n'est pas comptée : `COUNT(*)` relisait tout son index sur le disque D:, la vérification
  durait 22 min (15/12/2026). Le numéro de sa dernière ligne (`MAX(rowid)`, immédiat) dit qu'elle n'est pas vide ;
- les derniers enregistrements de `prediction` se relisent (les pages de la fin du fichier sont saines).
`full=True` ajoute `PRAGMA quick_check`, qui relit tout le fichier (plusieurs minutes sur la vraie base).
"""
from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

from patrick.core import paths
from patrick.tracking import backup as backup_mod

KEY_TABLES = ("run", "trial", "champion", "prediction", "fund_strategy", "fund_order")


def latest_backup(dest_dir: Path | str | None = None) -> Path | None:
    """La sauvegarde COMPLÈTE la plus récente, ou None."""
    try:
        folder = Path(dest_dir) if dest_dir else paths.backups_dir()
    except paths.DataRootUnavailable:
        return None
    if not folder.is_dir():
        return None
    files = sorted((p for p in folder.glob("patrick_backup_*.db") if backup_mod.is_complete_backup(p)), key=lambda p: p.name)
    return files[-1] if files else None


def _ro(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{path.as_posix()}?mode=ro&immutable=1", uri=True)


BIG_TABLES = ("prediction",)                    # mesurées par leur dernière ligne, pas comptées (voir l'en-tête)


def _count(conn: sqlite3.Connection, table: str) -> int | None:
    """Lignes de `table` ; pour une table de `BIG_TABLES`, le numéro de sa dernière ligne (0 si vide). `None` si illisible."""
    sql = f"SELECT COALESCE(MAX(rowid), 0) FROM {table}" if table in BIG_TABLES else f"SELECT COUNT(*) FROM {table}"
    try:
        return int(conn.execute(sql).fetchone()[0])          # `table` vient de KEY_TABLES
    except sqlite3.Error:
        return None


def verify(path: Path, live: sqlite3.Connection | None = None, full: bool = False) -> dict:
    """Contrôles de la sauvegarde `path` (voir l'en-tête). `ok` = tous passés ; `checks` = [{name, ok, detail}]."""
    checks: list[dict] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    check("complete", backup_mod.is_complete_backup(path), "en-tête et taille du fichier cohérents")
    try:
        conn = _ro(path)
    except sqlite3.Error as exc:
        check("open", False, str(exc))
        return {"ok": False, "file": str(path), "checks": checks}
    try:
        try:
            version = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0]
            check("schema", version is not None and version > 0, f"migration {version}")
        except sqlite3.Error as exc:
            check("schema", False, str(exc))
        for table in KEY_TABLES:
            n = _count(conn, table)
            live_n = _count(live, table) if live is not None else None
            if n is None:
                check(f"table:{table}", False, "illisible")
            else:
                unit = "dernière ligne n°" if table in BIG_TABLES else "lignes :"
                detail = f"{unit} {n}" + (f" (base vivante : {live_n})" if live_n is not None else "")
                check(f"table:{table}", n > 0 or not live_n, detail)
        try:
            rows = conn.execute("SELECT trial_id, ts, split FROM prediction ORDER BY rowid DESC LIMIT 50").fetchall()
            check("tail", True, f"{len(rows)} dernières prédictions relues")
        except sqlite3.Error as exc:
            check("tail", False, str(exc))
        if full:
            result = conn.execute("PRAGMA quick_check").fetchone()[0]
            check("quick_check", result == "ok", result)
    finally:
        conn.close()
    return {"ok": all(c["ok"] for c in checks), "file": str(path), "checks": checks}


def backups(dest_dir: Path | str | None = None) -> list[Path]:
    """Sauvegardes complètes, la plus récente d'abord."""
    try:
        folder = Path(dest_dir) if dest_dir else paths.backups_dir()
    except paths.DataRootUnavailable:
        return []
    return sorted((p for p in folder.glob("patrick_backup_*.db") if backup_mod.is_complete_backup(p)), key=lambda p: p.name, reverse=True)


class RestoreRefused(RuntimeError):
    pass


def restore_copy(backup: Path, folder: Path, live_db: str | Path) -> dict:
    """IM44 : recopie `backup` dans `folder/patrick.db` et contrôle la copie (`verify`, relecture complète comprise). La base vivante n'est jamais
    ouverte ; la sauvegarde est seulement lue. Refuse un dossier qui contient déjà quelque chose, et celui de la base vivante."""
    backup, folder, home = Path(backup), Path(folder).resolve(), Path(live_db).resolve().parent
    if not backup_mod.is_complete_backup(backup):
        raise RestoreRefused(f"{backup.name} n'est pas une sauvegarde complète.")
    if folder == home or home in folder.parents or folder in home.parents:
        raise RestoreRefused("Ce dossier contient ou touche la base de PATRICK : choisis un dossier à part.")
    if folder.exists() and (not folder.is_dir() or any(folder.iterdir())):
        raise RestoreRefused(f"{folder} n'est pas un dossier vide.")
    folder.mkdir(parents=True, exist_ok=True)
    size = backup.stat().st_size
    free = shutil.disk_usage(folder).free
    if free < size + backup_mod.MIN_FREE_MARGIN_BYTES:
        raise RestoreRefused(f"Espace libre insuffisant dans {folder} : {free / 1e9:.1f} Go pour une copie de {size / 1e9:.1f} Go.")
    part, copy = folder / "patrick.db.part", folder / "patrick.db"
    try:
        shutil.copyfile(backup, part)
        part.replace(copy)
    finally:
        part.unlink(missing_ok=True)                    # copie coupée : jamais prise pour une base
    return verify(copy, full=True)
