"""Lecture groupée des signaux réels (`prediction.split = 'live'`).

La table `prediction` a 58 millions de lignes, dont 150 000 de signaux réels. Chercher ceux de quelques milliers de modèles par la clé primaire
`(trial_id, ts, path_id)` relit TOUTES les prédictions de ces modèles (4 000 lignes chacun en médiane : test et holdout d'abord). Pour une longue
liste, on part donc de l'index des seules lignes `live` (`prediction_archive.live_index_hint`), puis on lit ces lignes-là. Mesuré le 22/12/2026
sur la vraie base (8 166 modèles) : 4,4 s à froid, contre environ 150 s. Pour une courte liste (fiche d'un actif, duel), la clé primaire reste
la plus rapide.

Les lignes sortent dans l'ordre de la clé primaire (essai, date, chemin), quelle que soit la voie : certains appelants en gardent les N dernières."""
from __future__ import annotations

import sqlite3
from collections.abc import Iterable

from patrick.tracking.prediction_archive import live_index_hint

FULL_READ_FROM = 150          # à partir de ce nombre de modèles, lire toutes les lignes `live` coûte moins que relire chaque modèle en entier
_CHUNK = 500


def _ids(trial_ids: Iterable[int]) -> list[int]:
    return sorted({int(t) for t in trial_ids if t is not None})


def fetch(conn: sqlite3.Connection, columns: str, trial_ids: Iterable[int], where: str = "", params: tuple = ()) -> list[tuple]:
    """`[(trial_id, *columns)]` des lignes `live` de ces essais, filtrées par `where` (condition SQL sur `prediction`, paramètres `params`)."""
    ids = _ids(trial_ids)
    extra = f" AND {where}" if where else ""
    if len(ids) >= FULL_READ_FROM:
        wanted = set(ids)
        rows = conn.execute(
            f"SELECT trial_id, {columns} FROM prediction WHERE rowid IN "
            f"(SELECT rowid FROM prediction INDEXED BY {live_index_hint(conn)} WHERE split = 'live'){extra} "
            "ORDER BY trial_id, ts, path_id", params)
        return [row for row in rows if row[0] in wanted]
    out: list[tuple] = []
    for start in range(0, len(ids), _CHUNK):
        chunk = ids[start:start + _CHUNK]
        # INDEXED BY : sans lui SQLite peut partir de l'index des lignes `live` et toutes les parcourir pour quelques modèles
        out += conn.execute(
            f"SELECT trial_id, {columns} FROM prediction INDEXED BY sqlite_autoindex_prediction_1 "
            f"WHERE trial_id IN ({','.join('?' for _ in chunk)}) AND split = 'live'{extra} ORDER BY trial_id, ts, path_id",
            (*chunk, *params)).fetchall()
    return out


def latest_ts(conn: sqlite3.Connection, trial_ids: Iterable[int]) -> dict[int, str]:
    """`{essai: date du dernier signal réel}` ; un essai sans signal réel est absent."""
    ids = _ids(trial_ids)
    if len(ids) >= FULL_READ_FROM:
        wanted = set(ids)
        rows = conn.execute(f"SELECT trial_id, MAX(ts) FROM prediction INDEXED BY {live_index_hint(conn)} WHERE split = 'live' GROUP BY trial_id")
        return {t: ts for t, ts in rows if t in wanted}
    out = {}
    for trial_id in ids:          # un MAX par essai : la clé primaire est lue à rebours, le signal le plus récent est au bout
        ts = conn.execute("SELECT MAX(ts) FROM prediction INDEXED BY sqlite_autoindex_prediction_1 WHERE trial_id = ? AND split = 'live'",
                          (trial_id,)).fetchone()[0]
        if ts is not None:
            out[trial_id] = ts
    return out
