"""Processus simulés à paramètres connus : sert aux tests (on vérifie que les méthodes retrouvent ce qu'on y a mis) et aux figures du cours.

Les séries sont indexées par des jours ouvrés. Les rendements GARCH sont en POURCENT (comme `arch` les attend)."""
from __future__ import annotations

import numpy as np
import pandas as pd

START = "2010-01-04"


def _index(n: int) -> pd.DatetimeIndex:
    return pd.bdate_range(START, periods=n)


def _shocks(rng: np.random.Generator, n: int, dist: str) -> np.ndarray:
    if dist == "normal":
        return rng.standard_normal(n)
    if dist == "t5":                                    # Student à 5 degrés de liberté, ramenée à variance 1
        return rng.standard_t(5, n) / np.sqrt(5 / 3)
    raise ValueError(f"loi inconnue : {dist}")


def garch11(n: int, omega: float, alpha: float, beta: float, *, gamma: float = 0.0, seed: int = 0, burn: int = 500,
            dist: str = "normal", return_variance: bool = False):
    """GARCH(1,1) (GJR si `gamma` > 0) : r_t = sigma_t z_t, sigma_t^2 = omega + (alpha + gamma 1[r_{t-1}<0]) r_{t-1}^2 + beta sigma_{t-1}^2.
    `return_variance=True` renvoie aussi la vraie variance conditionnelle sigma_t^2 (pour juger une prévision contre la vérité)."""
    persistence = alpha + beta + gamma / 2
    if persistence >= 1 or min(omega, alpha, beta, gamma) < 0:
        raise ValueError("paramètres hors du domaine stationnaire (alpha + beta + gamma/2 < 1, tous positifs)")
    rng = np.random.default_rng(seed)
    z = _shocks(rng, n + burn, dist)
    h = omega / (1 - persistence)
    out = np.empty(n + burn)
    var = np.empty(n + burn)
    prev = 0.0
    for t in range(n + burn):
        h = omega + (alpha + (gamma if prev < 0 else 0.0)) * prev * prev + beta * h if t else h
        prev = np.sqrt(h) * z[t]
        out[t], var[t] = prev, h
    r = pd.Series(out[burn:], index=_index(n), name="r")
    return (r, pd.Series(var[burn:], index=r.index, name="sigma2")) if return_variance else r


def arma(n: int, ar: tuple[float, ...] = (), ma: tuple[float, ...] = (), *, sigma: float = 1.0, const: float = 0.0, seed: int = 0,
         burn: int = 200) -> pd.Series:
    """ARMA(p,q) gaussien : x_t = const + sum phi_i x_{t-i} + e_t + sum theta_j e_{t-j}."""
    rng = np.random.default_rng(seed)
    e = rng.normal(0.0, sigma, n + burn)
    x = np.zeros(n + burn)
    for t in range(n + burn):
        v = const + e[t]
        for i, phi in enumerate(ar, start=1):
            if t - i >= 0:
                v += phi * x[t - i]
        for j, theta in enumerate(ma, start=1):
            if t - j >= 0:
                v += theta * e[t - j]
        x[t] = v
    return pd.Series(x[burn:], index=_index(n), name="x")


def arfima(n: int, d: float, *, seed: int = 0, truncation: int = 2000) -> pd.Series:
    """ARFIMA(0,d,0) : x_t = (1 - L)^(-d) e_t = sum_k psi_k e_{t-k}, psi_0 = 1, psi_k = psi_{k-1}(k - 1 + d)/k (mémoire longue pour 0 < d < 0,5)."""
    rng = np.random.default_rng(seed)
    psi = np.ones(truncation)
    for k in range(1, truncation):
        psi[k] = psi[k - 1] * (k - 1 + d) / k
    e = rng.standard_normal(n + truncation)
    x = np.convolve(e, psi)[truncation:truncation + n]
    return pd.Series(x, index=_index(n), name="x")


def arfima_exact(n: int, d: float, ar: tuple[float, ...] = (), ma: tuple[float, ...] = (), *, sigma: float = 1.0, mean: float = 0.0,
                 seed: int = 0) -> pd.Series:
    """ARFIMA(p,d,q) gaussien EXACT (aucune troncature) : x ~ N(mean, sigma^2 Gamma) tiré par la factorisation de Cholesky de la matrice de
    Toeplitz des autocovariances exactes (`arfima.arfima_acvf`). Coût O(n^3) : réservé aux tests (n <= 4 000)."""
    from scipy.linalg import cholesky, toeplitz

    from patrick.econometrics.arfima import arfima_acvf

    if n > 4000:
        raise ValueError("arfima_exact : n <= 4 000 (factorisation de Cholesky en O(n^3)).")
    gamma = arfima_acvf(d, ar, ma, n)
    chol = cholesky(toeplitz(gamma), lower=True)
    x = mean + sigma * (chol @ np.random.default_rng(seed).standard_normal(n))
    return pd.Series(x, index=_index(n), name="x")


