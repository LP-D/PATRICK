"""QT4 (25/12/2026) : Black-Litterman contre sa référence HRP, hors échantillon et frais compris. Lecture seule.

    python scripts/black_litterman_oos.py [--horizons 5 10 20] [--cost-bps 10]

Rejoue `tracking/black_litterman.black_litterman` sur le passé avec les P(hausse) des champions actuels sur leurs plis de test (jamais vues à
l'entraînement du pli) puis sur leur holdout. À chaque révision, toutes les `h` séances : covariance Ledoit-Wolf et tailles de mouvement connues ce
jour-là, dernière P(hausse) d'au plus 14 jours ; poids appliqués à partir de la séance suivante, frais sur la part de poids déplacée.
BIAIS EN FAVEUR de Black-Litterman : les champions ont été choisis entre autres sur ces scores. Un résultat nul ici est donc un résultat fort.
Rapport : `docs/research/mesures-lot-a-2026-12-26.md`.
"""
from __future__ import annotations

import argparse
import sqlite3

import numpy as np
import pandas as pd

from patrick.config import defaults as D
from patrick.core import paths
from patrick.core.perf import TRADING_DAYS
from patrick.data.store import DataStore
from patrick.rl.metrics import bootstrap_sharpe_diff
from patrick.simulate import metrics as sm
from patrick.simulate import moves
from patrick.tracking import black_litterman as bl
from patrick.tracking.covariance import point_in_time_covariance
from patrick.tracking.hrp import hrp_weights

MAX_AGE_DAYS = 14


def signals(conn: sqlite3.Connection, symbols: list[str], horizon: int, split: str, calibrated_only: bool) -> pd.DataFrame:
    """P(hausse) du champion de chaque cible (dates x cibles)."""
    marks = ",".join("?" for _ in symbols)
    champions = conn.execute("SELECT c.target, c.trial_id, COALESCE(json_extract(r.config_json, '$.models.calibration'), 0) FROM champion c "
                             f"JOIN run r ON r.run_id = c.run_id WHERE c.horizon = ? AND c.target IN ({marks})", [horizon, *symbols]).fetchall()
    out = {}
    for target, trial, calibrated in champions:
        if calibrated_only and not calibrated:
            continue
        rows = conn.execute("SELECT substr(ts, 1, 10), p_up FROM prediction INDEXED BY sqlite_autoindex_prediction_1 "
                            "WHERE trial_id = ? AND split = ? AND path_id = -1 AND p_up IS NOT NULL ORDER BY ts", (trial, split)).fetchall()
        if rows:
            s = pd.Series(dict(rows), dtype=float)
            out[target] = s.set_axis(pd.DatetimeIndex(s.index))
    return pd.DataFrame(out).sort_index()


def replay(prices: dict[str, pd.Series], p_up: pd.DataFrame, horizon: int, cost_bps: float) -> dict:
    grid = pd.DataFrame(prices).dropna().index                              # séances communes, comme la covariance
    rets = pd.DataFrame(prices).reindex(grid).pct_change()
    first, last = p_up.index[0], p_up.index[-1]
    days = np.flatnonzero((grid >= first) & (grid <= last))
    curves = {k: [] for k in ("bl", "hrp")}
    turnover = dict.fromkeys(curves, 0.0)
    held: dict[str, pd.Series] = {}
    n_views = []
    dates: list[pd.Timestamp] = []
    for i in days[::horizon]:
        now = grid[i]
        try:
            cov = point_in_time_covariance(prices, now, estimator="ledoit_wolf")
        except ValueError:
            continue
        recent = p_up[(p_up.index <= now) & (p_up.index >= now - pd.Timedelta(days=MAX_AGE_DAYS))]
        view = recent.ffill().iloc[-1].dropna() if len(recent) else pd.Series(dtype=float)
        ref = hrp_weights(cov)
        sizes = {s: moves.move_sizes(prices[s], horizon, before=now + pd.Timedelta(days=1), lookback=5 * TRADING_DAYS) for s in view.index}
        res = bl.black_litterman(cov * TRADING_DAYS, ref, view, horizon, move_sizes=sizes)
        n_views.append(len(res["views"]))
        block = rets.iloc[i + 1:i + 1 + horizon]
        dates += list(block.index)
        for name, w in (("bl", res["weights"]), ("hrp", res["reference"])):
            traded = float((w - held.get(name, pd.Series(0.0, index=w.index))).abs().sum())
            turnover[name] += traded
            value = (1 + block[w.index]).cumprod().mul(w, axis=1)           # poids qui dérivent entre deux révisions
            total = value.sum(axis=1)
            r = total.div(total.shift(1).fillna(1.0)) - 1
            if len(r):
                r.iloc[0] -= traded * cost_bps / 1e4
                held[name] = value.iloc[-1] / total.iloc[-1]
            curves[name] += r.tolist()
    index = pd.DatetimeIndex(dates)
    out = {"n": len(index), "years": len(index) / TRADING_DAYS, "views": float(np.mean(n_views)), "from": index[0].date(), "to": index[-1].date()}
    for name, r in curves.items():
        s = pd.Series(r, index=index)
        eq = (1 + s).cumprod()
        out[name] = {"ret": sm.cagr(eq, 1.0), "vol": sm.annualized_vol(s, TRADING_DAYS), "sharpe": sm.sharpe_ratio(s, periods=TRADING_DAYS),
                     "dd": sm.max_drawdown(eq, 1.0)[0], "turnover": turnover[name] / out["years"]}
    out["diff"] = bootstrap_sharpe_diff(np.array(curves["bl"]), np.array(curves["hrp"]), 1000, block=max(21, horizon))
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--horizons", type=int, nargs="+", default=[5, 10, 20])
    ap.add_argument("--cost-bps", type=float, nargs="+", default=[10.0])
    ap.add_argument("--splits", nargs="+", default=["test", "holdout"])
    ap.add_argument("--exclude", nargs="*", default=[], help="actifs retirés de l'univers (^VIX ne s'achète pas)")
    ap.add_argument("--all-probabilities", action="store_true", help="aussi les P(hausse) de modèles non calibrés")
    a = ap.parse_args()
    conn = sqlite3.connect(f"{(paths.data_root() / 'patrick.db').as_uri()}?mode=ro", uri=True)
    store = DataStore()
    prices = {s: store.load_price(s).dropna() for s in D.DEFAULT_UNIVERSE_YF_TICKERS if s not in a.exclude and store.exists(f"raw_{s}")}
    for split in a.splits:
        for h in a.horizons:
            p_up = signals(conn, list(prices), h, split, not a.all_probabilities)
            for bps in a.cost_bps:
                o = replay(prices, p_up, h, bps)
                d = o["diff"]
                print(f"{split:<8} h={h:<3} {bps:>4.0f} pb  {o['from']} -> {o['to']}  vues {o['views']:.1f} sur {p_up.shape[1]}", flush=True)
                for k in ("bl", "hrp"):
                    m = o[k]
                    print(f"    {k:<4} rendement {100 * m['ret']:+6.2f} %  vol {100 * m['vol']:5.2f} %  Sharpe {m['sharpe']:+.2f}  repli {100 * m['dd']:6.1f} %  "
                          f"rotation {m['turnover']:.1f}/an")
                print(f"    écart de Sharpe {d['diff']:+.2f}  [{d['ci_low']:+.2f} ; {d['ci_high']:+.2f}] à 90 %  p (BL ne bat pas HRP) {d['p_one_sided']:.2f}", flush=True)


if __name__ == "__main__":
    main()
