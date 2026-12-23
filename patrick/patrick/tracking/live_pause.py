"""Mise en pause d'un modèle dont la prédiction quotidienne échoue plusieurs jours de suite (AM24, 23/12/2026).

`live_failure.n` compte déjà les jours d'échec consécutifs (`relaunch_stats.record_live_failure`), effacés à la première réussite. À partir de
`PAUSE_AFTER`, le modèle n'est plus tenté à chaque passe : un essai tous les `RETRY_DAYS` jours suffit à voir que sa série est revenue, et une
réussite lève la pause d'elle-même. Un modèle en pause échouait déjà : aucun signal n'est perdu, du temps de calcul est gagné pour les autres.
La liste est affichée sur /sante (`listing`) ; `--force-predictions` tente tout le monde. Une ombre (`shadow_challenger`) suit la même règle.
"""
from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta

PAUSE_AFTER = 5
RETRY_DAYS = 3


def _retry_on(last_at: str) -> date:
    return date.fromisoformat(last_at[:10]) + timedelta(days=RETRY_DAYS)


def is_paused(conn: sqlite3.Connection, run_id: str, now: datetime) -> bool:
    """Au moins `PAUSE_AFTER` jours d'échec de suite, et le prochain essai n'est pas encore dû. Base illisible : pas de pause."""
    try:
        row = conn.execute("SELECT n, last_at FROM live_failure WHERE run_id = ?", (run_id,)).fetchone()
    except sqlite3.Error:
        return False
    return row is not None and row[0] >= PAUSE_AFTER and now.date() < _retry_on(row[1])


def listing(conn: sqlite3.Connection, now: datetime) -> list[dict]:
    """Les modèles en pause qui existent encore, du plus ancien échec au plus récent : `{"run_id", "target", "horizon", "shadow", "n", "since",
    "detail", "retry_on"}` (`retry_on` : jour du prochain essai)."""
    try:
        rows = conn.execute(
            "SELECT lf.run_id, r.target, r.horizon, EXISTS (SELECT 1 FROM shadow_challenger s WHERE s.run_id = lf.run_id), lf.n, lf.first_at, "
            "lf.detail, lf.last_at FROM live_failure lf JOIN run r ON r.run_id = lf.run_id WHERE lf.n >= ? ORDER BY lf.n DESC, lf.run_id",
            (PAUSE_AFTER,)).fetchall()
    except sqlite3.Error:
        return []
    return [{"run_id": run_id, "target": target, "horizon": int(horizon), "shadow": bool(shadow), "n": int(n), "since": first_at[:10],
             "detail": detail, "retry_on": _retry_on(last_at).isoformat()}
            for run_id, target, horizon, shadow, n, first_at, detail, last_at in rows if now.date() < _retry_on(last_at)]
