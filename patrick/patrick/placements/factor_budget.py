"""Budget de risque par facteur plutôt que par titre (AL3).

Les facteurs sont les composantes principales de la covariance. Elles ne sont pas corrélées, donc la variance du portefeuille se décompose
sans reste : `(v_j'w)² λ_j / w'Cw` est la part du facteur j. On cherche des poids positifs dont les parts sur les facteurs retenus sont les plus
proches du budget. Sans vente à découvert le budget n'est pas toujours atteignable : quand tous les supports montent et baissent ensemble, le
premier facteur garde l'essentiel du risque. `reached` le dit.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.core.lazy import lazy_module
from patrick.placements.convex import equal_risk
from patrick.placements.optimize import shrunk_cov

_scipy_optimize = lazy_module("scipy.optimize")


def factor_shares(w: np.ndarray, C: np.ndarray) -> np.ndarray:
    """Part de la variance portée par chaque composante principale, de la plus grande à la plus petite."""
    lam, V = np.linalg.eigh(C)
    parts = (V.T @ np.asarray(w, dtype=float)) ** 2 * np.clip(lam, 0, None)
    return (parts / parts.sum())[::-1]


def count_factors(C: np.ndarray, months: int) -> int:
    """Composantes de la corrélation au-dessus de la borne de Marchenko-Pastur (ce que du bruit pur ne dépasserait pas), au moins 2."""
    sd = np.sqrt(np.diag(C))
    lam = np.linalg.eigvalsh(C / np.outer(sd, sd))
    return int(np.clip((lam > (1 + np.sqrt(len(C) / months)) ** 2).sum(), min(2, len(C)), len(C)))


def factor_budget_weights(C: np.ndarray, budget: np.ndarray, starts: int = 6, seed: int = 0) -> tuple[np.ndarray, np.ndarray]:
    """`(poids, parts atteintes)` : poids positifs dont les parts sur les `len(budget)` premiers facteurs approchent `budget` (somme <= 1)."""
    C, budget = np.asarray(C, dtype=float), np.asarray(budget, dtype=float)
    n, k = len(C), len(budget)
    lam, V = np.linalg.eigh(C)
    lam, V = np.clip(lam[::-1], 0, None), V[:, ::-1]

    def loss(w):
        e = V.T @ w
        parts = e * e * lam
        total = parts.sum()
        d = parts[:k] / total - budget
        # gradient analytique : parts_j / total
        g = 4 * (V[:, :k] * (d * lam[:k] * e[:k])).sum(axis=1) / total - 4 * (d @ parts[:k]) / total ** 2 * (V @ (lam * e))
        return float(d @ d), g

    rng = np.random.default_rng(seed)
    best = None
    for x0 in [np.full(n, 1 / n), equal_risk(C), *rng.dirichlet(np.ones(n), starts)]:
        res = _scipy_optimize.minimize(loss, x0, jac=True, bounds=[(0, 1)] * n, method="SLSQP", options={"maxiter": 300, "ftol": 1e-12},
                                       constraints=[{"type": "eq", "fun": lambda w: w.sum() - 1, "jac": lambda w: np.ones_like(w)}])
        if np.isfinite(res.fun) and abs(res.x.sum() - 1) < 1e-6 and (best is None or res.fun < best.fun):
            best = res
    if best is None:
        raise ValueError("Aucune allocation trouvée pour ce budget de facteurs.")
    w = np.clip(best.x, 0, None)
    w /= w.sum()
    return w, factor_shares(w, C)[:k]


def factor_budget(train: pd.DataFrame, cash: str, held: pd.Series | None = None) -> pd.Series:
    """Parts égales sur les facteurs qui dépassent le bruit."""
    risky = train.drop(columns=cash)
    C = shrunk_cov(risky)
    k = count_factors(C, len(train))
    return pd.Series(factor_budget_weights(C, np.full(k, 1 / k))[0], index=risky.columns)
