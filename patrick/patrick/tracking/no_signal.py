"""D17 : « pourquoi pas de signal ? » sur `/predictions`. Pour chaque case (cible x horizon), la raison pour laquelle il n'y a pas de
prédiction du jour : pas de modèle, modèle sans prédiction, champion suspect, données arrêtées ou figées, prédiction en retard sur les
données. `None` : la case a son signal du jour.

Les entrées sont celles que la vue lit déjà (`history.latest_predictions_by_target_and_horizon`, `db.asset_last_values`), plus deux
lectures groupées faites une fois par vue : les couples entraînés (`trained_pairs`) et les séries aux cours figés du dernier instantané
(`frozen_series`). Les séries arrêtées viennent de `data_health.stale_targets` (aucun réseau)."""
from __future__ import annotations

import sqlite3
from datetime import date

IN_SESSION_GRACE_DAYS = 5              # écart normal entre la séance en cours et la dernière clôture : 1 jour, 5 sur un pont (Pâques)

# Dans l'ordre où on les teste : la première qui s'applique est la raison affichée.
REASONS = ("untrained", "no_prediction", "suspect", "unknown_class", "not_live", "stale_data", "frozen", "stale_prediction")


def trained_pairs(conn: sqlite3.Connection, targets: list[str], horizons: list[int]) -> set[tuple[str, int]]:
    """Couples (cible, horizon) qui ont au moins un run, quel que soit son état."""
    if not targets or not horizons:
        return set()
    tp = ",".join("?" for _ in targets)
    hp = ",".join("?" for _ in horizons)
    rows = conn.execute(f"SELECT DISTINCT target, horizon FROM run WHERE target IN ({tp}) AND horizon IN ({hp})",
                        tuple(targets) + tuple(horizons)).fetchall()
    return {(str(t), int(h)) for t, h in rows}


def frozen_series(conn: sqlite3.Connection) -> set[str]:
    """Séries écartées pour cours figés (`data_quality_issue`, motif `prix_figes`) au dernier instantané de données."""
    rows = conn.execute(
        "SELECT DISTINCT series FROM data_quality_issue WHERE reason = 'prix_figes' AND snapshot_id = "
        "(SELECT snapshot_id FROM snapshot ORDER BY created_at DESC LIMIT 1)").fetchall()
    return {str(r[0]) for r in rows}


def _session(value) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def reason(pred: dict | None, *, trained: bool, suspect: str | None, signal, last_value: dict | None = None,
           stale: bool = False, frozen: bool = False) -> str | None:
    """La raison (une clé de `REASONS`) pour laquelle la case n'a pas de signal du jour, ou `None`.

    `pred` : la case de `latest_predictions_by_target_and_horizon` (ou `None`) ; `signal` : le signal affiché (`None` s'il n'y en a pas) ;
    `last_value` : `db.asset_last_values()[cible]` ; `stale` / `frozen` : la cible est dans `stale_targets` / `frozen_series`."""
    if not pred:
        return "no_prediction" if trained else "untrained"
    if suspect:
        return "suspect"
    if signal is None:
        return "unknown_class"
    if pred.get("split") != "live":
        return "not_live"
    if stale:
        return "stale_data"
    if frozen:
        return "frozen"
    session, latest = _session(pred.get("ts")), _session((last_value or {}).get("session_date"))
    if session is not None and latest is not None:
        # Un cours en séance ne rend pas le signal de la veille « en retard » : le suivant ne se calcule qu'à la clôture (ADR 0049).
        allowed = 0 if (last_value or {}).get("bar_final", True) else IN_SESSION_GRACE_DAYS
        if (latest - session).days > allowed:
            return "stale_prediction"
    return None
