"""Realized GARCH log-linéaire de Hansen, Huang et Shek (2012), avec une variance quotidienne par l'amplitude comme mesure réalisée (VO1).

    r_t = sqrt(h_t) z_t
    log h_t = omega + beta log h_{t-1} + gamma log x_{t-1}
    log x_t = xi + phi log h_t + tau1 z_t + tau2 (z_t² - 1) + u_t,   u_t ~ N(0, s²)

À (omega, beta, gamma) donnés, log h est une récurrence linéaire et l'équation de mesure une régression : seuls trois paramètres passent par
l'optimiseur, les cinq autres ont une solution exacte (vraisemblance concentrée). Persistance de log h : beta + gamma phi.
Rendements et mesures en décimal ; l'estimation se fait en pourcent.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.optimize import minimize
from scipy.signal import lfilter

from patrick.econometrics.sample_size import MINIMUM, require

_BAD = 1e10
_STARTS = ((0.6, 0.35), (0.75, 0.2), (0.4, 0.5))


def _log_h(theta, log_x: np.ndarray, log_h0: float) -> np.ndarray:
    omega, beta, gamma = theta
    out = np.empty(len(log_x))
    out[0] = log_h0
    out[1:] = lfilter([1.0], [1.0, -beta], omega + gamma * log_x[:-1], zi=np.array([beta * log_h0]))[0]
    return out


def _measurement(log_h: np.ndarray, r: np.ndarray, log_x: np.ndarray) -> tuple[np.ndarray, float]:
    z = r * np.exp(-0.5 * log_h)
    A = np.column_stack([np.ones(len(r)), log_h, z, z * z - 1.0])
    coef, *_ = np.linalg.lstsq(A, log_x, rcond=None)
    return coef, float(np.mean((log_x - A @ coef) ** 2))


def _nll(theta, r, log_x, log_h0) -> float:
    if not -0.999 < theta[1] < 0.999:
        return _BAD
    log_h = _log_h(theta, log_x, log_h0)
    if not np.all(np.abs(log_h) < 50):
        return _BAD
    _, s2 = _measurement(log_h, r, log_x)
    if not s2 > 1e-12:
        return _BAD
    n = len(r)
    return 0.5 * float(np.sum(log_h + r * r * np.exp(-log_h))) + 0.5 * n * float(np.log(s2)) + 0.5 * n


def _estimate(r: np.ndarray, log_x: np.ndarray, start=None) -> dict:
    """`r` en pourcent, `log_x` log de la mesure en pourcent²."""
    if float(np.ptp(r)) == 0.0 or float(np.ptp(log_x)) == 0.0:
        raise ValueError("Série constante : la variance conditionnelle n'est pas identifiable.")
    level, mean_x = float(np.log(np.mean(r * r))), float(np.mean(log_x))
    starts = [np.asarray(start, dtype=float)] if start is not None else [
        np.array([level * (1 - b) - g * mean_x, b, g]) for b, g in _STARTS]
    best = None
    for x0 in starts:
        res = minimize(_nll, x0, args=(r, log_x, level), method="Nelder-Mead", options={"maxiter": 800, "xatol": 1e-5, "fatol": 1e-5})
        if best is None or res.fun < best.fun:
            best = res
    if best is None or best.fun >= _BAD:
        raise ValueError("Realized GARCH : l'estimation n'a pas trouvé de point admissible.")
    log_h = _log_h(best.x, log_x, level)
    coef, s2 = _measurement(log_h, r, log_x)
    return {"theta": best.x, "log_h0": level, "log_h": log_h, "measurement": coef, "s2": s2, "nll": float(best.fun), "converged": bool(best.success)}


def _inputs(returns: pd.Series, measure: pd.Series) -> pd.DataFrame:
    d = pd.concat([pd.Series(returns).rename("r"), pd.Series(measure).rename("x")], axis=1).replace([np.inf, -np.inf], np.nan).dropna()
    d = d[d["x"] > 0]
    require(len(d), MINIMUM["variance"], "un Realized GARCH")
    return pd.DataFrame({"r": d["r"] * 100.0, "lx": np.log(d["x"] * 1e4)})


def fit_realized_garch(returns: pd.Series, measure: pd.Series) -> dict:
    """Paramètres (échelle pourcent), persistance, volatilité filtrée (décimale) et convergence. La moyenne du rendement est retirée."""
    d = _inputs(returns, measure)
    r = d["r"].to_numpy() - float(d["r"].mean())
    est = _estimate(r, d["lx"].to_numpy())
    omega, beta, gamma = (float(v) for v in est["theta"])
    xi, phi, tau1, tau2 = (float(v) for v in est["measurement"])
    return {"params": {"omega": omega, "beta": beta, "gamma": gamma, "xi": xi, "phi": phi, "tau1": tau1, "tau2": tau2, "s2": est["s2"]},
            "persistence": beta + gamma * phi, "converged": est["converged"], "nll": est["nll"], "n_obs": len(d), "scale": "percent",
            "variance": pd.Series(np.exp(est["log_h"]) / 1e4, index=d.index, name="var")}


def realized_garch_forecasts(returns: pd.Series, measure: pd.Series, min_train: int, refit_every: int) -> pd.DataFrame:
    """Variance à un pas (décimale), paramètres réestimés tous les `refit_every` jours sur le passé seul, départ à chaud."""
    d = _inputs(returns, measure)
    n = len(d)
    if n <= min_train + 10:
        raise ValueError(f"Série trop courte pour une prévision hors échantillon ({n} observations, apprentissage minimal {min_train}).")
    raw, lx = d["r"].to_numpy(), d["lx"].to_numpy()
    out, theta, not_converged = np.empty(n - min_train), None, 0
    for start in range(min_train, n, refit_every):
        stop = min(start + refit_every, n)
        est = _estimate(raw[:start] - raw[:start].mean(), lx[:start], theta)
        theta = est["theta"]
        not_converged += not est["converged"]
        out[start - min_train:stop - min_train] = np.exp(_log_h(theta, lx[:stop], est["log_h0"])[start:])
    frame = pd.DataFrame({"var": out / 1e4}, index=d.index[min_train:])
    frame.attrs["n_not_converged"] = not_converged
    return frame


def simulate_realized_garch(n: int, params: dict, seed: int = 0, burn: int = 500) -> pd.DataFrame:
    """Rendements `r` et mesure `x` (décimaux) d'un Realized GARCH de paramètres connus (échelle pourcent), et la vraie variance `h`."""
    p = params
    persistence = p["beta"] + p["gamma"] * p["phi"]
    if not abs(persistence) < 1:
        raise ValueError("beta + gamma phi doit rester entre -1 et 1.")
    rng = np.random.default_rng(seed)
    z, u = rng.standard_normal(n + burn), rng.standard_normal(n + burn) * np.sqrt(p["s2"])
    lh = (p["omega"] + p["gamma"] * p["xi"]) / (1 - persistence)
    r, x, h = np.empty(n + burn), np.empty(n + burn), np.empty(n + burn)
    for t in range(n + burn):
        lx = p["xi"] + p["phi"] * lh + p["tau1"] * z[t] + p["tau2"] * (z[t] ** 2 - 1) + u[t]
        r[t], x[t], h[t] = np.exp(lh / 2) * z[t] / 100, np.exp(lx) / 1e4, np.exp(lh) / 1e4
        lh = p["omega"] + p["beta"] * lh + p["gamma"] * lx
    idx = pd.bdate_range("2005-01-03", periods=n)
    return pd.DataFrame({"r": r[burn:], "x": x[burn:], "h": h[burn:]}, index=idx)
