"""Parité de risque (A30) : poids à contributions au risque égales (ERC, Maillard, Roncalli et Teïletche 2010).

La pondération par défaut du pilote est la volatilité inverse : elle ignore les corrélations, donc trois indices américains très corrélés pèsent
trois fois le risque d'un seul. L'ERC égalise la contribution de chaque cible au risque du portefeuille (w_i (Σw)_i), corrélations comprises.
Covariance réduite de Ledoit-Wolf (estimée sur les rendements quotidiens communs, jamais le futur).

`erc_weights` traite les positions comme toutes acheteuses. Option (QT9, ADR 0054, `weighting="risk_parity_signed"`) : `signed_erc_weights` prend
le sens du dernier signal de chaque cible ; un achat et une vente de deux actifs très corrélés se couvrent au lieu de s'additionner.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

MIN_COMMON_DAYS = 120


def erc_weights(cov: np.ndarray, tol: float = 1e-10, max_iter: int = 500) -> np.ndarray:
    """Poids positifs de somme 1 dont les contributions au risque w_i (Σw)_i sont égales, pour une matrice définie positive.

    Minimum de `½ y'Cy - somme(ln y)` (Spinu 2013) par Newton amorti : la fonction est strictement convexe et auto-concordante, le pas
    `1 / (1 + décrément)` converge toujours. Les itérations multiplicatives d'avant (A30) ne convergeaient pas avec des actifs corrélés
    négativement : sur les indices, 100 % du poids allait à `^VIX` (26/12/2026, ADR 0054)."""
    cov = np.asarray(cov, dtype=float)
    scale = np.sqrt(np.clip(np.diag(cov), 1e-18, None))
    corr = cov / np.outer(scale, scale)                          # en corrélations : même solution, mieux conditionnée
    y = np.ones(cov.shape[0])
    for _ in range(max_iter):
        gradient = corr @ y - 1.0 / y
        step = np.linalg.solve(corr + np.diag(1.0 / y ** 2), gradient)
        decrement = float(np.sqrt(max(gradient @ step, 0.0)))
        y = y - step / (1.0 + decrement) if decrement > 0.25 else y - step
        if decrement < tol:
            break
    w = y / scale
    return w / w.sum()


def signed_erc_weights(cov: np.ndarray, signs: np.ndarray) -> np.ndarray:
    """`erc_weights` pour des positions de sens `signs` (+1 achat, -1 vente) : l'ERC de `D Σ D`, `D` la diagonale des sens. Poids positifs."""
    signs = np.where(np.asarray(signs, dtype=float) < 0, -1.0, 1.0)
    return erc_weights(np.asarray(cov, dtype=float) * np.outer(signs, signs))


def risk_contributions(w: np.ndarray, cov: np.ndarray) -> np.ndarray:
    """Part de chaque position dans le risque (variance) du portefeuille, somme 1."""
    rc = w * (np.asarray(cov) @ w)
    return rc / rc.sum()


def shrunk_cov(returns: pd.DataFrame) -> np.ndarray | None:
    """Covariance de Ledoit-Wolf des rendements communs (colonnes = cibles) ; None sous `MIN_COMMON_DAYS` jours communs."""
    from sklearn.covariance import LedoitWolf

    common = returns.dropna()
    if len(common) < MIN_COMMON_DAYS or common.shape[1] < 1:
        return None
    return LedoitWolf().fit(common.to_numpy()).covariance_
