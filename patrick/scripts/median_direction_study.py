"""QT3 (25/12/2026) : le sens lu sur P(hausse) comparée à sa médiane récente fait-il mieux que la classe annoncée ? Lecture seule.

    python scripts/median_direction_study.py [--with-backfill] [--min-history 0 20]

Signaux réels des champions, jugés. La médiane d'un modèle ne lit que ses propres P(hausse) d'avant (`validation/direction.py`). Écart par signal
avec la classe, incertitude à 95 % par blocs de semaines comme la page « Résultat réel ». Rapport :
`docs/research/mesures-lot-a-2026-12-26.md`.
"""
from __future__ import annotations

import argparse
import math
import sqlite3

import numpy as np
import pandas as pd

from patrick.config.targets import is_withdrawn_target
from patrick.core import paths
from patrick.core.direction_classes import UP_CLASSES
from patrick.tracking import live_board
from patrick.validation.direction import direction_from_p_up


def load(conn: sqlite3.Connection) -> pd.DataFrame:
    d = pd.read_sql("SELECT trial_id, ts, y_true, y_pred, p_up, live_backfill FROM prediction WHERE rowid IN "
                    "(SELECT rowid FROM prediction INDEXED BY idx_pred_split WHERE split = 'live')", conn)
    d = d.merge(pd.read_sql("SELECT trial_id, target, horizon FROM champion", conn), on="trial_id")
    d = d[~d.target.map(is_withdrawn_target)]
    d["day"] = pd.to_datetime(d.ts.str[:10])
    d = d.sort_values(["trial_id", "day"]).drop_duplicates(["trial_id", "day"], keep="last")
    d["median"] = np.concatenate([direction_from_p_up(g.to_numpy()) for _, g in d.groupby("trial_id", sort=True).p_up])
    d["history"] = d.groupby("trial_id").cumcount()
    d = d[d.y_true.notna() & d.p_up.notna()].copy()
    d["up"] = up = d.y_true >= 0.5                                       # une ligne live porte déjà 0 ou 1, pas une classe
    d["week"] = d.day - pd.to_timedelta(d.day.dt.weekday, unit="D")
    d["class_hit"] = (d.y_pred.round().isin(UP_CLASSES) == up).astype(int)
    d["median_hit"] = ((d["median"] == 1) == up).astype(int)
    d["half_hit"] = ((d.p_up >= 0.5) == up).astype(int)
    return d


def gap(g: pd.DataFrame, rule: str) -> tuple[float, float, float]:
    """Écart moyen avec la classe et son intervalle : mêmes blocs, mêmes retards et même quantile que `live_board.block_interval`."""
    x = (g[rule] - g.class_hit).astype(float)
    mean, horizon = float(x.mean()), float(g.horizon.mean())
    e = (x - mean).groupby(g.week).sum().sort_index().to_numpy()
    sizes = g.groupby("week").size().to_numpy()
    lags = min(math.ceil(horizon / live_board.WEEK_DAYS), len(e) - 1)
    var = float((e ** 2).sum() + 2 * sum((1 - k / (lags + 1)) * (e[k:] * e[:-k]).sum() for k in range(1, lags + 1)))
    half = live_board._t95(sizes.sum() ** 2 / (sizes ** 2).sum() / (1 + horizon / live_board.WEEK_DAYS) - 1) * math.sqrt(max(var, 0.0)) / len(x)
    return mean, mean - half, mean + half


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--with-backfill", action="store_true", help="aussi les signaux reconstitués après coup")
    ap.add_argument("--min-history", type=int, nargs="+", default=[0, 20])
    a = ap.parse_args()
    d = load(sqlite3.connect(f"{(paths.data_root() / 'patrick.db').as_uri()}?mode=ro", uri=True))
    if not a.with_backfill:
        d = d[d.live_backfill == 0]
    for history in a.min_history:
        q = d[d.history >= history]
        print(f"\n## au moins {history} signaux passés : {len(q)} signaux, {q.trial_id.nunique()} modèles, {q.week.nunique()} semaines, "
              f"{q.day.min().date()} -> {q.day.max().date()}, hausses {100 * q.up.mean():.1f} %")
        for name, g in [("tout", q), *((f"h{h}", g) for h, g in q.groupby("horizon"))]:
            if len(g) < 300 or g.week.nunique() < live_board.MIN_BLOCKS:
                continue
            cells = [f"{label} {100 * g[rule].mean():.1f} % ({100 * m:+.1f} pt [{100 * lo:+.1f} ; {100 * hi:+.1f}])"
                     for label, rule in (("médiane", "median_hit"), ("P >= 50 %", "half_hit")) for m, lo, hi in [gap(g, rule)]]
            print(f"  {name:<5} n={len(g):<6} classe {100 * g.class_hit.mean():.1f} %   " + "   ".join(cells))


if __name__ == "__main__":
    main()
