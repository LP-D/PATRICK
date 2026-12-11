"""Mesure de la dérive des données (PSI) d'un modèle sur un pool de variables déjà construit.

La mesure nocturne (`scripts/daily_predict.py::remeasure_stale_drift`) reconstruit tout le pool de variables d'une cellule pour la mesurer : ~30 s par
cellule, d'où 10 cellules par nuit et 90 cellules mesurées sur 3 400 champions au 01/12/2026 (contrôle « Mesure de la dérive » de /sante toujours
« à surveiller »). La prédiction du jour construit EXACTEMENT ce pool pour chaque champion (`live/predict.py::predict_live`, même chemin que
`live/explain.py::compute_drift_for_ticker_horizon`) : y mesurer le PSI ne coûte presque rien, et chaque cellule est re-mesurée au plus une fois
par `REMEASURE_DAYS` jours (`validation/drift_policy.py`). Module léger exprès : `live/explain.py` charge SHAP.
"""
from __future__ import annotations

import datetime as dt
import logging
import sqlite3

import pandas as pd

from patrick.core.clock import utc_today
from patrick.tracking import db as trackdb
from patrick.validation import drift, drift_policy

DRIFT_RECENT_WINDOW = 30
logger = logging.getLogger(__name__)


def measure_pool(conn: sqlite3.Connection, target: str, horizon: int, full_pool: pd.DataFrame, feature_names: list[str],
                 recent_window: int = DRIFT_RECENT_WINDOW) -> tuple[dict[str, float], dict[str, float | None]] | None:
    """`({variable: PSI}, {variable: seuil propre})` des variables du modèle qui ont une référence d'entraînement, sur les `recent_window`
    dernières lignes complètes du pool ; `None` quand le pool n'a pas assez de lignes complètes ou qu'aucune variable n'a de référence
    (modèle exporté avant les références).

    A29 (2026-12-08) : PSI à bacs lissés (`drift.PSI_SMOOTHING`) et seuil propre à chaque variable, le quantile 95 % des PSI de ses
    fenêtres de `recent_window` lignes consécutives AVANT la fenêtre mesurée (`drift.psi_null_threshold`) : 30 lignes consécutives d'une
    variable persistante ne sont pas un échantillon de sa loi, et le seuil commun 0,25 alertait sur 98 % des variables mesurées."""
    if any(c not in full_pool.columns for c in feature_names):
        return None
    complete = full_pool[feature_names].dropna()
    if len(complete) < recent_window:
        return None
    recent, history = complete.tail(recent_window), complete.iloc[:-recent_window]
    psi: dict[str, float] = {}
    thresholds: dict[str, float | None] = {}
    for feature in feature_names:
        reference = trackdb.get_drift_reference(conn, target, horizon, feature)
        if reference is not None:
            psi[feature] = drift.psi_from_reference(reference, recent[feature].to_numpy(), smoothing=drift.PSI_SMOOTHING)
            past = history[feature]
            if reference.get("train_end"):
                # Seuil sur la période d'entraînement seulement : avec tout le passé, une dérive commencée avant la fenêtre mesurée
                # entrait dans la loi « sans changement » et relevait le seuil jusqu'au PSI à juger. Une référence plus ancienne (sans
                # `train_end`) garde l'ancien calcul jusqu'à la prochaine exportation du modèle.
                past = past[past.index <= pd.Timestamp(reference["train_end"])]
            thresholds[feature] = drift.psi_null_threshold(reference, past.to_numpy(), recent_window)
    return (psi, thresholds) if psi else None


def psi_of_pool(conn: sqlite3.Connection, target: str, horizon: int, full_pool: pd.DataFrame, feature_names: list[str],
                recent_window: int = DRIFT_RECENT_WINDOW) -> dict[str, float] | None:
    """`{variable: PSI}` de `measure_pool` (sans les seuils)."""
    measured = measure_pool(conn, target, horizon, full_pool, feature_names, recent_window)
    return measured[0] if measured else None


def record_break(conn: sqlite3.Connection, target: str, horizon: int, close: pd.Series | None, trained_until) -> dict | None:
    """I22 : recherche de rupture de la volatilité de la cible (`drift_policy.structural_break`), enregistrée pour la cellule."""
    if close is None:
        return None
    found = drift_policy.structural_break(close, trained_until)
    if found is not None:
        trackdb.record_drift_break(conn, target, int(horizon), found)
    return found


def record_if_due(conn: sqlite3.Connection, target: str, horizon: int, full_pool: pd.DataFrame, feature_names: list[str],
                  today: dt.date | None = None, recent_window: int = DRIFT_RECENT_WINDOW, close: pd.Series | None = None,
                  trained_until=None) -> int | None:
    """Mesure et enregistre le PSI de la cellule si sa dernière mesure est absente ou plus vieille que `REMEASURE_DAYS` ; le nombre de variables
    mesurées, sinon `None`. `close` / `trained_until` (I22) : cours de la cible et date d'entraînement du modèle, pour la recherche de
    rupture faite au même rythme ; une erreur de cette recherche n'empêche pas la mesure du PSI."""
    latest = conn.execute("SELECT MAX(computed_at) FROM drift_psi_history WHERE symbol = ? AND horizon = ?", (target, int(horizon))).fetchone()[0]
    if not drift_policy.needs_remeasure(latest, today or utc_today()):
        return None
    try:
        record_break(conn, target, horizon, close, trained_until)
    except Exception:
        logger.exception("break search failed for %s h=%s", target, horizon)
    measured = measure_pool(conn, target, int(horizon), full_pool, feature_names, recent_window)
    if not measured:
        return None
    trackdb.record_drift_psi_batch(conn, target, int(horizon), measured[0], measured[1])
    return len(measured[0])