def garch_m(n: int, mu: float, lam: float, omega: float, alpha: float, beta: float, *, risk: str = "vol", gamma: float = 0.0, seed: int = 0,
            burn: int = 500, dist: str = "normal") -> pd.DataFrame:
    """GARCH-M en POURCENT : r_t = mu + lam g(sigma_t^2) + eps_t, eps_t = sigma_t z_t, sigma_t^2 = omega + (alpha + gamma 1[eps_{t-1}<0]) eps_{t-1}^2
    + beta sigma_{t-1}^2, avec g = sigma (`vol`), sigma^2 (`var`) ou ln sigma^2 (`logvar`). Renvoie r, la vraie variance sigma2 et la prime lam g."""
    persistence = alpha + beta + gamma / 2
    if persistence >= 1 or min(omega, alpha, beta) < 0 or alpha + gamma < 0:
        raise ValueError("paramètres hors du domaine stationnaire")
    g = {"vol": np.sqrt, "var": lambda v: v, "logvar": np.log}[risk]
    rng = np.random.default_rng(seed)
    z = _shocks(rng, n + burn, dist)
    h = omega / (1 - persistence)
    r, s2, prem = np.empty(n + burn), np.empty(n + burn), np.empty(n + burn)
    eps = 0.0
    for t in range(n + burn):
        if t:
            h = omega + (alpha + (gamma if eps < 0 else 0.0)) * eps * eps + beta * h
        eps = np.sqrt(h) * z[t]
        prem[t] = lam * g(h)
        r[t], s2[t] = mu + prem[t] + eps, h
    idx = _index(n)
    return pd.DataFrame({"r": r[burn:], "sigma2": s2[burn:], "premium": prem[burn:]}, index=idx)


def dcc(n: int, a: float, b: float, rbar, *, garch: tuple[float, float, float] = (0.05, 0.08, 0.90), seed: int = 0, burn: int = 300) -> tuple[pd.DataFrame, np.ndarray]:
    """DCC-GARCH gaussien (Engle 2002), rendements en POURCENT. z_t ~ N(0, R_t), Q_t = (1 - a - b) Rbar + a z_{t-1} z_{t-1}' + b Q_{t-1},
    R_t = Q_t normalisée ; chaque série r_i,t = sigma_i,t z_i,t avec un GARCH(1,1) de paramètres `garch` = (omega, alpha, beta).
    Renvoie les rendements (colonnes s0, s1, ...) et les vraies corrélations R_t (n, k, k)."""
    rbar = np.asarray(rbar, dtype=float)
    k = rbar.shape[0]
    if a < 0 or b < 0 or a + b >= 1:
        raise ValueError("a, b >= 0 et a + b < 1 attendus")
    omega, alpha, beta = garch
    rng = np.random.default_rng(seed)
    q = rbar.copy()
    z_prev = np.zeros(k)
    h = np.full(k, omega / (1 - alpha - beta))
    eps_prev = np.zeros(k)
    out, corr = np.empty((n + burn, k)), np.empty((n + burn, k, k))
    for t in range(n + burn):
        if t:
            q = (1 - a - b) * rbar + a * np.outer(z_prev, z_prev) + b * q
            h = omega + alpha * eps_prev ** 2 + beta * h
        dq = np.sqrt(np.diag(q))
        rt = q / np.outer(dq, dq)
        z = np.linalg.cholesky(rt) @ rng.standard_normal(k)
        eps = np.sqrt(h) * z
        out[t], corr[t] = eps, rt
        z_prev, eps_prev = z, eps
    df = pd.DataFrame(out[burn:], index=_index(n), columns=[f"s{i}" for i in range(k)])
    return df, corr[burn:]


def random_walk(n: int, *, sigma: float = 1.0, drift: float = 0.0, seed: int = 0) -> pd.Series:
    rng = np.random.default_rng(seed)
    return pd.Series(np.cumsum(drift + rng.normal(0.0, sigma, n)), index=_index(n), name="x")
