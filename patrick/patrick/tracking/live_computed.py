"""Jusqu'à quelle clôture chaque modèle a été calculé (`live_computed`, migration 0073, ADR 0050).

L'application et la tâche de nuit font chacune leur passe de prédictions. Une ligne par run : la dernière séance close dont le signal
existe, à sa dernière prédiction réussie. Un signal en base ne suffit pas à le dire : il a pu être écrit avant la clôture, sans que rien
n'ait été relu depuis (jugement des signaux passés compris).
"""
from __future__ import annotations

import sqlite3


def key(run_id: str, split: str = "live") -> str:
    """Le calcul d'une ombre (`split='shadow'`) est noté à part : promue champion, elle doit encore écrire le signal réel de cette clôture."""
    return run_id if split == "live" else f"{split}:{run_id}"


def record(conn: sqlite3.Connection, run_id: str, through: str) -> None:
    """Note que `run_id` vient d'être calculé sur des données qui vont jusqu'à la clôture `through` (`AAAA-MM-JJ`)."""
    with conn:
        conn.execute("INSERT INTO live_computed (run_id, through) VALUES (?, ?) ON CONFLICT(run_id) DO UPDATE SET "
                     "through = excluded.through, computed_at = datetime('now')", (run_id, through))


def moments(conn: sqlite3.Connection) -> dict[str, str]:
    """`{run_id: quand il a été calculé pour la dernière fois}` (UTC, `AAAA-MM-JJ HH:MM:SS`)."""
    return dict(conn.execute("SELECT run_id, computed_at FROM live_computed"))


def moment(conn: sqlite3.Connection, run_id: str) -> str | None:
    row = conn.execute("SELECT computed_at FROM live_computed WHERE run_id = ?", (run_id,)).fetchone()
    return row[0] if row else None


def through(conn: sqlite3.Connection, run_id: str) -> str | None:
    row = conn.execute("SELECT through FROM live_computed WHERE run_id = ?", (run_id,)).fetchone()
    return row[0] if row else None
