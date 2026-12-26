"""Combinaison à trois fonds de Kan et Zhou (2007) (AL7) : portefeuille tangent, variance minimale et sans risque.

Les moyennes et la covariance estimées trompent l'optimiseur. Kan et Zhou calculent la part de chaque fonds qui maximise l'utilité espérée COMPTE
TENU de cette erreur : plus l'historique est court face au nombre de supports, plus on quitte le tangent pour la variance minimale, et les deux
pour le monétaire. La formule suppose des rendements normaux indépendants et autorise la vente à découvert ; `three_fund` la ramène à des poids
positifs, 100 % au plus en supports risqués.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.core.lazy import lazy_module

_special = lazy_module("scipy.special")

RISK_AVERSION = 3.0


def adjusted_slope(psi2: float, n: int, T: int) -> float:
    """Estimation sans biais majeur de ψ², l'écart de Sharpe² entre le tangent et la variance minimale (équation 63 de l'article)."""
    x = psi2 / (1 + psi2)
    if x <= 0:
        return 0.0
    a, b = (n - 1) / 2, (T - n + 1) / 2
    incomplete = _special.betainc(a, b, x) * np.exp(_special.betaln(a, b))
    return float(((T - n - 1) * psi2 - (n - 1)) / T + 2 * psi2 ** a * (1 + psi2) ** (-(T - 2) / 2) / (T * incomplete))


def kan_zhou_weights(excess: np.ndarray, gamma: float = RISK_AVERSION) -> tuple[np.ndarray, float]:
    """`(poids des supports risqués, part η du tangent)` ; le reste, `1 - somme`, est au monétaire. Vente à découvert permise."""
    T, n = excess.shape
    if T <= n + 4:
        raise ValueError(f"Il faut plus de {n + 4} mois pour {n} supports.")
    mu, C = excess.mean(axis=0), np.cov(excess, rowvar=False, bias=True)
    one = np.ones(n)
    inv_mu, inv_one = np.linalg.solve(C, mu), np.linalg.solve(C, one)
    mu_g = float(one @ inv_mu / (one @ inv_one))
    psi2 = float((mu - mu_g) @ np.linalg.solve(C, mu - mu_g))
    adj = adjusted_slope(psi2, n, T)
    eta = adj / (adj + n / T)
    c3 = (T - n - 1) * (T - n - 4) / (T * (T - 2))
    return c3 / gamma * (eta * inv_mu + (1 - eta) * mu_g * inv_one), eta


def three_fund(train: pd.DataFrame, cash: str, held: pd.Series | None = None) -> pd.Series:
    risky = train.drop(columns=cash)
    w = np.clip(kan_zhou_weights(risky.sub(train[cash], axis=0).to_numpy())[0], 0, None)
    w = w / max(w.sum(), 1.0)
    return pd.concat([pd.Series(w, index=risky.columns), pd.Series({cash: 1 - w.sum()})])
