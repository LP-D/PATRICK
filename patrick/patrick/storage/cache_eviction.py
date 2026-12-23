"""Éviction des caches (ADR 0009) : plafond en taille, les moins récemment utilisés partent d'abord.

- `feature_cache` (pools de variables, fichiers Parquet de `features/pool_cache.py`, 126 Go le 28/10/2026) : `evict_feature_cache` retire
  les fichiers les plus anciennement LUS (la lecture met à jour la date du fichier) jusqu'à passer sous le plafond ;
- `vol_model_cache` / `shap_selection_cache` (dans la base) : `prune_db_caches` supprime les entrées plus vieilles que `max_age_days` ;
  `recompress_vol_cache` compresse (zlib, sans perte) les anciennes entrées en clair.

Tout ce qui est évincé se recalcule : l'éviction ne change aucun résultat, elle coûte du temps de calcul à la prochaine demande.
Les suppressions en masse dans la base ne se font jamais avec un worker vivant.
"""
from __future__ import annotations

import heapq
import os
import sqlite3
import time
import zlib
from collections.abc import Callable, Iterator
from datetime import date, timedelta
from pathlib import Path

from patrick.core import paths, settings

KEY_FEATURE_CACHE_MAX_GB = "feature_cache_max_gb"
DEFAULT_FEATURE_CACHE_MAX_GB = 150.0
KEY_VOL_CACHE_KEEP_DAYS = "vol_cache_keep_days"
DEFAULT_VOL_CACHE_KEEP_DAYS = 3      # 04/11/2026 : 751 678 entrées en 11 jours (base de 69 Go) quand rien ne les retirait
MIN_AGE_S = 3600                    # un fichier écrit ou lu depuis moins d'une heure peut servir à un run en cours : jamais évincé
# AM7 (25/11) : un pool cher à recalculer « paraît » plus récent qu'il ne l'est : chaque seconde de calcul vaut COST_BONUS_S secondes
# d'ancienneté en moins, plafonnées à COST_BONUS_MAX_S. Une minute de calcul garde le fichier 4 h de plus qu'un pool gratuit lu au
# même moment ; un pool de dix minutes, 40 h. Sans fichier `.cost` (anciens fichiers) : l'ordre reste celui de la dernière lecture.
COST_BONUS_S = 240.0
COST_BONUS_MAX_S = 40 * 3600.0
DB_CACHE_TABLES = ("vol_model_cache", "shap_selection_cache")


def feature_cache_cap_bytes() -> int:
    value = settings.load().get(KEY_FEATURE_CACHE_MAX_GB, DEFAULT_FEATURE_CACHE_MAX_GB)
    try:
        return int(float(value) * 1e9)
    except (TypeError, ValueError):
        return int(DEFAULT_FEATURE_CACHE_MAX_GB * 1e9)


def vol_cache_keep_days() -> int:
    """Réglage `vol_cache_keep_days` : jours de snapshots gardés dans `vol_model_cache` par l'éviction de fin de job (0 : pas d'éviction)."""
    value = settings.load().get(KEY_VOL_CACHE_KEEP_DAYS, DEFAULT_VOL_CACHE_KEEP_DAYS)
    try:
        return max(0, int(float(value)))
    except (TypeError, ValueError):
        return DEFAULT_VOL_CACHE_KEEP_DAYS


def _cost_s(path: Path) -> float:
    try:
        return max(0.0, float(path.with_suffix(".cost").read_text(encoding="ascii")))
    except (OSError, ValueError):
        return 0.0


def _cache_files(root: Path) -> list[tuple[float, int, str]]:
    """(date de dernière lecture, taille, chemin) de chaque pool. Le dossier donne déjà la date et la taille : sous Windows, aucun fichier n'est
    ouvert (0,2 s pour 2 168 pools à froid, contre 17 s en les interrogeant un par un ; mêmes valeurs)."""
    out = []
    stack = [str(root)]
    while stack:
        try:
            with os.scandir(stack.pop()) as entries:
                for entry in entries:
                    if entry.is_dir(follow_symlinks=False):
                        stack.append(entry.path)
                    elif entry.name.endswith(".parquet"):
                        try:
                            st = entry.stat()
                        except OSError:
                            continue
                        out.append((st.st_mtime, st.st_size, entry.path))
        except OSError:
            continue
    return out


def _eviction_order(files: list[tuple[float, int, str]]) -> Iterator[tuple[int, Path]]:
    """(taille, chemin) dans l'ordre d'éviction : par date effective, celle de dernière lecture rajeunie selon le coût (voir `COST_BONUS_S`).

    Il y a autant de `.cost` que de pools (34 500 le 22/12/2026), sur un disque dur : ouvrir les pools et lire tous leurs `.cost` occupait
    l'essentiel des cinq minutes entre deux entraînements. Le coût ne fait que rajeunir : un pool lu plus récemment que le premier de la file ne peut pas passer devant lui.
    Son `.cost` n'est donc lu que lorsque la file arrive à sa date. L'ordre est celui du tri complet par (date effective, taille, chemin)."""
    files = sorted(files)
    queue: list[tuple[float, int, Path]] = []
    following = 0
    while queue or following < len(files):
        while following < len(files) and (not queue or files[following][0] <= queue[0][0]):     # `<=` : à égalité, la taille départage
            mtime, size, name = files[following]
            path = Path(name)
            heapq.heappush(queue, (mtime + min(COST_BONUS_MAX_S, COST_BONUS_S * _cost_s(path)), size, path))
            following += 1
        _, size, path = heapq.heappop(queue)
        yield size, path


