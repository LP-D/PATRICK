"""Retrait du titre des champions à cible macro (FRED), sans rien supprimer d'autre (`patrick champions retire-macro`).

Les séries FRED ne sont plus des cibles depuis le 31/10/2026 (`suspicion.MACRO_TARGET_REASON`), mais leurs champions gardaient leur titre :
aucun run plus récent ne peut les remplacer. Seules les lignes de `champion` partent ; runs, essais, modèles et prédictions restent.

Un run sans titre perd la protection des champions : `patrick archive-predictions` peut déplacer ses prédictions vers le Parquet, et l'historique
permet de le supprimer. Pour que le retrait tienne, la synchronisation (`sync/merge.py`) et `patrick champions init` ne couronnent plus de cible FRED.
"""
from __future__ import annotations

import json
import sqlite3

from patrick.tracking.champion_repair import save_champions
from patrick.validation.suspicion import NON_TARGET_SOURCES

_SOURCES = ", ".join(f"'{s}'" for s in NON_TARGET_SOURCES)


def macro_run(alias: str) -> str:
    """Condition SQL : le run `alias` prédit une série macro. Une configuration illisible n'en est pas une."""
    return (f"(CASE WHEN json_valid({alias}.config_json) THEN json_extract({alias}.config_json, '$.objective.target_source') END "
            f"IN ({_SOURCES}))")


def plan(conn: sqlite3.Connection) -> list[dict]:
    """Titres à retirer, avec toutes leurs colonnes."""
    cur = conn.execute(f"SELECT c.* FROM champion c JOIN run r ON r.run_id = c.run_id WHERE {macro_run('r')} ORDER BY c.target, c.horizon")
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, row, strict=True)) for row in cur.fetchall()]


def apply(conn: sqlite3.Connection, db_path: str, expected: int) -> dict:
    """Retire les titres du plan en une transaction, après avoir enregistré toute la table à côté de la base. `ValueError`, et rien d'écrit,
    si le nombre de titres n'est pas `expected` : la base a changé depuis la simulation."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        rows = plan(conn)
        if len(rows) != expected:
            raise ValueError(f"{len(rows)} titre(s) à retirer au lieu de {expected}")
        undo = save_champions(conn, db_path)
        deleted = sum(conn.execute("DELETE FROM champion WHERE target = ? AND horizon = ? AND run_id = ?",
                                   (r["target"], r["horizon"], r["run_id"])).rowcount for r in rows)
        if deleted != expected:
            raise ValueError(f"{deleted} ligne(s) supprimée(s) au lieu de {expected}")
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return {"retired": deleted, "left": conn.execute("SELECT COUNT(*) FROM champion").fetchone()[0], "undo": undo}


def restore(conn: sqlite3.Connection, undo: str) -> int:
    """Rend, depuis le fichier d'`apply`, les titres de cible macro dont la cellule est encore vide. Rend leur nombre."""
    with open(undo, encoding="utf-8") as fh:
        rows = json.load(fh)
    known = [r[1] for r in conn.execute("PRAGMA table_info(champion)")]          # jamais un nom de colonne venu du fichier
    done = 0
    with conn:
        for row in rows:
            macro = conn.execute(f"SELECT 1 FROM run r WHERE r.run_id = ? AND {macro_run('r')}", (row["run_id"],)).fetchone()
            if macro:
                cols = [c for c in known if c in row]
                done += conn.execute(f"INSERT OR IGNORE INTO champion ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                                     [row[c] for c in cols]).rowcount
    return done
