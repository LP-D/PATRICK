"""Mesures de discrimination à côté de l'AUC (lot 1 des idées quant du 26/12/2026 : VS13, VS14, VS15 ; ADR 0061).

- `strong_signal_auc` (VS13) : AUC sur les seuls signaux forts, ceux dont se servent les fonds.
- `h_measure` (VS14, Hand 2009, 2014) : l'AUC compare deux modèles avec des coûts d'erreur implicites différents ; H fixe les mêmes pour tous.
- `ordinal_kappa` (VS15) : accord entre classe prédite et réelle, une erreur de trois classes coûtant neuf fois une erreur d'une classe.
"""
from __future__ import annotations

from collections.abc import Callable

import numpy as np

_NAN = float("nan")


def _auc(y: np.ndarray, p: np.ndarray) -> float:
    from scipy.stats import rankdata

    n1 = float(y.sum())
    n0 = len(y) - n1
    return float((rankdata(p)[y == 1].sum() - n1 * (n1 + 1) / 2) / (n1 * n0)) if n1 and n0 else _NAN


def block_interval(stat: Callable[..., float], arrays: tuple, h: int = 1, level: float = 0.90, n_boot: int = 500, seed: int = 0) -> dict:
    """`{"value", "low", "high"}` : bootstrap stationnaire par blocs de `max(h, 5)` lignes en moyenne, comme les autres mesures du dépôt."""
    from patrick.strategylab.robustness import stationary_bootstrap

    cols = [np.asarray(a) for a in arrays]
    idx = stationary_bootstrap(cols[0], n_boot, max(int(h), 5), seed)
    draws = np.array([stat(*(c[i] for c in cols)) for i in idx])
    draws = draws[np.isfinite(draws)]
    value = float(stat(*cols))
    if len(draws) < n_boot / 2:
        return {"value": value, "low": _NAN, "high": _NAN}
    low, high = np.quantile(draws, [(1 - level) / 2, (1 + level) / 2])
    return {"value": value, "low": float(low), "high": float(high)}


def strong_signal_auc(y_up, p_up, tail: float = 0.10) -> float:
    """AUC sur les lignes dont P(hausse) est dans les `tail` plus hautes ou plus basses. Vaut plus que l'AUC globale si le modèle sait quand il
    sait ; les seuils sont ceux de l'échantillon jugé (lecture descriptive)."""
    y, p = np.asarray(y_up, dtype=float), np.asarray(p_up, dtype=float)
    low, high = np.quantile(p, [tail, 1 - tail])
    keep = (p <= low) | (p >= high)
    return _auc(y[keep], p[keep])


def h_measure(y_up, p_up) -> float:
    """Mesure H (Hand et Anagnostopoulos 2014) : perte évitée par rapport au hasard, moyennée sur les coûts d'erreur de loi
    Bêta(1 + part des hausses, 1 + part des baisses). 0 = hasard, 1 = parfait. Ne dépend que de l'ordre de P(hausse)."""
    from scipy.stats import beta

    y, p = np.asarray(y_up, dtype=float), np.asarray(p_up, dtype=float)
    pi1 = float(y.mean())
    pi0 = 1 - pi1
    if not 0 < pi1 < 1:
        return _NAN
    order = np.argsort(-p, kind="stable")
    ends = np.flatnonzero(np.append(np.diff(p[order]) != 0, True))
    tpr = np.concatenate([[0.0], np.cumsum(y[order])[ends] / y.sum()])
    fpr = np.concatenate([[0.0], np.cumsum(1 - y[order])[ends] / (1 - y).sum()])
    cost = (np.arange(500) + 0.5) / 500                             # coût d'une fausse hausse ; 1 - coût pour une hausse manquée
    weight = beta.pdf(cost, 1 + pi1, 1 + pi0)
    # perte minimale à chaque coût : le meilleur seuil est un sommet de l'enveloppe convexe, atteint par le minimum
    best = (cost[:, None] * pi0 * fpr + (1 - cost)[:, None] * pi1 * (1 - tpr)).min(axis=1)
    trivial = np.minimum(cost * pi0, (1 - cost) * pi1)
    return float(1 - (weight * best).sum() / (weight * trivial).sum())


def ordinal_kappa(y_true, y_pred, n_classes: int = 4) -> float:
    """Kappa de Cohen à poids quadratiques sur des classes ordonnées 0..n-1. 0 = hasard, 1 = accord parfait."""
    a, b = np.asarray(y_true, dtype=int), np.asarray(y_pred, dtype=int)
    table = np.bincount(a * n_classes + b, minlength=n_classes ** 2).reshape(n_classes, n_classes).astype(float)
    k = np.arange(n_classes)
    w = (k[:, None] - k[None, :]) ** 2
    expected = np.outer(table.sum(axis=1), table.sum(axis=0)) / table.sum()
    denom = float((w * expected).sum())
    return 1 - float((w * table).sum()) / denom if denom > 0 else _NAN