def evict_feature_cache(max_bytes: int | None = None, root: Path | None = None, dry_run: bool = False,
                        now: float | None = None) -> dict:
    """Retire les fichiers les moins récemment utilisés jusqu'à ce que le dossier tienne sous `max_bytes`."""
    root = Path(root) if root is not None else paths.feature_cache_dir()
    cap = feature_cache_cap_bytes() if max_bytes is None else int(max_bytes)
    now = time.time() if now is None else now
    out = {"root": str(root), "files": 0, "bytes": 0, "cap": cap, "removed_files": 0, "removed_bytes": 0}
    if not root.is_dir():
        return out
    files = _cache_files(root)
    total = sum(size for _, size, _ in files)
    out.update(files=len(files), bytes=total)
    order = _eviction_order(files)
    while total > cap and (candidate := next(order, None)) is not None:         # sous le plafond : aucun `.cost` n'est lu
        size, path = candidate
        try:
            if now - path.stat().st_mtime < MIN_AGE_S:      # la vraie date de lecture, pas la date rajeunie par le coût
                continue
        except OSError:
            continue
        if not dry_run:
            try:
                path.unlink()
            except OSError:
                continue
            path.with_suffix(".cost").unlink(missing_ok=True)
        total -= size
        out["removed_files"] += 1
        out["removed_bytes"] += size
    return out


def prune_db_caches(conn: sqlite3.Connection, max_age_days: int = 90, dry_run: bool = False, chunk: int = 5000) -> dict[str, int]:
    """Supprime les entrées de cache de la base plus vieilles que `max_age_days` (par paquets : le verrou d'écriture reste court)."""
    out = {}
    for table in DB_CACHE_TABLES:
        cutoff = f"-{int(max_age_days)} days"
        if dry_run:
            out[table] = conn.execute(f"SELECT COUNT(*) FROM {table} WHERE created_at < datetime('now', ?)", (cutoff,)).fetchone()[0]
            continue
        removed = 0
        while True:
            cur = conn.execute(f"DELETE FROM {table} WHERE rowid IN "
                               f"(SELECT rowid FROM {table} WHERE created_at < datetime('now', ?) LIMIT ?)", (cutoff, chunk))
            conn.commit()
            removed += cur.rowcount
            if cur.rowcount < chunk:
                break
        out[table] = removed
    return out


# `snapshot_id` commence par la date du snapshot (`AAAA-MM-JJ__<clé>__<empreinte>`, voir `DataStore`).
_DATED_SNAPSHOT = "snapshot_id GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]*'"


def evict_vol_cache(conn: sqlite3.Connection, keep_days: int | None = None, *, dry_run: bool = False, chunk: int = 2000,
                    today: date | None = None) -> int:
    """Supprime de `vol_model_cache` les entrées des snapshots datés de plus de `keep_days` jours (défaut : réglage
    `vol_cache_keep_days`, 3 ; 0 : rien). Retourne le nombre d'entrées retirées (à retirer, en `dry_run`).

    La sélection se fait sur la DATE DU SNAPSHOT, lue dans `snapshot_id` (début de la clé primaire, donc dans l'index), et non sur
    `created_at` : `created_at` est la dernière colonne de la ligne, derrière ~100 Ko de JSON ; la lire parcourt toute la chaîne de pages de
    débordement, soit toute la table (60 Go le 04/11/2026) à chaque passage. Un snapshot ne change jamais : une entrée de plus de quelques
    jours ne sert plus qu'à rejouer ce snapshot (reprise d'un run interrompu), qui la recalculera. Un identifiant qui ne commence pas par
    une date n'est jamais évincé.

    Par paquets de `chunk` lignes validés un à un (le verrou d'écriture reste court). Les pages libérées sont réutilisées par les écritures
    suivantes : le fichier cesse de grossir mais ne rétrécit que par `patrick storage vacuum`."""
    days = vol_cache_keep_days() if keep_days is None else keep_days
    if days <= 0:
        return 0
    cutoff = ((today or date.today()) - timedelta(days=days)).isoformat()  # noqa: DTZ011 -- date locale, comme celle des snapshots
    if dry_run:
        return conn.execute(f"SELECT COUNT(*) FROM vol_model_cache WHERE snapshot_id < ? AND {_DATED_SNAPSHOT}", (cutoff,)).fetchone()[0]
    removed = 0
    while True:
        cur = conn.execute("DELETE FROM vol_model_cache WHERE rowid IN "
                           f"(SELECT rowid FROM vol_model_cache WHERE snapshot_id < ? AND {_DATED_SNAPSHOT} LIMIT ?)", (cutoff, chunk))
        conn.commit()
        removed += cur.rowcount
        if cur.rowcount < chunk:
            return removed


def recompress_vol_cache(conn: sqlite3.Connection, chunk: int = 500, limit_rows: int | None = None,
                         progress: Callable[[int, int], None] | None = None) -> dict:
    """Compresse (zlib, sans perte) les entrées en clair de `vol_model_cache`. Reprenable : une entrée déjà compressée est sautée."""
    last, done, saved = 0, 0, 0
    while limit_rows is None or done < limit_rows:
        rows = conn.execute("SELECT rowid, result_json FROM vol_model_cache WHERE rowid > ? ORDER BY rowid LIMIT ?", (last, chunk)).fetchall()
        if not rows:
            break
        updates = []
        for rowid, stored in rows:
            last = rowid
            if isinstance(stored, str):
                packed = zlib.compress(stored.encode(), 6)
                saved += len(stored.encode()) - len(packed)
                updates.append((packed, rowid))
        if updates:
            conn.executemany("UPDATE vol_model_cache SET result_json = ? WHERE rowid = ?", updates)
            conn.commit()
        done += len(updates)
        if progress is not None:
            progress(done, saved)
    return {"recompressed": done, "bytes_saved": saved}
