"""Mesure de la dérive des données (PSI) d'un modèle sur un pool de variables déjà construit.

La mesure nocturne (`scripts/daily_predict.py::remeasure_stale_drift`) reconstruit tout le pool de variables d'une cellule pour la mesurer : ~30 s par
cellule, d'où 10 cellules par nuit et 90 cellules mesurées sur 3 400 champions au 01/12/2026 (contrôle « Mesure de la dérive » de /sante toujours
« à surveiller »). La prédiction du jour construit EXACTEMENT ce pool pour chaque champion (`live/predict.py::predict_live`, même chemin que
`live/explain.py::compute_drift_for_ticker_horizon`) : y mesurer le PSI ne coûte presque rien, et chaque cellule est re-mesurée au plus une fois
par `REMEASURE_DAYS` jours (`validation/drift_policy.py`). Module léger exprès : `live/explain.py` charge SHAP.
"""
from __future__ import annotations

import datetime as dt
import sqlite3

import pandas as pd

from patrick.core.clock import utc_today
from patrick.tracking import db as trackdb
from patrick.validation import drift, drift_policy

DRIFT_RECENT_WINDOW = 30


def psi_of_pool(conn: sqlite3.Connection, target: str, horizon: int, full_pool: pd.DataFrame, feature_names: list[str],
                recent_window: int = DRIFT_RECENT_WINDOW) -> dict[str, float] | None:
    """`{variable: PSI}` des variables du modèle qui ont une référence d'entraînement, sur les `recent_window` dernières lignes complètes du pool ;
    `None` quand le pool n'a pas assez de lignes complètes ou qu'aucune variable n'a de référence (modèle exporté avant les références)."""
    if any(c not in full_pool.columns for c in feature_names):
        return None
    recent = full_pool[feature_names].dropna()
    if len(recent) < recent_window:
        return None
    recent = recent.tail(recent_window)
    out: dict[str, float] = {}
    for feature in feature_names:
        reference = trackdb.get_drift_reference(conn, target, horizon, feature)
        if reference is not None:
            out[feature] = drift.psi_from_reference(reference, recent[feature].to_numpy())
    return out or None


def record_if_due(conn: sqlite3.Connection, target: str, horizon: int, full_pool: pd.DataFrame, feature_names: list[str],
                  today: dt.date | None = None, recent_window: int = DRIFT_RECENT_WINDOW) -> int | None:
    """Mesure et enregistre le PSI de la cellule si sa dernière mesure est absente ou plus vieille que `REMEASURE_DAYS` ; le nombre de variables
    mesurées, sinon `None`."""
    latest = conn.execute("SELECT MAX(computed_at) FROM drift_psi_history WHERE symbol = ? AND horizon = ?", (target, int(horizon))).fetchone()[0]
    if not drift_policy.needs_remeasure(latest, today or utc_today()):
        return None
    psi = psi_of_pool(conn, target, int(horizon), full_pool, feature_names, recent_window)
    if not psi:
        return None
    trackdb.record_drift_psi_batch(conn, target, int(horizon), psi)
    return len(psi)
