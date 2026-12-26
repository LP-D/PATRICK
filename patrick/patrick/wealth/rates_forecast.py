"""Prévision de la courbe des taux par Diebold et Li (2006) (AL21), contre « la courbe ne bouge pas ».

Chaque mois la courbe se résume à trois facteurs (niveau, pente, courbure) par moindres carrés, à décroissance fixée. Chaque facteur suit une
autorégression directe à l'horizon voulu, estimée sur le passé seulement. La référence est la marche aléatoire : la courbe d'aujourd'hui.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

DECAY = 0.0609                       # par mois : la courbure culmine à 30 mois (valeur de l'article, non réglée)


def loadings(months: np.ndarray, decay: float = DECAY) -> np.ndarray:
    x = np.asarray(months, dtype=float) * decay
    slope = -np.expm1(-x) / x
    return np.column_stack([np.ones_like(x), slope, slope - np.exp(-x)])


def factors(yields: pd.DataFrame, decay: float = DECAY) -> pd.DataFrame:
    """Niveau, pente et courbure de chaque date ; colonnes de `yields` : maturités en mois."""
    X = loadings(yields.columns.to_numpy(dtype=float), decay)
    beta = np.linalg.lstsq(X, yields.to_numpy(dtype=float).T, rcond=None)[0].T
    return pd.DataFrame(beta, index=yields.index, columns=["level", "slope", "curvature"])


def forecast(yields: pd.DataFrame, horizon: int, decay: float = DECAY) -> pd.Series:
    """Courbe prévue `horizon` mois après la dernière ligne."""
    F = factors(yields, decay).to_numpy()
    past, future = F[:-horizon], F[horizon:]
    out = []
    for j in range(3):
        X = np.column_stack([np.ones(len(past)), past[:, j]])
        a, b = np.linalg.lstsq(X, future[:, j], rcond=None)[0]
        out.append(a + b * F[-1, j])
    return pd.Series(loadings(yields.columns.to_numpy(dtype=float), decay) @ np.array(out), index=yields.columns)


def backtest(yields: pd.DataFrame, horizon: int, start: int = 120, window: int | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Erreurs de prévision `(Diebold-Li, courbe inchangée)`, une ligne par date prévue ; `window` : historique glissant au lieu de croissant."""
    ours, naive, dates = [], [], []
    for t in range(start, len(yields) - horizon):
        past = yields.iloc[max(0, t + 1 - window) if window else 0:t + 1]
        real = yields.iloc[t + horizon]
        ours.append(forecast(past, horizon) - real)
        naive.append(yields.iloc[t] - real)
        dates.append(yields.index[t + horizon])
    return pd.DataFrame(ours, index=dates), pd.DataFrame(naive, index=dates)
