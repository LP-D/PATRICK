"""Copule en vigne à marges filtrées (RM12 du lot 6, ADR 0066) : la dépendance de queue de chaque paire est estimée, pas supposée.

Vigne en chaîne (D-vine, Aas et al. 2009) de copules de Student : arbre 1, les paires voisines ; arbres suivants, les paires conditionnelles.
Chaque marge garde ses rendements filtrés observés ; la copule fournit des combinaisons que l'histoire n'a pas montrées.
"""
from __future__ import annotations

import math

import numpy as np

from patrick.core.lazy import lazy_module

optimize = lazy_module("scipy.optimize")
special = lazy_module("scipy.special")
stats = lazy_module("scipy.stats")

MIN_DAYS = 500
_EPS = 1e-6


def h_function(u, v, rho: float, nu: float) -> np.ndarray:
    """P(U ≤ u | V = v) pour une copule de Student."""
    x, y = special.stdtrit(nu, u), special.stdtrit(nu, v)
    return special.stdtr(nu + 1, (x - rho * y) / np.sqrt((nu + y * y) * (1 - rho * rho) / (nu + 1)))


def h_inverse(q, v, rho: float, nu: float) -> np.ndarray:
    y = special.stdtrit(nu, v)
    return special.stdtr(nu, special.stdtrit(nu + 1, q) * np.sqrt((nu + y * y) * (1 - rho * rho) / (nu + 1)) + rho * y)


def _fit_pair(u, v) -> tuple[float, float]:
    """ρ par le tau de Kendall, puis ν par vraisemblance profilée (Demarta et McNeil 2005)."""
    from patrick.econometrics.copulas import student_loglik
    rho = float(np.clip(math.sin(math.pi / 2 * stats.kendalltau(u, v).statistic), -0.98, 0.98))
    res = optimize.minimize_scalar(lambda inv: -student_loglik(u, v, rho, 1.0 / inv), bounds=(0.01, 0.48), method="bounded", options={"xatol": 1e-2})
    return rho, float(1.0 / res.x)


def _order(u: np.ndarray) -> list[int]:
    """Chaîne gloutonne : part de la paire la plus liée, prolonge chaque fois le bout le plus lié à une ligne restante."""
    tau = np.abs(stats.spearmanr(u).statistic) if u.shape[1] > 2 else np.ones((2, 2))
    np.fill_diagonal(tau, -1.0)
    chain = list(map(int, np.unravel_index(int(np.argmax(tau)), tau.shape)))
    while len(chain) < u.shape[1]:
        left = [j for j in range(u.shape[1]) if j not in chain]
        a, b = max(left, key=lambda j: tau[chain[0], j]), max(left, key=lambda j: tau[chain[-1], j])
        if tau[chain[0], a] > tau[chain[-1], b]:
            chain.insert(0, a)
        else:
            chain.append(b)
    return chain


def fit_vine(z: np.ndarray) -> dict:
    """Ajuste la vigne à des rendements filtrés (jours × lignes). `pairs[k][i]` : (ρ, ν) de l'arbre k, paire i."""
    z = np.asarray(z, dtype=float)
    T, N = z.shape
    if T < MIN_DAYS or N < 2:
        raise ValueError(f"{T} jours et {N} lignes : il faut au moins {MIN_DAYS} jours et deux lignes.")
    u = stats.rankdata(z, axis=0) / (T + 1.0)
    order = _order(u)
    fwd = [u[:, j] for j in order]                              # F(x_i | voisins de droite) et F(x_(i+k) | voisins de gauche)
    bwd = list(fwd)
    pairs = []
    for k in range(1, N):
        row, nf, nb = [], [], []
        for i in range(N - k):
            a, b = fwd[i], bwd[i + 1]
            rho, nu = _fit_pair(a, b)
            row.append((rho, nu))
            nf.append(np.clip(h_function(a, b, rho, nu), _EPS, 1 - _EPS))
            nb.append(np.clip(h_function(b, a, rho, nu), _EPS, 1 - _EPS))
        pairs.append(row)
        fwd, bwd = nf, nb
    return {"order": order, "pairs": pairs, "n": T}


def simulate_vine(vine: dict, n: int, seed: int = 0) -> np.ndarray:
    """`n` tirages de rangs uniformes (tirages × lignes, dans l'ordre d'origine des colonnes)."""
    order, pairs = vine["order"], vine["pairs"]
    N = len(order)
    w = np.random.default_rng(seed).uniform(_EPS, 1 - _EPS, (n, N))
    out = np.empty((n, N))
    prev: list[np.ndarray] = []                                 # prev[k] = F(x_j | x_(j-1) … x_(j-k)) du dernier j tiré, k = 0 … ; et son pendant avant
    for j in range(N):
        x = w[:, j]
        # descend : de F(x_j | x_(j-1) … x_0) à F(x_j), en ôtant à chaque fois la ligne la plus lointaine
        steps = [x]
        for k in range(j, 0, -1):
            rho, nu = pairs[k - 1][j - k]
            x = np.clip(h_inverse(x, prev[k - 1], rho, nu), _EPS, 1 - _EPS)
            steps.append(x)
        out[:, order[j]] = x
        back = steps[::-1]                                      # back[k] = F(x_j | x_(j-1) … x_(j-k))
        new = [back[0]]                                         # new[k] = F(x_(j-k) | x_(j-k+1) … x_j), sert à la ligne suivante
        for k in range(1, j + 1):
            rho, nu = pairs[k - 1][j - k]
            new.append(np.clip(h_function(prev[k - 1], back[k - 1], rho, nu), _EPS, 1 - _EPS))
        prev = new
    return out


def scenario_forecasts(returns: np.ndarray, sigma: np.ndarray, weights, level: float = 0.95, window: int = 1000, refit: int = 250, n_draws: int = 10_000,
                       vine: bool = True, seed: int = 0) -> dict[str, np.ndarray]:
    """VaR et ES du portefeuille (longueur n + 1). `sigma` : volatilité prévue de chaque ligne (n + 1 × lignes), connue la veille.

    `vine` vrai : dépendance tirée dans la vigne ajustée tous les `refit` jours. Faux : jours passés pris tels quels (simulation historique
    filtrée ligne par ligne), avec les mêmes fenêtres : la seule différence est la copule."""
    R, S, w = np.asarray(returns, dtype=float), np.asarray(sigma, dtype=float), np.asarray(weights, dtype=float)
    n, p = len(R), 1.0 - level
    Z = R / S[:n]
    var, es = np.full(n + 1, np.nan), np.full(n + 1, np.nan)
    ready = int(np.flatnonzero(np.isfinite(Z).all(axis=1))[0]) if np.isfinite(Z).all(axis=1).any() else n
    for t0 in range(ready + window, n + 1, refit):
        past = Z[t0 - window:t0]
        if vine:
            u = simulate_vine(fit_vine(past), n_draws, seed)
            scen = np.column_stack([np.quantile(past[:, j], u[:, j], method="weibull") for j in range(R.shape[1])])
        else:
            scen = past
        t = np.arange(t0, min(t0 + refit, n + 1))
        port = np.sort((S[t] * w) @ scen.T, axis=1)
        k = max(1, int((len(scen) + 1) * p))
        var[t], es[t] = np.maximum(0.0, -port[:, k - 1]), np.maximum(0.0, -port[:, :k].mean(axis=1))
    return {"var": var, "es": es}
