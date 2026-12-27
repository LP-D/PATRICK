"""Durée sous l'eau (RM19 du lot 6 des 200 idées quant, docs/research/quant-6-risque-2026-12-26.md) :
probabilité de n'avoir pas retrouvé le plus haut après N séances.

Repli : baisse depuis le plus haut atteint, en part positive (0,20 pour -20 %).
"""
from __future__ import annotations

import math

import numpy as np

from patrick.core.lazy import lazy_module

special = lazy_module("scipy.special")

DISCRETE = 0.5826               # -ζ(1/2)/√(2π) : à la clôture, un extrême paraît plus petit de 0,5826·σ√jour (Broadie, Glasserman, Kou 1997)


def not_recovered(depth: float, days, mu: float, sigma: float, n_obs: int | None = None) -> np.ndarray:
    """Probabilité de n'avoir pas retrouvé le plus haut après chacun des `days` séances, depuis un repli `depth` (part positive).

    Premier passage d'un mouvement brownien, `mu` et `sigma` par séance en logarithme. `n_obs` : nombre de séances ayant servi à estimer
    `mu` ; l'incertitude de la dérive (σ²/n_obs) est alors intégrée, sans quoi la formule est trop sûre d'elle aux longues durées."""
    if not 0.0 <= depth < 1.0:
        raise ValueError("La profondeur doit être entre 0 et 1.")
    if sigma <= 0:
        raise ValueError("La volatilité doit être positive.")
    t = np.atleast_1d(np.asarray(days, dtype=float))
    d = -math.log1p(-depth)
    if d == 0:
        return np.zeros(len(t))
    d += DISCRETE * sigma
    if n_obs:
        nodes, w = np.polynomial.hermite_e.hermegauss(41)
        m, w = mu + nodes * sigma / math.sqrt(n_obs), w / w.sum()
    else:
        m, w = np.array([mu]), np.ones(1)
    root = sigma * np.sqrt(np.maximum(t, 1e-9))[:, None]
    up = special.ndtr((d - m * t[:, None]) / root)
    down = np.exp(2.0 * m * d / sigma ** 2 + special.log_ndtr((-d - m * t[:, None]) / root))
    return np.clip((up - down) @ w, 0.0, 1.0)
