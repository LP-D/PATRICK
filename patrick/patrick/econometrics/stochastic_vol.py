"""Volatilité stochastique log-AR(1), estimée puis filtrée par particules (VO5).

    r_t = exp(x_t / 2) z_t,   x_t = mu + phi (x_{t-1} - mu) + eta e_t

`features/spike.particle_filter_vol` filtre déjà ce modèle, mais avec des paramètres fixés par règle ; ici mu, phi et eta sont estimés. Départ :
quasi-vraisemblance de Harvey, Ruiz et Shephard (1994), un filtre de Kalman sur log r². Puis vraisemblance du filtre particulaire, avec les mêmes tirages
à chaque évaluation et un rééchantillonnage continu (Malik et Pitt 2011) : sans eux la vraisemblance saute d'un point à l'autre et l'optimiseur se perd.
"""
from __future__ import annotations

from math import exp, log, pi

import numpy as np
import pandas as pd
from scipy.optimize import minimize

from patrick.econometrics.sample_size import MINIMUM, require

_LOG_CHI2_MEAN = -1.2703628454614782
_LOG_CHI2_VAR = pi ** 2 / 2
_BAD = 1e10


def _unpack(x) -> tuple[float, float, float]:
    return float(x[0]), 1.0 / (1.0 + exp(-min(max(x[1], -20.0), 20.0))), exp(min(max(x[2], -6.0), 2.0))


def _qml(x, obs: list[float]) -> float:
    mu, phi, eta = _unpack(x)
    q = eta * eta
    m, p, total = mu, q / max(1 - phi * phi, 1e-8), 0.0
    for v in obs:
        s = p + _LOG_CHI2_VAR
        e = v - m
        total += log(s) + e * e / s
        gain = p / s
        m, p = mu + phi * (m + gain * e - mu), phi * phi * p * (1 - gain) + q
    return 0.5 * total


def _draws(n: int, particles: int, seed: int) -> tuple[np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    return rng.standard_normal((n + 1, particles)), rng.random(n + 1)


def particle_filter(y: np.ndarray, params: tuple[float, float, float], draws) -> tuple[float, np.ndarray]:
    """Log-vraisemblance estimée et variance PRÉVUE E[exp(x_t) | y_1..y_{t-1}] pour t = 1..n+1. `y` en pourcent."""
    mu, phi, eta = params
    noise, uniform = draws
    n, particles = len(y), noise.shape[1]
    grid = np.arange(particles)
    x = mu + eta / np.sqrt(max(1 - phi * phi, 1e-8)) * noise[0]
    loglik, forecast, y2 = 0.0, np.empty(n + 1), y * y
    for t in range(n):
        var = np.exp(x)
        forecast[t] = var.mean()
        logw = -0.5 * (x + y2[t] / var)
        top = logw.max()
        w = np.exp(logw - top)
        total = w.sum()
        loglik += top + log(total / particles)
        order = np.argsort(x)
        cdf = np.cumsum(w[order]) / total
        x = np.interp((grid + uniform[t]) / particles, cdf, x[order])
        x = mu + phi * (x - mu) + eta * noise[t + 1]
    forecast[n] = np.exp(x).mean()
    return loglik - 0.5 * n * log(2 * pi), forecast


def _estimate(y: np.ndarray, *, start=None, refine: int = 40, particles: int = 200, window: int = 1500, seed: int = 0):
    var = float(np.mean(y * y))
    if not var > 0 or float(np.ptp(y)) == 0.0:
        raise ValueError("Série constante : la volatilité stochastique n'est pas identifiable.")
    obs = (np.log(np.maximum(y * y, 1e-4 * var)) - _LOG_CHI2_MEAN).tolist()           # plancher : un rendement nul n'a pas de log
    x0 = np.array([log(var), 3.0, log(0.2)]) if start is None else start
    res = minimize(_qml, x0, args=(obs,), method="Nelder-Mead", options={"maxiter": 300, "xatol": 1e-3, "fatol": 1e-3})
    if refine:
        tail = y[-window:]
        draws = _draws(len(tail), particles, seed)

        def nll(x):
            value = -particle_filter(tail, _unpack(x), draws)[0]
            return value if np.isfinite(value) else _BAD

        simplex = res.x + np.vstack([np.zeros(3), np.diag([0.2, 0.4, 0.25])])
        res = minimize(nll, res.x, method="Nelder-Mead", options={"maxfev": refine, "initial_simplex": simplex, "xatol": 1e-2, "fatol": 1e-2})
    if not np.isfinite(res.fun) or res.fun >= _BAD:
        raise ValueError("Volatilité stochastique : l'estimation n'a pas trouvé de point admissible.")
    return res


def _clean(returns: pd.Series) -> pd.Series:
    s = pd.Series(returns).replace([np.inf, -np.inf], np.nan).dropna()
    require(len(s), MINIMUM["variance"], "une volatilité stochastique")
    return s * 100.0


def fit_sv(returns: pd.Series, *, refine: int = 80, particles: int = 300, window: int = 3000, seed: int = 0) -> dict:
    """`refine` : évaluations de la vraisemblance particulaire après la quasi-vraisemblance (0 = quasi-vraisemblance seule), sur les `window` derniers jours."""
    s = _clean(returns)
    y = s.to_numpy() - float(s.mean())
    mu, phi, eta = _unpack(_estimate(y, refine=refine, particles=particles, window=window, seed=seed).x)
    loglik, forecast = particle_filter(y, (mu, phi, eta), _draws(len(y), 1000, seed))
    return {"params": {"mu": mu, "phi": phi, "eta": eta}, "loglik": loglik, "n_obs": len(s), "scale": "percent",
            "variance": pd.Series(forecast[:-1] / 1e4, index=s.index, name="var")}


def sv_forecasts(returns: pd.Series, min_train: int, refit_every: int, *, refine: int = 40, particles: int = 500, seed: int = 0) -> pd.DataFrame:
    """Variance à un pas (décimale). Paramètres du passé seul ; le filtre repart 250 jours avant chaque bloc, assez pour oublier son départ."""
    s = _clean(returns)
    n = len(s)
    if n <= min_train + 10:
        raise ValueError(f"Série trop courte pour une prévision hors échantillon ({n} observations, apprentissage minimal {min_train}).")
    raw, out, x = s.to_numpy(), np.empty(n - min_train), None
    for start in range(min_train, n, refit_every):
        stop, warm = min(start + refit_every, n), max(0, start - 250)
        mean = raw[:start].mean()
        x = _estimate(raw[:start] - mean, start=x, refine=refine, seed=seed).x
        block = raw[warm:stop] - mean
        out[start - min_train:stop - min_train] = particle_filter(block, _unpack(x), _draws(len(block), particles, seed))[1][start - warm:stop - warm]
    return pd.DataFrame({"var": out / 1e4}, index=s.index[min_train:])


def simulate_sv(n: int, mu: float, phi: float, eta: float, seed: int = 0) -> tuple[pd.Series, np.ndarray]:
    """Rendements décimaux et vraie variance décimale."""
    rng = np.random.default_rng(seed)
    e, z = rng.standard_normal(n), rng.standard_normal(n)
    x = np.empty(n)
    x[0] = mu + eta / np.sqrt(1 - phi * phi) * e[0]
    for t in range(1, n):
        x[t] = mu + phi * (x[t - 1] - mu) + eta * e[t]
    return pd.Series(np.exp(x / 2) * z / 100, index=pd.bdate_range("2005-01-03", periods=n), name="r"), np.exp(x) / 1e4
