"""Régression MIDAS (Ghysels, Santa-Clara et Valkanov 2004) : une cible mensuelle expliquée par des valeurs quotidiennes (VO25).

    y_m = a + b · somme_k phi_k(w) x_{k jours avant la date d'information de m} + c' z_m + e_m,   phi_k(w) proportionnel à (1 - (k-1)/K)^(w-1)

Un seul paramètre de forme, w >= 1. À w = 1 les poids sont égaux : l'agrégation simple est le cas particulier contre lequel la MIDAS se juge.
À w donné le reste est une régression ordinaire ; seul w passe par un optimiseur. Les poids servent aussi au GARCH-MIDAS (`regime_vol`).

`dates` est la date à laquelle on prévoit : seules les valeurs quotidiennes datées STRICTEMENT avant entrent. Pour une série publiée en retard,
l'indexer d'abord sur ses dates de disponibilité (`data.publication_lag.to_availability_index`).
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.optimize import minimize_scalar

W_MAX = 60.0
MIN_MONTHS = 60


def beta_weights(k: int, w: float) -> np.ndarray:
    """Poids décroissants de somme 1 ; indice 0 = valeur la plus récente ; w = 1 : poids égaux."""
    if k < 1 or w < 1:
        raise ValueError("k >= 1 et w >= 1 attendus.")
    raw = (1.0 - np.arange(k) / k) ** (w - 1.0)
    return raw / raw.sum()


def lag_matrix(values: pd.Series, dates: pd.DatetimeIndex, k: int) -> np.ndarray:
    """Pour chaque date, les `k` dernières observations de `values` datées strictement avant (colonne 0 = la plus récente). NaN s'il en manque."""
    s = pd.Series(values).dropna().sort_index()
    if len(s) < k:
        raise ValueError(f"Série trop courte pour {k} retards ({len(s)} observations).")
    pos = s.index.searchsorted(pd.DatetimeIndex(dates), side="left")
    v = s.to_numpy(dtype=float)
    idx = pos[:, None] - 1 - np.arange(k)[None, :]
    return np.where(idx >= 0, v[np.clip(idx, 0, None)], np.nan)


def _ols(y, lags, z, w) -> tuple[np.ndarray, float]:
    A = np.column_stack([np.ones(len(y)), lags @ beta_weights(lags.shape[1], w), z])
    coef, *_ = np.linalg.lstsq(A, y, rcond=None)
    return coef, float(np.sum((y - A @ coef) ** 2))


def _best_w(y, lags, z) -> float:
    """Minimum sur log(w) : une grille grossière d'abord, la somme des carrés pouvant avoir plusieurs creux."""
    grid = np.linspace(0.0, np.log(W_MAX), 13)
    sse = [_ols(y, lags, z, float(np.exp(g)))[1] for g in grid]
    i = int(np.argmin(sse))
    lo, hi = grid[max(i - 1, 0)], grid[min(i + 1, len(grid) - 1)]
    res = minimize_scalar(lambda g: _ols(y, lags, z, float(np.exp(g)))[1], bounds=(lo, hi), method="bounded")
    return float(np.exp(res.x)) if res.fun < sse[i] else float(np.exp(grid[i]))


def _aligned(y: pd.Series, daily: pd.Series, k: int, controls: pd.DataFrame | None):
    y = pd.Series(y).replace([np.inf, -np.inf], np.nan).dropna()
    lags = lag_matrix(daily, pd.DatetimeIndex(y.index), k)
    z = np.empty((len(y), 0)) if controls is None else controls.reindex(y.index).to_numpy(dtype=float)
    keep = np.isfinite(lags).all(axis=1) & np.isfinite(z).all(axis=1)
    if keep.sum() < MIN_MONTHS:
        raise ValueError(f"Trop peu de périodes complètes pour une MIDAS ({int(keep.sum())}, minimum {MIN_MONTHS}).")
    if float(np.ptp(lags[keep])) == 0.0 or float(np.ptp(y[keep])) == 0.0:
        raise ValueError("Cible ou variable quotidienne constante : la pente n'est pas identifiable.")
    return y[keep], lags[keep], z[keep]


def fit_midas(y: pd.Series, daily: pd.Series, k: int = 66, controls: pd.DataFrame | None = None) -> dict:
    """`y` indexée par sa date d'information. Renvoie constante, pente, w, poids, R² et celui de l'agrégation simple (w = 1)."""
    target, lags, z = _aligned(y, daily, k, controls)
    t = target.to_numpy()
    w = _best_w(t, lags, z)
    coef, sse = _ols(t, lags, z, w)
    tss = float(np.sum((t - t.mean()) ** 2))
    return {"intercept": float(coef[0]), "slope": float(coef[1]), "controls": [float(c) for c in coef[2:]], "w": w, "weights": beta_weights(k, w),
            "r2": 1 - sse / tss, "r2_flat": 1 - _ols(t, lags, z, 1.0)[1] / tss, "n_obs": len(t)}


def midas_forecasts(y: pd.Series, daily: pd.Series, k: int = 66, controls: pd.DataFrame | None = None, min_train: int = MIN_MONTHS) -> pd.DataFrame:
    """Prévisions hors échantillon, réestimées à chaque période sur les périodes antérieures : `midas`, `flat` (moyenne simple des mêmes `k` jours),
    `none` (constante et contrôles seuls) et la réalisation `actual`. Une ligne n'apprend que de cibles datées avant elle."""
    target, lags, z = _aligned(y, daily, k, controls)
    n, t = len(target), target.to_numpy()
    if n <= min_train + 10:
        raise ValueError(f"Trop peu de périodes pour une prévision hors échantillon ({n}, apprentissage minimal {min_train}).")
    rows = np.empty((n - min_train, 3))
    base = np.column_stack([np.ones(n), z])
    for i in range(min_train, n):
        w = _best_w(t[:i], lags[:i], z[:i])
        for col, shape in ((0, w), (1, 1.0)):
            coef = _ols(t[:i], lags[:i], z[:i], shape)[0]
            rows[i - min_train, col] = np.concatenate([[1.0, lags[i] @ beta_weights(k, shape)], z[i]]) @ coef
        rows[i - min_train, 2] = base[i] @ np.linalg.lstsq(base[:i], t[:i], rcond=None)[0]
    out = pd.DataFrame(rows, index=target.index[min_train:], columns=["midas", "flat", "none"])
    out["actual"] = t[min_train:]
    return out
