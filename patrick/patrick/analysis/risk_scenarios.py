"""Test de résistance inverse (RM14 du lot 6 des 200 idées quant, docs/research/quant-6-risque-2026-12-26.md) : partir de la perte, trouver le choc.

Les scénarios de `portfolio_risk` partent d'un choc et donnent la perte. Ici on fixe la perte ; le calcul dit quel mouvement la produirait le
plus vraisemblablement. Il ne dit pas si ce mouvement aura lieu. Rendements décimaux, poids en part du total.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from patrick.core.lazy import lazy_module

stats = lazy_module("scipy.stats")


def reverse_stress(cov: pd.DataFrame, weights: dict[str, float], loss: float = 0.20, dof: float | None = None) -> dict:
    """Le mouvement le plus vraisemblable parmi tous ceux qui font perdre `loss` (positif) au portefeuille : -loss·Σw / w'Σw.

    C'est le point de plus petite distance de Mahalanobis, donc le plus dense pour une loi normale ou de Student. `distance` : perte divisée par
    la volatilité du portefeuille. `probability` : chance de perdre au moins autant sur la période de `cov`, loi normale, ou de Student à
    `dof` degrés de liberté de même variance ; sans `dof`, elle est bien trop faible pour des marchés réels."""
    if not loss > 0:
        raise ValueError("La perte visée doit être positive.")
    if dof is not None and dof <= 2:
        raise ValueError("Il faut plus de deux degrés de liberté pour une variance finie.")
    names = list(cov.columns)
    S, w = cov.to_numpy(dtype=float), np.array([weights.get(s, 0.0) for s in names])
    var = float(w @ S @ w)
    if var <= 0:
        raise ValueError("Portefeuille sans risque : aucun choc ne produit cette perte.")
    move = -loss * (S @ w) / var
    d = loss / math.sqrt(var)
    prob = stats.norm.sf(d) if dof is None else stats.t.sf(d * math.sqrt(dof / (dof - 2.0)), dof)
    sd = np.sqrt(np.diag(S))
    rows = [{"symbol": s, "move": float(move[j]), "in_sd": float(move[j] / sd[j]) if sd[j] > 0 else 0.0, "contribution": float(w[j] * move[j])}
            for j, s in enumerate(names)]
    return {"loss": loss, "distance": d, "probability": float(prob), "impossible": bool((move < -1.0).any()), "rows": sorted(rows, key=lambda r: r["contribution"])}
