"""Réconciliation de prévisions liées par une somme (PC18 ; MinT, Wickramasinghe et al. 2019).

Entre un indice et ses composants, r_indice = Σ w_i r_i : prévoir chacun à part donne des prévisions incohérentes, MinT les ramène sur la
contrainte avec le moins de correction possible au sens de la covariance des erreurs passées.

Entre horizons d'un même actif, à une même date, il n'y a RIEN à réconcilier : les rendements à 1, 5 et 20 jours sont trois sommes de trois
morceaux inconnus (jour 1, jours 2 à 5, jours 6 à 20). Trois prévisions pour trois inconnues sont toujours cohérentes ; faire servir l'une à
l'autre est une combinaison (`combine_static.HorizonCombiner`), pas une réconciliation."""
from __future__ import annotations

import numpy as np


def mint(base, S, W) -> np.ndarray:
    """Prévisions réconciliées S (S' W⁻¹ S)⁻¹ S' W⁻¹ ŷ. `base` : (n, m) ; `S` : (m, b) ; `W` : (m, m) covariance des erreurs."""
    base, S = np.atleast_2d(np.asarray(base, dtype=float)), np.asarray(S, dtype=float)
    Wi_S = np.linalg.solve(np.asarray(W, dtype=float), S)
    G = np.linalg.solve(S.T @ Wi_S, Wi_S.T)
    return base @ (S @ G).T


def drift_from_probability(p, sigma) -> np.ndarray:
    """Rendement moyen impliqué par P(hausse) sous une loi normale d'écart-type `sigma` : μ = σ Φ⁻¹(p)."""
    from scipy.special import ndtri

    return np.asarray(sigma, dtype=float) * ndtri(np.clip(np.asarray(p, dtype=float), 1e-6, 1 - 1e-6))


def probability_from_drift(mu, sigma) -> np.ndarray:
    from scipy.special import ndtr

    return np.asarray(ndtr(np.asarray(mu, dtype=float) / np.asarray(sigma, dtype=float)))
