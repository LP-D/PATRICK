"""Volatilité pilotée par le score à loi de Student (GAS, Creal, Koopman et Lucas 2013 ; Beta-t-EGARCH de Harvey 2013) (VO2).

    r_t = exp(f_t / 2) e_t,  e_t : Student à nu degrés de liberté, ramenée à variance 1
    s_t = (nu + 1) e_t² / (nu - 2 + e_t²) - 1
    f_{t+1} = omega (1 - beta) + beta f_t + alpha s_t

Le score s_t est borné par nu : un saut isolé ne relève la variance que d'une quantité limitée, là où un GARCH ajoute alpha r_t² sans borne.
Rendements décimaux en entrée, estimation en pourcent ; f est le log de la variance.
"""
from __future__ import annotations

from math import exp, lgamma, log, log1p, pi

import numpy as np
import pandas as pd
from scipy.optimize import minimize

from patrick.econometrics.sample_size import MINIMUM, require

_BAD = 1e10
_F_LIMIT = 30.0


def _filter(theta, y2: list[float]) -> tuple[float, list[float]]:
    """Log-vraisemblance opposée et f_1..f_{n+1}. Boucle sur des nombres Python : la récurrence n'est pas linéaire, et numba n'est pas une dépendance."""
    omega, alpha, beta, nu = theta
    f, base, k = omega, omega * (1 - beta), nu - 2.0
    half, total, path = 0.5 * (nu + 1), 0.0, [omega]
    for v in y2:
        q = v * exp(-f) / k
        total += 0.5 * f + half * log1p(q)
        f = base + beta * f + alpha * ((nu + 1) * q / (1 + q) - 1)
        if not -_F_LIMIT < f < _F_LIMIT:
            return _BAD, path
        path.append(f)
    const = lgamma(half) - lgamma(nu / 2) - 0.5 * log(pi * k)
    return total - len(y2) * const, path


def _unpack(x) -> tuple[float, float, float, float]:
    """Domaine : alpha >= 0, 0 < beta < 1, nu > 2,05."""
    return float(x[0]), exp(min(x[1], 3.0)), 1.0 / (1.0 + exp(-min(max(x[2], -30.0), 30.0))), 2.05 + exp(min(x[3], 6.0))


def _estimate(y: np.ndarray, start=None) -> dict:
    var = float(np.mean(y * y))
    if not var > 0 or float(np.ptp(y)) == 0.0:
        raise ValueError("Série constante : la variance conditionnelle n'est pas identifiable.")
    y2 = (y * y).tolist()
    x0 = np.array([log(var), log(0.08), 4.0, log(4.0)]) if start is None else np.asarray(start, dtype=float)
    res = minimize(lambda x: _filter(_unpack(x), y2)[0], x0, method="Nelder-Mead", options={"maxiter": 600, "xatol": 1e-3, "fatol": 1e-3})
    if res.fun >= _BAD:
        raise ValueError("GAS-t : l'estimation n'a pas trouvé de point admissible.")
    return {"x": res.x, "theta": _unpack(res.x), "nll": float(res.fun), "converged": bool(res.success)}


def _clean(returns: pd.Series) -> pd.Series:
    s = pd.Series(returns).replace([np.inf, -np.inf], np.nan).dropna()
    require(len(s), MINIMUM["variance"], "un modèle GAS")
    return s * 100.0


def fit_gas_t(returns: pd.Series) -> dict:
    s = _clean(returns)
    y = s.to_numpy() - float(s.mean())
    est = _estimate(y)
    omega, alpha, beta, nu = est["theta"]
    path = _filter(est["theta"], (y * y).tolist())[1]
    return {"params": {"omega": omega, "alpha": alpha, "beta": beta, "nu": nu}, "persistence": beta, "nll": est["nll"], "converged": est["converged"],
            "n_obs": len(s), "scale": "percent", "variance": pd.Series(np.exp(path[:-1]) / 1e4, index=s.index, name="var")}


def gas_t_forecasts(returns: pd.Series, min_train: int, refit_every: int) -> pd.DataFrame:
    """Variance à un pas (décimale), paramètres réestimés tous les `refit_every` jours sur le passé seul, départ à chaud."""
    s = _clean(returns)
    n = len(s)
    if n <= min_train + 10:
        raise ValueError(f"Série trop courte pour une prévision hors échantillon ({n} observations, apprentissage minimal {min_train}).")
    raw, out, x, not_converged = s.to_numpy(), np.empty(n - min_train), None, 0
    for start in range(min_train, n, refit_every):
        stop = min(start + refit_every, n)
        mu = raw[:start].mean()
        est = _estimate(raw[:start] - mu, x)
        x = est["x"]
        not_converged += not est["converged"]
        path = _filter(est["theta"], ((raw[:stop] - mu) ** 2).tolist())[1]
        if len(path) <= stop - 1:
            raise ValueError("GAS-t : le filtre a divergé hors échantillon.")
        out[start - min_train:stop - min_train] = np.exp(path[start:stop])
    frame = pd.DataFrame({"var": out / 1e4}, index=s.index[min_train:])
    frame.attrs["n_not_converged"] = not_converged
    return frame


def simulate_gas_t(n: int, omega: float, alpha: float, beta: float, nu: float, seed: int = 0) -> pd.Series:
    """Rendements décimaux d'un GAS-t de paramètres connus (échelle pourcent)."""
    if nu <= 2 or not 0 <= beta < 1:
        raise ValueError("nu > 2 et 0 <= beta < 1 attendus.")
    e = np.random.default_rng(seed).standard_t(nu, n) * np.sqrt((nu - 2) / nu)
    f, out = omega, np.empty(n)
    for t in range(n):
        out[t] = np.exp(f / 2) * e[t] / 100
        f = omega * (1 - beta) + beta * f + alpha * ((nu + 1) * e[t] ** 2 / (nu - 2 + e[t] ** 2) - 1)
    return pd.Series(out, index=pd.bdate_range("2005-01-03", periods=n), name="r")
