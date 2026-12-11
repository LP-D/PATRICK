"""Rapport de différences entre deux runs (I49 des 200 idées, 2026-12-11) : configuration, variables retenues, mesures, prédictions.

Pour deux runs terminés (en général la même cible et le même horizon, mais rien ne l'impose) :
- **configuration** : les clés qui diffèrent (`analysis/compare.config_diff`, même aplatissement que la page de comparaison) ;
- **variables** : celles retenues dans au moins la moitié des plis (`feature_stability`), propres à chacun et communes ;
- **mesures** : moyenne par pli de chaque mesure de l'essai retenu, par partie (test, holdout), et l'écart ;
- **prédictions** : dates communes de l'essai retenu, part des classes prédites différentes, écart de P(hausse), et les dates où les
  deux runs se contredisent sur le sens (P(hausse) de part et d'autre de 0,5), les plus fortes d'abord.

CLI : `patrick diff-runs A B [--json]`. Aucune écriture.
"""
from __future__ import annotations

import json
import sqlite3

import numpy as np
import pandas as pd

from patrick.analysis.compare import config_diff

MIN_FREQ = 0.5
MAX_DATES = 20


def _best_trial(conn: sqlite3.Connection, run_id: str) -> int | None:
    row = conn.execute("SELECT trial_id FROM trial WHERE run_id = ? AND is_best = 1 ORDER BY trial_id DESC LIMIT 1", (run_id,)).fetchone()
    return int(row[0]) if row else None


def _features(conn: sqlite3.Connection, run_id: str) -> set[str]:
    return {r[0] for r in conn.execute("SELECT feature FROM feature_stability WHERE run_id = ? AND selection_freq >= ?", (run_id, MIN_FREQ))}


def _metrics(conn: sqlite3.Connection, trial_id: int | None) -> pd.DataFrame:
    if trial_id is None:
        return pd.DataFrame(columns=["split", "metric", "value"])
    return pd.read_sql_query("SELECT split, metric, AVG(value) AS value FROM fold_metric WHERE trial_id = ? GROUP BY split, metric",
                             conn, params=(trial_id,))


def _predictions(conn: sqlite3.Connection, trial_id: int | None) -> pd.DataFrame:
    if trial_id is None:
        return pd.DataFrame(columns=["ts", "split", "y_pred", "p_up"])
    df = pd.read_sql_query("SELECT substr(ts, 1, 10) AS ts, split, y_pred, p_up FROM prediction WHERE trial_id = ? AND split != 'live'",
                           conn, params=(trial_id,))
    return df.drop_duplicates(["ts", "split"], keep="last")


def diff_runs(conn: sqlite3.Connection, run_a: str, run_b: str) -> dict:
    rows = {r[0]: r for r in conn.execute("SELECT run_id, target, horizon, config_json, status FROM run WHERE run_id IN (?, ?)", (run_a, run_b))}
    missing = [r for r in (run_a, run_b) if r not in rows]
    if missing:
        raise KeyError(", ".join(missing))
    configs = [json.loads(rows[r][3]) if rows[r][3] else {} for r in (run_a, run_b)]
    fa, fb = _features(conn, run_a), _features(conn, run_b)
    ta, tb = _best_trial(conn, run_a), _best_trial(conn, run_b)
    ma, mb = _metrics(conn, ta), _metrics(conn, tb)
    m = ma.merge(mb, on=["split", "metric"], how="outer", suffixes=("_a", "_b")).sort_values(["split", "metric"])
    m["delta"] = m["value_b"] - m["value_a"]
    pa, pb = _predictions(conn, ta), _predictions(conn, tb)
    p = pa.merge(pb, on=["ts", "split"], suffixes=("_a", "_b"))
    preds: dict = {"n_common": len(p)}
    if len(p):
        both = p.dropna(subset=["p_up_a", "p_up_b"])
        opposite = both[(both["p_up_a"] - 0.5) * (both["p_up_b"] - 0.5) < 0].copy()
        opposite["gap"] = (opposite["p_up_a"] - opposite["p_up_b"]).abs()
        preds.update({
            "share_class_differs": float((p["y_pred_a"] != p["y_pred_b"]).mean()),
            "mean_abs_p_up_gap": float((both["p_up_a"] - both["p_up_b"]).abs().mean()) if len(both) else None,
            "share_direction_differs": float(len(opposite) / len(both)) if len(both) else None,
            "opposite_dates": opposite.sort_values("gap", ascending=False).head(MAX_DATES)[["ts", "split", "p_up_a", "p_up_b"]]
                                      .to_dict("records"),
        })
    return {
        "runs": [{"run_id": r, "target": rows[r][1], "horizon": rows[r][2], "status": rows[r][4]} for r in (run_a, run_b)],
        "same_target": (rows[run_a][1], rows[run_a][2]) == (rows[run_b][1], rows[run_b][2]),
        "config_diff": config_diff(configs),
        "features": {"only_a": sorted(fa - fb), "only_b": sorted(fb - fa), "common": sorted(fa & fb),
                     "jaccard": (len(fa & fb) / len(fa | fb)) if fa | fb else None},
        "metrics": [{k: (None if isinstance(v, float) and np.isnan(v) else v) for k, v in row.items()} for row in m.to_dict("records")],
        "predictions": preds,
    }
