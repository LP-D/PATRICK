"""Régression quantile conforme (PC20 ; Romano, Patterson et Candès 2019) pour l'objectif « valeur exacte ».

`models.value.ValueModel.interval` donne soit une bande de largeur constante (quantiles des erreurs), soit des quantiles conditionnels, sans
correction de couverture. Ici la bande [lo, hi] d'un modèle quantile est élargie (ou resserrée) d'un même décalage, lu sur des lignes passées
et dénouées : la largeur suit la volatilité, la couverture est corrigée."""
from __future__ import annotations

import numpy as np

from patrick.validation.conformal_online import adaptive_thresholds, split_thresholds


def cqr_scores(y, lo, hi) -> np.ndarray:
    """Distance de y à la bande : positive dehors, négative dedans."""
    y, lo, hi = (np.asarray(a, dtype=float) for a in (y, lo, hi))
    return np.maximum(lo - y, y - hi)


def cqr_intervals(y, lo, hi, alpha: float = 0.2, *, horizon: int = 1, window: int = 500, gamma: float = 0.0,
                  min_calibration: int = 30, scale=None) -> tuple[np.ndarray, np.ndarray]:
    """Bandes corrigées ligne à ligne ; `gamma` > 0 ajoute le conforme adaptatif. Infinies tant que le passé est trop court.

    `scale` (volatilité connue au signal) rend le décalage proportionnel à elle au lieu d'être le même en marché calme et agité."""
    lo, hi = np.asarray(lo, dtype=float), np.asarray(hi, dtype=float)
    unit = np.ones(len(lo)) if scale is None else np.asarray(scale, dtype=float)
    s = cqr_scores(y, lo, hi) / unit
    q = (adaptive_thresholds(s, alpha, gamma=gamma, horizon=horizon, window=window, min_calibration=min_calibration) if gamma > 0
         else split_thresholds(s, alpha, horizon=horizon, window=window, min_calibration=min_calibration)) * unit
    return lo - q, hi + q


def interval_score(y, lo, hi, alpha: float = 0.2) -> np.ndarray:
    """Score de Winkler : largeur + 2 / alpha × dépassement. Propre pour l'intervalle central ; plus bas = mieux."""
    y, lo, hi = (np.asarray(a, dtype=float) for a in (y, lo, hi))
    return (hi - lo) + 2 / alpha * (np.maximum(lo - y, 0) + np.maximum(y - hi, 0))
