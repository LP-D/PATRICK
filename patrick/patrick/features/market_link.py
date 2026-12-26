"""Lien de la cible avec son marché, lu sur des rendements passés : lot 3 des 200 idées quant (26/12/2026). NON BRANCHÉ.

- `residual_momentum` (FE2) : momentum 12-1 de ce que ni le marché ni le secteur n'expliquent (Blitz, Huij et Martens, 2011).
- `split_beta` (FE6) : bêta des séances de baisse et bêta des séances de hausse du marché. `equity_context` ne donne que le bêta total.
- `coskewness` (FE7) : la cible baisse-t-elle quand le marché devient très mobile ? (Harvey et Siddique, 2000)
- `tail_dependence` (FE8) : fréquence des extrêmes communs, rapportée à la fréquence des extrêmes du marché.

`y`, `market` et `sector` sont des rendements logarithmiques déjà alignés sur les dates de la cible (retard de fuseau compris)."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

BETA_WINDOW = 252
MOMENTUM_WINDOW, SKIP = 252, 21
COSKEW_WINDOW = 252
TAIL_WINDOW, TAIL_SHARE = 504, 0.10
MIN_SIDE = 60                 # séances de baisse (ou de hausse) au moins pour estimer un bêta

WINDOWS = {"residual_momentum": 2 * BETA_WINDOW + MOMENTUM_WINDOW, "split_beta": BETA_WINDOW,
           "coskewness": COSKEW_WINDOW, "tail_dependence": TAIL_WINDOW}


def _beta(y: pd.Series, x: pd.Series, window: int) -> pd.Series:
    var = x.rolling(window).var()
    return y.rolling(window).cov(x) / var.where(var > 1e-14)


def residual_momentum(y: pd.Series, market: pd.Series, sector: pd.Series | None = None) -> dict[str, pd.Series]:
    """Somme des résidus de t-251 à t-21, en écarts-types de ces résidus. Le secteur est d'abord débarrassé du marché."""
    e = y - _beta(y, market, BETA_WINDOW) * market
    if sector is not None:
        own = sector - _beta(sector, market, BETA_WINDOW) * market
        e = e - _beta(e, own, BETA_WINDOW) * own
    n = MOMENTUM_WINDOW - SKIP
    past = e.shift(SKIP).rolling(n)
    sd = past.std()
    return {"resmom_12_1": past.sum() / (sd.where(sd > 1e-12) * math.sqrt(n)),
            "resmom_1m": e.rolling(SKIP).sum() / (sd.where(sd > 1e-12) * math.sqrt(SKIP))}


def split_beta(y: pd.Series, market: pd.Series) -> dict[str, pd.Series]:
    out = {}
    for name, side in (("down", market < 0), ("up", market > 0)):
        mm = market.where(side, 0.0).where(market.notna() & y.notna())
        yy = y.where(side, 0.0).where(mm.notna())
        n = side.astype(float).where(mm.notna()).rolling(BETA_WINDOW).sum()
        n = n.where(n >= MIN_SIDE)
        sx, sy = mm.rolling(BETA_WINDOW).sum(), yy.rolling(BETA_WINDOW).sum()
        sxy, sxx = (mm * yy).rolling(BETA_WINDOW).sum(), (mm ** 2).rolling(BETA_WINDOW).sum()
        var = sxx - sx ** 2 / n
        out[f"beta_{name}"] = (sxy - sx * sy / n) / var.where(var > 1e-14)
    out["beta_asym"] = out["beta_down"] - out["beta_up"]
    return out


def coskewness(y: pd.Series, market: pd.Series) -> dict[str, pd.Series]:
    """E[e m²] / (√E[e²] E[m²]), e = résidu de la cible sur le marché et m = marché centré, tous deux sur la même fenêtre."""
    w = COSKEW_WINDOW
    both = y.notna() & market.notna()
    x, z = market.where(both), y.where(both)
    mx, mz = x.rolling(w).mean(), z.rolling(w).mean()
    xx, xz, zz = (x * x).rolling(w).mean(), (x * z).rolling(w).mean(), (z * z).rolling(w).mean()
    xxx, xxz = (x ** 3).rolling(w).mean(), (x * x * z).rolling(w).mean()
    var, cov = xx - mx ** 2, xz - mx * mz
    beta = cov / var.where(var > 1e-14)
    third = xxx - 3 * mx * xx + 2 * mx ** 3                                 # moment centré d'ordre 3 du marché
    cross = xxz - 2 * mx * xz - mz * xx + 2 * mx ** 2 * mz                  # E[(m-Em)² (y-Ey)]
    rest = (zz - mz ** 2) - beta * cov
    return {"coskew_252d": (cross - beta * third) / (np.sqrt(rest.where(rest > 1e-14)) * var)}


def tail_dependence(y: pd.Series, market: pd.Series) -> dict[str, pd.Series]:
    """Part des 10 % pires (meilleures) séances du marché qui sont aussi parmi les 10 % pires (meilleures) de la cible. 0,10 = indépendance."""
    w, n = TAIL_WINDOW, len(y)
    k = int(w * TAIL_SHARE)
    low, high = np.full(n, np.nan), np.full(n, np.nan)
    if n >= w:
        a = np.lib.stride_tricks.sliding_window_view(y.to_numpy(dtype=float), w)
        b = np.lib.stride_tricks.sliding_window_view(market.to_numpy(dtype=float), w)
        ok = np.isfinite(a).all(axis=1) & np.isfinite(b).all(axis=1)
        for out, sign in ((low, 1.0), (high, -1.0)):
            ca = np.partition(sign * a[ok], k - 1, axis=1)[:, k - 1:k]
            cb = np.partition(sign * b[ok], k - 1, axis=1)[:, k - 1:k]
            both = ((sign * a[ok] <= ca) & (sign * b[ok] <= cb)).sum(axis=1) / k
            out[np.flatnonzero(ok) + w - 1] = both
    lo, hi = pd.Series(low, index=y.index), pd.Series(high, index=y.index)
    return {"taildep_low": lo, "taildep_high": hi, "taildep_asym": lo - hi}
