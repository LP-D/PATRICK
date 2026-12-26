"""Exécution d'une TRAJECTOIRE DE POIDS continue, là où `backtest.run` n'accepte que des règles (positions -1, 0, +1).

Mêmes conventions que le moteur : poids décidés à la clôture t, exécutés à la clôture t + `lag` (au moins une séance), frais de `backtest.Costs`,
liquidités rémunérées, emprunt des titres vendus, financement du levier, poids qui dérivent entre deux ordres. Sur un portefeuille que les deux
savent décrire, les deux donnent la même courbe (test `test_weight_path_matches_the_engine`).

Une ligne entièrement vide (NaN) de `weights` veut dire « pas d'ordre ce jour-là ». `band` (même unité que les poids) : zone sans transaction ;
un poids sorti de la zone est ramené à son BORD, pas à la cible (Davis et Norman, 1990)."""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.strategylab import limits
from patrick.strategylab.backtest import BacktestError, Costs
from patrick.strategylab.indicators import Market

TD = 252


def simulate(m: Market, weights: pd.DataFrame, costs: Costs, start, end, lag: int = 1, band: pd.DataFrame | float | None = None) -> pd.DataFrame:
    """Journal quotidien : `ret` (net), `ret_gross` (avant frais d'ordre), `cost`, `turnover`, `gross`, `net` (exposition à la clôture)."""
    if lag < 1:
        raise BacktestError("Le délai d'exécution doit être d'au moins une séance.")
    cols = list(weights.columns)
    close = m.close[cols]
    rets = close.pct_change(fill_method=None).fillna(0.0).to_numpy(dtype=float)
    quoted = close.notna().to_numpy()
    target = weights.reindex(m.index).to_numpy(dtype=float)
    has_order = np.isfinite(target).any(axis=1)
    target = np.nan_to_num(target)
    bands = None
    if band is not None:
        frame = band if isinstance(band, pd.DataFrame) else pd.DataFrame(float(band), index=m.index, columns=cols)
        bands = np.nan_to_num(frame.reindex(m.index)[cols].to_numpy(dtype=float))
    i0, i1 = int(m.index.searchsorted(pd.Timestamp(start))), int(m.index.searchsorted(pd.Timestamp(end), side="right")) - 1
    if i1 - i0 < 20:
        raise BacktestError("Période d'étude trop courte (au moins 20 séances avec des cours).")
    before = np.flatnonzero(has_order[:max(i0 - lag + 1, 0)])
    n = i1 - i0 + 1
    out = {k: np.zeros(n) for k in ("ret", "ret_gross", "cost", "turnover", "gross", "net")}
    h, cash = np.zeros(len(cols)), 1.0
    fee = costs.commission + costs.slippage
    for j, i in enumerate(range(i0, i1 + 1)):
        limits.checkpoint()
        prev = cash + h.sum()
        if j:
            h = h * (1 + rets[i])
            rate = costs.cash_rate if cash >= 0 else costs.cash_rate + costs.financing_spread
            cash += cash * rate / TD + float(h[h < 0].sum()) * costs.borrow / TD
        equity = cash + h.sum()
        if equity <= 0:
            raise BacktestError(f"Capital épuisé le {m.index[i].date()}.")
        s = i - lag
        if j == 0 and s >= 0 and not has_order[s] and len(before):
            s = int(before[-1])                                    # première séance : la dernière décision connue
        paid = 0.0
        if s >= 0 and has_order[s]:
            want = target[s]
            if bands is not None:
                now = h / equity
                want = np.clip(now, want - bands[s], want + bands[s])
            delta = np.where(quoted[i], want * equity - h, 0.0)
            traded = float(np.abs(delta).sum())
            paid = traded * fee
            h = h + delta
            cash -= float(delta.sum()) + paid
            out["turnover"][j] = traded / equity
        value = cash + h.sum()
        out["ret"][j] = value / prev - 1
        out["ret_gross"][j] = (value + paid) / prev - 1
        out["cost"][j] = paid / prev
        out["gross"][j], out["net"][j] = np.abs(h).sum() / value, h.sum() / value
    return pd.DataFrame(out, index=m.index[i0:i1 + 1])


def on_schedule(weights: pd.DataFrame, freq: str) -> pd.DataFrame:
    """Garde les décisions de fin de semaine (`weekly`), de mois (`monthly`) ou de chaque séance (`daily`). La dernière séance de la série n'est
    une fin de période que si la période est finie : sinon, tronquer les cours changerait une décision."""
    if freq == "daily":
        return weights
    period = weights.index.to_period({"weekly": "W-FRI", "monthly": "M"}[freq])
    last = np.append(np.asarray(period[1:] != period[:-1]), False)
    return weights.where(pd.Series(last, index=weights.index), np.nan)


def quick_returns(weights: pd.DataFrame, rets: pd.DataFrame, fee: float, lag: int = 1) -> pd.Series:
    """Approximation vectorisée (poids gardés constants entre deux décisions, sans liquidités) : pour les tirages en grand nombre et les
    portefeuilles internes à un signal. Le verdict d'une stratégie vient toujours de `simulate`."""
    held = weights.ffill().fillna(0.0).shift(lag).fillna(0.0)
    turn = held.diff().abs().sum(axis=1)
    return (held.shift(1).fillna(0.0) * rets[weights.columns].fillna(0.0)).sum(axis=1) - turn * fee
