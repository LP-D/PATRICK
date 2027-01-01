"""VF22 (2027-01-01) : les modèles perdent-ils en réussite réelle quand ils vieillissent ?

Âge d'un signal = séances entre le dernier jour que le modèle a appris (`champions.training_data_end`) et le jour du signal, moins l'horizon :
à 30 séances, même un modèle entraîné ce matin s'arrête 30 séances plus tôt, ce retard n'est pas de la vieillesse. Signaux réels jugés des
champions, barres de rattrapage exclues.

Comparer des tranches d'âge brutes trompe : les modèles âgés sont jugés plus tard, dans un autre marché. `gap` compare donc, SEMAINE PAR
SEMAINE, la réussite des modèles âgés et des modèles récents. Les intervalles se lisent entre semaines (ADR 0053). Lecture seule."""
from __future__ import annotations

import math
import sqlite3
from collections import defaultdict

import numpy as np

from patrick.tracking import live_board, live_rows
from patrick.tracking.champions import training_data_end

EDGES = (5, 10, 20, 40)          # séances : 0 à 5, 6 à 10, 11 à 20, 21 à 40, plus de 40
OLD_FROM = 10                    # au-delà, un modèle compte comme âgé dans la comparaison à semaine égale
MIN_WEEK = 30                    # signaux de chaque côté pour qu'une semaine compte


def bucket(age: int) -> str:
    low = 0
    for high in EDGES:
        if age <= high:
            return f"{low}-{high}"
        low = high + 1
    return f"{low}+"


def weekly_gap(rows: list[dict]) -> dict:
    """Écart de réussite « âgés moins récents », moyenne des écarts de chaque semaine et intervalle à 95 % entre semaines : variance de
    Newey-West jusqu'à l'horizon moyen (deux semaines voisines partagent des séances), loi de Student. None sous `live_board.MIN_BLOCKS` semaines."""
    sides: dict = defaultdict(lambda: ([], []))
    for r in rows:
        sides[r["week"]][r["age"] > OLD_FROM].append(r["hit"])
    gaps = np.array([np.mean(old) - np.mean(new) for _, (new, old) in sorted(sides.items()) if min(len(new), len(old)) >= MIN_WEEK])
    out = {"weeks": len(gaps), "gap": float(gaps.mean()) if len(gaps) else None, "lo": None, "hi": None}
    if len(gaps) < live_board.MIN_BLOCKS:
        return out
    n, centred = len(gaps), gaps - gaps.mean()
    lags = min(math.ceil(np.mean([r["horizon"] for r in rows]) / live_board.WEEK_DAYS), n - 1)
    var = float(centred @ centred) + sum(2 * (1 - k / (lags + 1)) * float(centred[k:] @ centred[:-k]) for k in range(1, lags + 1))
    from scipy import stats
    half = float(stats.t.ppf(0.975, n - 1)) * math.sqrt(max(var, float(centred @ centred)) / (n * (n - 1)))
    return {**out, "lo": out["gap"] - half, "hi": out["gap"] + half}


def measure(conn: sqlite3.Connection) -> dict:
    """`{"n", "buckets": [{key, n, rate, up_rate, ci_low, ci_high}], "gap": weekly_gap}`."""
    horizons = {int(t): int(h) for t, h in conn.execute("SELECT trial_id, horizon FROM champion WHERE trial_id IS NOT NULL")}
    found = live_rows.fetch(conn, "ts, y_pred, y_true", list(horizons), "y_true IS NOT NULL AND y_pred IS NOT NULL AND COALESCE(live_backfill, 0) = 0")
    ends = training_data_end(conn, sorted({r[0] for r in found}))
    found = [r for r in found if r[0] in ends]
    if not found:
        return {"n": 0, "buckets": [], "gap": weekly_gap([])}
    days = np.array([str(r[1])[:10] for r in found], dtype="datetime64[D]")
    gaps = np.busday_count(np.array([ends[r[0]] for r in found], dtype="datetime64[D]"), days)
    weeks = np.busday_offset(days, 0, roll="backward", weekmask="Mon")
    rows = [{"age": max(0, int(g) - horizons[t]), "week": str(w), "horizon": horizons[t], "up": int(y >= 0.5), "hit": int((p >= 2) == (y >= 0.5))}
            for (t, _, p, y), g, w in zip(found, gaps, weeks, strict=True)]
    acc: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        acc[bucket(r["age"])].append(r)
    buckets = []
    for key in sorted(acc, key=lambda k: int(k.split("-")[0].rstrip("+"))):
        mine = acc[key]
        ci = live_board.block_interval(live_board.week_blocks((r["week"], r["hit"], r["horizon"]) for r in mine))
        buckets.append({"key": key, "n": len(mine), "rate": float(np.mean([r["hit"] for r in mine])), "up_rate": float(np.mean([r["up"] for r in mine])),
                        "ci_low": ci[0] if ci else None, "ci_high": ci[1] if ci else None})
    return {"n": len(rows), "buckets": buckets, "gap": weekly_gap(rows)}
