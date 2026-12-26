"""Queue de pertes minimale (AL4 ; Rockafellar et Uryasev, 2000) et sa version robuste en distribution (AL5 ; Esfahani et Kuhn, 2018).

La CVaR à `tail` est la perte moyenne des `tail` pires mois. Sa minimisation est un programme linéaire : solution exacte, sans départ multiple.

Version robuste : on minimise la pire CVaR parmi toutes les lois à distance de Wasserstein au plus `radius` de l'historique. Avec la norme L1
sur les rendements et sans borne sur leur domaine, ce pire cas vaut la CVaR observée plus `radius / tail` fois le plus gros poids. Rayon nul :
AL4 ; rayon infini : équipondération. Le rayon est choisi sur la fin de l'apprentissage, jamais sur les mois jugés.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.core.lazy import lazy_module

_scipy_optimize = lazy_module("scipy.optimize")

TAIL = 0.10                                                   # 12 mois sur 120 : 5 % n'en laisserait que 6
RADII = (0.0, 0.001, 0.003, 0.01, 0.03)                       # en rendement mensuel
HELD_OUT = 36                                                 # derniers mois de l'apprentissage, réservés au choix du rayon


def cvar(p: np.ndarray, tail: float = TAIL) -> float:
    """Perte moyenne des `tail` pires observations (positive = perte), part fractionnaire comprise."""
    loss = np.sort(-np.asarray(p, dtype=float))[::-1]
    count = tail * len(loss)
    whole = int(count + 1e-12)
    extra = (count - whole) * loss[whole] if whole < len(loss) else 0.0
    return float((loss[:whole].sum() + extra) / count)


def min_cvar_weights(X: np.ndarray, tail: float = TAIL, radius: float = 0.0, cap: float = 1.0) -> np.ndarray:
    X = np.asarray(X, dtype=float)
    T, n = X.shape
    # variables : poids (n), dépassements (T), seuil, plus gros poids
    cost = np.concatenate([np.zeros(n), np.full(T, 1 / (tail * T)), [1.0, radius / tail]])
    A = np.block([[-X, -np.eye(T), -np.ones((T, 1)), np.zeros((T, 1))],
                  [np.eye(n), np.zeros((n, T + 1)), -np.ones((n, 1))]])
    res = _scipy_optimize.linprog(cost, A_ub=A, b_ub=np.zeros(T + n), A_eq=np.concatenate([np.ones(n), np.zeros(T + 2)])[None, :], b_eq=[1.0],
                                  bounds=[(0, cap)] * n + [(0, None)] * T + [(None, None), (0, None)], method="highs")
    if not res.success:
        raise ValueError("La CVaR minimale n'a pas de solution sous ces contraintes.")
    w = np.clip(res.x[:n], 0, None)
    return w / w.sum()


def choose_radius(X: np.ndarray, tail: float = TAIL, radii: tuple[float, ...] = RADII, held_out: int = HELD_OUT) -> float:
    """Rayon dont la CVaR est la plus faible sur les `held_out` derniers mois, poids calculés sur les mois d'avant."""
    past, check = X[:-held_out], X[-held_out:]
    return min(radii, key=lambda r: cvar(check @ min_cvar_weights(past, tail, r), tail))


def min_cvar(train: pd.DataFrame, cash: str, held: pd.Series | None = None) -> pd.Series:
    risky = train.drop(columns=cash)
    return pd.Series(min_cvar_weights(risky.to_numpy()), index=risky.columns)


def robust_cvar(train: pd.DataFrame, cash: str, held: pd.Series | None = None) -> pd.Series:
    risky = train.drop(columns=cash)
    X = risky.to_numpy()
    return pd.Series(min_cvar_weights(X, radius=choose_radius(X)), index=risky.columns)
