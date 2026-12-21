"""Score d'extrapolation d'un signal (I24 des 200 idées, 2026-12-08) : le modèle sort-il de son domaine ?

Distance de Mahalanobis des variables du jour (mises à l'échelle comme à l'entrée du modèle) au nuage des lignes d'ENTRAÎNEMENT (celles
d'avant la date du modèle), covariance de Ledoit-Wolf (stable avec beaucoup de variables). Le score est la part des lignes d'entraînement
plus proches du centre que le jour : 0,5 = un jour ordinaire, 1,0 = plus loin que toutes. Au-delà de `ALERT` (99 %), le jour est hors du
domaine où le modèle a appris : sa prédiction est une extrapolation (`/predictions` l'indique, D12). Descriptif : rien ne change dans la
décision ni dans les fonds.

Reproductible au bit près à entrée identique, quels que soient le processus, les fils BLAS et la disposition mémoire
(`tests/live/test_extrapolation_reproducible.py`). Un rang parmi des milliers de lignes reste sensible à des révisions infimes des
variables : l'OHLC ajusté de Yahoo varie d'environ 1e-6 relatif d'un téléchargement à l'autre, et le score du jour peut bouger d'un ou
deux rangs (RI.PA, 20/12/2026 : 0,5561 / 0,5563 sur 6 968 lignes). Comparer deux passes au bit près suppose donc l'OHLC figé aussi.
"""
from __future__ import annotations

from collections.abc import Callable

import numpy as np

ALERT = 0.99
MIN_TRAIN_ROWS = 60


def domain_score_fn(X_train: np.ndarray) -> Callable[[np.ndarray], float] | None:
    """Fonction `x -> score` ajustée sur `X_train` (lignes x variables) ; None quand il y a trop peu de lignes complètes (moins de
    `MIN_TRAIN_ROWS` ou de deux par variable)."""
    from sklearn.covariance import LedoitWolf

    X = np.asarray(X_train, dtype=float)
    if X.ndim != 2 or not X.shape[1]:
        return None
    X = X[np.isfinite(X).all(axis=1)]
    if len(X) < max(MIN_TRAIN_ROWS, 2 * X.shape[1]):
        return None
    fit = LedoitWolf().fit(X)
    mu = np.asarray(fit.location_, dtype=float)
    precision = np.asarray(fit.precision_, dtype=float)
    centered = X - mu
    train = np.sort(np.einsum("ij,jk,ik->i", centered, precision, centered))

    def score(x: np.ndarray) -> float:
        v = np.asarray(x, dtype=float).ravel() - mu
        if not np.isfinite(v).all():
            return float("nan")
        d = float(v @ precision @ v)
        return round(float(np.searchsorted(train, d, side="right") / len(train)), 4)

    return score


def is_extrapolation(score: float | None) -> bool:
    return score is not None and np.isfinite(score) and score > ALERT
