"""Texture de la volatilité de la cible : lot 3 des 200 idées quant (26/12/2026). NON BRANCHÉ.

- `roughness` (FE20) : exposant de Hurst du LOGARITHME DE LA VOLATILITÉ (Gatheral, Jaisson et Rosenbaum, 2018). `spike.rolling_hurst` mesure
  celui du cours. La volatilité du jour vient de l'écart haut-bas (Parkinson) : son bruit de mesure tire l'exposant vers 0, seules ses
  variations se lisent.
- `vol_dynamics` (FE21) : volatilité de la volatilité et effet de levier (corrélation entre rendement et volatilité qui suit)."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

ROUGH_WINDOWS = (126, 252)
ROUGH_LAGS = tuple(range(1, 11))
VOL_WINDOW, STEP, VOV_WINDOW = 21, 5, 63
LEVERAGE_WINDOWS = (63, 252)

WINDOWS = {"roughness": max(ROUGH_WINDOWS) + max(ROUGH_LAGS), "vol_dynamics": max(LEVERAGE_WINDOWS) + STEP + 2}


def log_range_vol(high: pd.Series, low: pd.Series) -> pd.Series:
    span = np.log(high.where(high > 0)) - np.log(low.where(low > 0))
    return np.log(span.where(span > 1e-8) / math.sqrt(4 * math.log(2)))


def roughness(high: pd.Series, low: pd.Series) -> dict[str, pd.Series]:
    """Moitié de la pente de log E[(v(t) - v(t-k))²] sur log k. 0,5 = marche au hasard, 0,1 = rugueux, 0 = bruit pur."""
    v = log_range_vol(high, low).ffill(limit=5)
    k = np.log(np.array(ROUGH_LAGS, dtype=float))
    weight = (k - k.mean()) / ((k - k.mean()) ** 2).sum()
    out = {}
    for w in ROUGH_WINDOWS:
        moments = [((v - v.shift(lag)) ** 2).rolling(w).mean() for lag in ROUGH_LAGS]
        out[f"volhurst_{w}d"] = sum(c * np.log(m.where(m > 1e-14)) for c, m in zip(weight, moments)) / 2
    return out


def vol_dynamics(x: pd.Series) -> dict[str, pd.Series]:
    r = x.diff()
    sd = r.rolling(VOL_WINDOW).std()
    level = np.log(sd.where(sd > 1e-8))
    out = {"volofvol_63d": level.diff(STEP).rolling(VOV_WINDOW).std()}
    for w in LEVERAGE_WINDOWS:
        follow = r.abs().rolling(STEP).mean()                               # |rendements| de t-4 à t, face au rendement de t-5
        out[f"leverage_{w}d"] = r.shift(STEP).rolling(w).corr(follow)
    return out
