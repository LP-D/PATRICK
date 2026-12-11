"""Hypothèses pré-enregistrées et leur verdict (I44 et D42 des 200 idées, 2026-12-11).

Une hypothèse est saisie au lancement (`RunConfig.preregistration` : texte, mesure, sens, seuil, date d'enregistrement) et figée avec la
configuration du run. Le verdict se lit sur la mesure du holdout de l'essai retenu (moyenne par pli de `fold_metric`, partie
« holdout ») : « confirmée » si le critère est rempli, « réfutée » sinon, « en attente » tant que le run n'a pas de holdout.
Lecture seule.
"""
from __future__ import annotations

import json
import sqlite3


def verdict(value: float | None, comparator: str, threshold: float) -> str:
    if value is None:
        return "pending"
    ok = value >= threshold if comparator == ">=" else value <= threshold
    return "confirmed" if ok else "refuted"


def list_hypotheses(conn: sqlite3.Connection, limit: int = 500) -> list[dict]:
    rows = conn.execute(
        "SELECT run_id, target, horizon, status, started_at, config_json FROM run "
        "WHERE config_json LIKE '%\"preregistration\"%' ORDER BY started_at DESC LIMIT ?", (limit,)).fetchall()
    out = []
    for run_id, target, horizon, status, started_at, config_json in rows:
        pre = (json.loads(config_json) or {}).get("preregistration") if config_json else None
        if not pre:
            continue
        hit = conn.execute(
            "SELECT AVG(fm.value) FROM fold_metric fm JOIN trial t ON t.trial_id = fm.trial_id AND t.is_best = 1 "
            "WHERE t.run_id = ? AND fm.split = 'holdout' AND fm.metric = ?", (run_id, pre.get("metric", "AUC_dir"))).fetchone()
        value = float(hit[0]) if hit and hit[0] is not None else None
        out.append({"run_id": run_id, "target": target, "horizon": horizon, "status": status, "started_at": started_at,
                    "hypothesis": pre.get("hypothesis", ""), "metric": pre.get("metric", "AUC_dir"),
                    "comparator": pre.get("comparator", ">="), "threshold": float(pre.get("threshold", 0.52)),
                    "registered_at": pre.get("registered_at", ""), "holdout_value": value,
                    "verdict": verdict(value, pre.get("comparator", ">="), float(pre.get("threshold", 0.52)))})
    return out
