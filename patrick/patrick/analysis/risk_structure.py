"""Ce qui se cache derrière les lignes : part des devises (RP5), lignes qui font un même pari (RP6), durée probable d'un repli (RP8).

Page `/risque`, lecture seule, chargé après le rapport. Les calculs sont dans `risk_covariance.py` et `risk_drawdowns.py` ; leurs réserves, mesurées
dans `docs/research/quant-6-risque-2026-12-26.md`, voyagent avec les chiffres. Tout décrit la période lue ; rien n'est une prévision ni un conseil.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.analysis import portfolio_risk as pr
from patrick.analysis.risk_covariance import currency_risk, exposure_groups
from patrick.analysis.risk_drawdowns import not_recovered
from patrick.analysis.stats_core import jsonable
from patrick.wealth.prices import quote_currency

BASE = "EUR"
# Durée d'un repli : réglages de la mesure (RM19) et écart constaté entre probabilité annoncée et fréquence observée, en points.
MARGINS = {126: 0.06, 252: 0.05}
MIN_DEPTH, MIN_DAYS, PAST_DAYS = 0.05, 1000, 2000


def currency_block(series: dict[str, pd.Series], weights: dict[str, float], prices, lookback: int) -> dict:
    """Part du risque due aux devises de COTATION. Les cours reçus sont déjà en euros : le cours d'origine se retrouve en multipliant par le taux.

    `unknown` : lignes dont la devise ne se déduit pas du symbole (Londres, indices, contrats à terme) ; leur cours n'est pas converti, leur risque
    de change n'est donc compté nulle part."""
    currency = {s: quote_currency(s) for s in series}
    unknown = [{"symbol": s, "weight": weights[s]} for s, c in currency.items() if c is None]
    out: dict = {"available": False, "unknown": unknown, "foreign": False, "reason": None}
    foreign = sorted({c for c in currency.values() if c and c != BASE})
    if not foreign:
        return out
    out["foreign"] = True
    rates = {c: r for c in foreign if (r := prices(f"{BASE}{c}=X")) is not None and len(r)}
    if len(rates) < len(foreign):
        return {**out, "reason": "no_rate"}
    levels = pd.DataFrame(series)
    rate = pd.DataFrame(rates)
    rate = rate.reindex(rate.index.union(levels.index)).ffill().reindex(levels.index)
    local = pd.DataFrame({s: levels[s] * rate[c] if (c := currency[s]) in rates else levels[s] for s in levels})
    both = local.join(1.0 / rate.add_prefix("fx:")).dropna()
    moves = (both / both.shift(1) - 1.0).iloc[1:].iloc[-lookback:]
    fx = moves[[f"fx:{c}" for c in foreign]].rename(columns=lambda c: c[3:])
    got = currency_risk(moves[list(series)], fx, {s: currency[s] or "?" for s in series}, weights)
    if got["available"]:
        got.update(start=str(moves.index[0].date()), end=str(moves.index[-1].date()))
    return {**out, **got}


def groups_block(returns: pd.DataFrame, weights: dict[str, float]) -> dict:
    if returns.shape[1] < 2 or len(returns) < 60:
        return {"available": False, "n_lines": returns.shape[1]}
    got = exposure_groups(pr._ledoit_wolf(returns), weights)
    return {**{k: v for k, v in got.items() if k != "labels"}, "available": True}


def recovery_block(port: pd.Series) -> dict:
    """Probabilité de n'avoir pas retrouvé le plus haut, estimée comme dans la mesure : `PAST_DAYS` séances de rendements au plus, `MIN_DAYS` au moins,
    et seulement pour un repli d'au moins `MIN_DEPTH`, car rien n'a été jugé en dessous."""
    r = np.log1p(port.to_numpy(dtype=float))
    out: dict = {"available": False, "n": len(r), "needed": MIN_DAYS, "min_depth": MIN_DEPTH, "depth": None, "reason": "too_few_days"}
    if len(r) < MIN_DAYS or not np.isfinite(r).all():
        return out
    path = np.concatenate([[0.0], np.cumsum(r)])
    peak = int(path.argmax())
    depth = float(-np.expm1(path[-1] - path[peak]))
    past = r[-PAST_DAYS:]
    out.update(depth=depth, reason="shallow", peak=str(port.index[max(0, peak - 1)].date()), end=str(port.index[-1].date()))
    if depth < MIN_DEPTH or past.std() <= 0:
        return out
    p = not_recovered(depth, list(MARGINS), past.mean(), past.std(), len(past))
    rows = [{"days": d, "probability": float(v), "margin": m, "lo": max(0.0, float(v) - m), "hi": min(1.0, float(v) + m)}
            for (d, m), v in zip(MARGINS.items(), p, strict=True)]
    return {**out, "available": True, "reason": None, "rows": rows}


def structure(holdings: dict, prices, lookback: int = 504) -> dict:
    df, w, series = pr.common_returns(holdings, prices)
    if not len(df):
        return {"available": False}
    return jsonable({"available": True, "currency": currency_block(series, w, prices, lookback), "groups": groups_block(df.iloc[-lookback:], w),
                     "recovery": recovery_block(df @ pd.Series(w))})
