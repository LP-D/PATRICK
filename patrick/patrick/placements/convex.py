"""Portefeuilles convexes sans vente à découvert, résolus exactement par moindres carrés à coefficients positifs.

`min ½ w'Cw - m'w, w >= 0` a la même direction que le portefeuille de Sharpe maximal (m = excédents moyens) ou de variance minimale
(m = 1) : il suffit de normer la solution. Aucun départ multiple, contrairement à `optimize._multistart`.
"""
from __future__ import annotations

import numpy as np

from patrick.core.lazy import lazy_module

_scipy_optimize = lazy_module("scipy.optimize")


def tangent(C: np.ndarray, m: np.ndarray) -> np.ndarray:
    """Poids positifs de somme 1 qui maximisent `w'm / sqrt(w'Cw)` ; variance minimale si aucun `m` n'est positif (le ratio n'a plus de sens)."""
    C, m = np.atleast_2d(np.asarray(C, dtype=float)), np.asarray(m, dtype=float)
    if not (m > 0).any():
        m = np.ones(len(C))
    C = C + np.eye(len(C)) * 1e-10 * np.trace(C) / len(C)
    L = np.linalg.cholesky(C)
    m = m / np.abs(m).max()
    w, _ = _scipy_optimize.nnls(L.T, np.linalg.solve(L, m), maxiter=50 * len(C))
    return w / w.sum()


def min_variance(C: np.ndarray) -> np.ndarray:
    return tangent(C, np.ones(len(np.atleast_2d(C))))


def equal_risk(C: np.ndarray, budget: np.ndarray | None = None, tol: float = 1e-12) -> np.ndarray:
    """Contributions au risque proportionnelles à `budget` (égales par défaut) : descente par coordonnées (Griveau-Billion et al., 2013)."""
    C = np.atleast_2d(np.asarray(C, dtype=float))
    b = np.full(len(C), 1 / len(C)) if budget is None else np.asarray(budget, dtype=float) / np.sum(budget)
    x = 1 / np.sqrt(np.diag(C))
    for _ in range(2000):
        old = x.copy()
        for i in range(len(x)):
            c = C[i] @ x - C[i, i] * x[i]
            x[i] = (-c + np.sqrt(c * c + 4 * C[i, i] * b[i])) / (2 * C[i, i])
        if np.abs(x - old).max() <= tol * np.abs(x).max():
            break
    return x / x.sum()
