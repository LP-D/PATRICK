"""Découpages du risque d'un portefeuille (lot 6 des 200 idées quant, docs/research/quant-6-risque-2026-12-26.md).

* `currency_risk`   : part du risque due aux devises, effet d'une couverture (RM23) ;
* `exposure_groups` : lignes qui ne font qu'un seul pari (RM24).

Ils décrivent la période fournie ; ce ne sont pas des prévisions.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from patrick.core.lazy import lazy_module

hierarchy = lazy_module("scipy.cluster.hierarchy")


def _corr(cov: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    sd = np.sqrt(np.diag(cov))
    if (sd <= 0).any():
        raise ValueError("Une ligne a une variance nulle.")
    return cov / np.outer(sd, sd), sd


# -------------------------------------------------------------------------------------------------- risque de change (RM23)
def currency_risk(local: pd.DataFrame, fx: pd.DataFrame, currency: dict[str, str], weights: dict[str, float], hedge: float = 1.0) -> dict:
    """Part du risque due aux devises pour un investisseur dont la monnaie de référence n'est pas celle de toutes les lignes.

    `local` : rendements en monnaie locale ; `fx` : rendement de chaque devise contre la monnaie de référence (une colonne par devise ; une
    devise absente est la monnaie de référence). `share` : part de la variance portée par les devises (covariances partagées à égalité) ; négative, le
    change amortit. `vol_hedged` : volatilité si la part `hedge` du change était couverte, coût de la couverture non compté."""
    both = local.join(fx, how="inner").dropna()
    if len(both) < 60:
        return {"available": False, "reason": "too_few_days", "n": len(both), "needed": 60}
    L = pd.DataFrame(both[list(local.columns)])
    w = np.array([weights[c] for c in L.columns])
    exposure = {k: sum(weights[c] for c in L.columns if currency[c] == k) for k in fx.columns}
    asset = np.asarray(L, dtype=float) @ w
    by = {k: both[k].to_numpy() * v for k, v in exposure.items()}
    cross = sum((L[c].to_numpy() * both[currency[c]].to_numpy() * weights[c] for c in L.columns if currency[c] in exposure), np.zeros(len(both)))
    change = sum(by.values(), np.zeros(len(both)))
    total = asset + change + cross
    var = float(np.var(total))
    if var <= 0:
        return {"available": False, "reason": "no_risk", "n": len(both), "needed": 60}

    def share(part) -> float:
        return float(np.cov(part, total, bias=True)[0, 1] / var)
    hedged = asset + (1.0 - hedge) * (change + cross)
    return {"available": True, "n": len(both), "vol": float(math.sqrt(var * 252)), "vol_local": float(np.std(asset) * math.sqrt(252)), "share": share(change + cross),
            "vol_hedged": float(np.std(hedged) * math.sqrt(252)), "hedge": hedge,
            "rows": [{"currency": k, "exposure": float(exposure[k]), "share": share(v)} for k, v in by.items()]}


# --------------------------------------------------------------------------------------------- concentration cachée (RM24)
def exposure_groups(cov: pd.DataFrame, weights: dict[str, float], threshold: float = 0.6) -> dict:
    """Regroupe les lignes dont la corrélation moyenne dépasse `threshold` et donne la part de risque de chaque groupe.

    Regroupement hiérarchique à lien moyen. `effective` : nombre effectif de groupes (inverse de la somme des parts de risque au carré)."""
    names = list(cov.columns)
    S, w = cov.to_numpy(dtype=float), np.array([weights[c] for c in names])
    var = float(w @ S @ w)
    if len(names) < 2 or var <= 0:
        raise ValueError("Il faut au moins deux lignes et un risque positif.")
    corr = np.clip(_corr(S)[0], -1, 1)
    dist = 1.0 - (corr + corr.T) / 2
    tree = hierarchy.linkage(dist[np.triu_indices(len(names), 1)], method="average")
    label = hierarchy.fcluster(tree, 1.0 - threshold, criterion="distance")
    risk = w * (S @ w) / var
    groups = []
    for g in np.unique(label):
        at = np.flatnonzero(label == g)
        groups.append({"symbols": [names[j] for j in at], "weight": float(w[at].sum()), "risk_share": float(risk[at].sum())})
    groups.sort(key=lambda g: -g["risk_share"])
    parts = np.array([g["risk_share"] for g in groups])
    return {"groups": groups, "n_lines": len(names), "n_groups": len(groups), "effective": float(parts.sum() ** 2 / (parts ** 2).sum()), "threshold": threshold,
            "labels": {s: int(k) for s, k in zip(names, label, strict=True)}}
