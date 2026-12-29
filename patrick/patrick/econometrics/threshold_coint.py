"""Cointégration à seuil (Balke et Fomby 1997) (VO23) : l'écart entre deux séries ne se referme qu'au-delà d'une bande.

    log A_t = c + b log B_t + e_t
    variation de e_t = rho_in e_{t-1}            si |e_{t-1}| <= seuil
                     = rho_out e_{t-1}           sinon          (+ `lags` variations passées dans les deux cas)

L'idée économique : tant que l'écart ne paie pas les frais d'arbitrage, rien ne le ramène. Test : sup-Wald de rho_in = rho_out sur une grille de seuils ;
le seuil n'existe pas sous l'hypothèse nulle, donc la p-value vient d'un bootstrap (résidus multipliés par des N(0,1), robuste à une variance
changeante). Rejeter ne suffit pas : l'effet attendu demande rho_out < rho_in, avec rho_out nettement négatif.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.core import compiled
from patrick.econometrics.sample_size import require

MIN_OBS = 250
TRIM = 0.15
GRID = 40


def _design(e: np.ndarray, lags: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    d = np.diff(e)
    y, prev = d[lags:], e[lags:-1]
    return y, prev, np.column_stack([d[lags - k:len(d) - k] for k in range(1, lags + 1)]) if lags else np.empty((len(y), 0))


def _fit(y, prev, extra, threshold) -> tuple[np.ndarray, float]:
    inside = np.abs(prev) <= threshold
    A = np.column_stack([prev * inside, prev * ~inside, extra])
    coef, *_ = np.linalg.lstsq(A, y, rcond=None)
    return coef, float(np.sum((y - A @ coef) ** 2))


def _sup_wald(y, prev, extra, grid) -> tuple[float, float]:
    linear = np.column_stack([prev, extra])
    sse0 = float(np.sum((y - linear @ np.linalg.lstsq(linear, y, rcond=None)[0]) ** 2))
    sse = [_fit(y, prev, extra, g)[1] for g in grid]
    i = int(np.argmin(sse))
    return len(y) * (sse0 - sse[i]) / sse[i], float(grid[i])


@compiled.loop
def _linear_path(start: np.ndarray, coef: np.ndarray, shocks: np.ndarray) -> np.ndarray:
    """Écart simulé sans seuil : `coef` = vitesse de retour, puis un coefficient par variation passée (la plus récente d'abord)."""
    first = len(start)
    out = np.empty(first + len(shocks))
    out[:first] = start
    past = np.zeros(first)                                     # une place de trop : évite un tableau vide sans retard
    for k in range(first - 1):
        past[k] = start[first - 1 - k] - start[first - 2 - k]
    for t in range(len(shocks)):
        drift = 0.0
        for k in range(first - 1):
            drift += coef[k + 1] * past[k]
        level = out[first + t - 1]
        step = coef[0] * level + drift + shocks[t]
        out[first + t] = level + step
        for k in range(first - 2, 0, -1):
            past[k] = past[k - 1]
        past[0] = step
    return out


def threshold_cointegration(a: pd.Series, b: pd.Series, *, lags: int = 1, reps: int = 199, seed: int = 0) -> dict:
    """`a`, `b` : niveaux strictement positifs. Rend la relation de long terme, le seuil (écart en log), les deux vitesses, leurs demi-vies, la p-value du
    seuil et celle d'Engle-Granger (sans cointégration, les vitesses ne veulent rien dire)."""
    from statsmodels.tsa.stattools import coint

    d = pd.concat([pd.Series(a).rename("a"), pd.Series(b).rename("b")], axis=1).replace([np.inf, -np.inf], np.nan).dropna()
    require(len(d), MIN_OBS, "une cointégration à seuil")
    if (d <= 0).any().any():
        raise ValueError("Des niveaux strictement positifs sont attendus.")
    la, lb = np.log(d["a"].to_numpy()), np.log(d["b"].to_numpy())
    if float(np.ptp(la)) == 0.0 or float(np.ptp(lb)) == 0.0:
        raise ValueError("Série constante : pas de relation de long terme à estimer.")
    slope, const = np.polyfit(lb, la, 1)
    e = la - const - slope * lb
    y, prev, extra = _design(e, lags)
    grid = np.unique(np.quantile(np.abs(prev), np.linspace(TRIM, 1 - TRIM, GRID)))
    stat, threshold = _sup_wald(y, prev, extra, grid)
    linear = np.column_stack([prev, extra])
    coef0 = np.linalg.lstsq(linear, y, rcond=None)[0]
    resid0 = y - linear @ coef0
    rng, null = np.random.default_rng(seed), np.empty(reps)
    for r in range(reps):                                                        # série simulée sous l'ajustement linéaire, écart reconstruit pas à pas
        shocks = resid0 * rng.standard_normal(len(resid0))
        ys, ps, xs = _design(_linear_path(e[:lags + 1].copy(), coef0, shocks), lags)
        null[r] = _sup_wald(ys, ps, xs, np.unique(np.quantile(np.abs(ps), np.linspace(TRIM, 1 - TRIM, GRID))))[0]
    coef, _ = _fit(y, prev, extra, threshold)
    half = [float(np.log(0.5) / np.log1p(c)) if -1 < c < 0 else None for c in coef[:2]]
    return {"slope": float(slope), "intercept": float(const), "threshold": threshold, "speed_inside": float(coef[0]), "speed_outside": float(coef[1]),
            "speed_linear": float(coef0[0]), "half_life_inside": half[0], "half_life_outside": half[1], "sup_wald": stat,
            "pvalue": float((1 + np.sum(null >= stat)) / (reps + 1)), "coint_pvalue": float(coint(la, lb)[1]),
            "share_outside": float(np.mean(np.abs(prev) > threshold)), "gap": pd.Series(e, index=d.index), "n_obs": len(d)}


def simulate_threshold_pair(n: int, threshold: float, speed_outside: float, *, speed_inside: float = 0.0, sigma: float = 0.01, seed: int = 0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    lb, e = np.cumsum(rng.standard_normal(n) * 0.01), np.zeros(n)
    u = rng.standard_normal(n) * sigma
    for t in range(1, n):
        e[t] = e[t - 1] * (1 + (speed_inside if abs(e[t - 1]) <= threshold else speed_outside)) + u[t]
    return pd.DataFrame({"a": np.exp(4 + lb + e), "b": np.exp(4 + lb)}, index=pd.bdate_range("2005-01-03", periods=n))
