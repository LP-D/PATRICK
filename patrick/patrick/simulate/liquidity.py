"""Coût de transaction qui dépend de la liquidité (I11 des 200 idées, 2026-12-11).

Le simulateur appliquait un spread fixe (`SimParams.spread_bps`, prérempli par classe d'actifs) : le même un jour calme et en plein krach,
limite actée dans KNOWN_ISSUES (« coûts proportionnels »). Avec `SimParams.liquidity_spread`, le demi-spread payé à chaque échange est
estimé jour par jour par Corwin et Schultz (2012) à partir des plus hauts et plus bas (`earnings.engine.corwin_schultz`) :

- estimation du jour t sur les séances (t-1, t), donc connue à la clôture de t ;
- médiane glissante sur `window` séances (l'estimateur d'un seul jour est très bruité ; négatif ramené à 0) ;
- jamais sous le demi-spread fixe saisi (plancher) : l'estimateur sous-estime le spread des titres très liquides.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

DEFAULT_WINDOW = 21
MIN_PERIODS = 5


def half_spread_bps(ohlc: pd.DataFrame, window: int = DEFAULT_WINDOW) -> pd.Series:
    """Demi-spread relatif estimé, en points de base, indexé par séance (NaN tant qu'il n'y a pas `MIN_PERIODS` estimations)."""
    from patrick.earnings.engine import corwin_schultz

    px = ohlc[["High", "Low"]].dropna()
    px = px[(px["High"] > 0) & (px["Low"] > 0)]
    spread = pd.Series(corwin_schultz(px["High"].to_numpy(), px["Low"].to_numpy()), index=px.index).shift(1)   # (t-1, t)
    return spread.rolling(window, min_periods=MIN_PERIODS).median() * 1e4 / 2.0


def daily_spread_bps(ohlc: pd.DataFrame | None, index: pd.DatetimeIndex, floor_bps: float,
                     window: int = DEFAULT_WINDOW) -> pd.Series | None:
    """Demi-spread de chaque séance de `index` (le dernier connu reporté), au moins `floor_bps` ; None sans plus hauts / plus bas."""
    if ohlc is None or not {"High", "Low"} <= set(ohlc.columns):
        return None
    est = half_spread_bps(ohlc, window)
    if est.dropna().empty:
        return None
    out = est.reindex(est.index.union(index)).ffill().reindex(index)
    return np.maximum(out.fillna(floor_bps), floor_bps)
