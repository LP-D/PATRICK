"""Scores qui regardent où l'erreur coûte (lot quant 2) : CRPS pondéré sur les queues (PC23), Brier pondéré par l'ampleur (PC24), courbe
risque-couverture de l'abstention (PC25).

Pondérer un score propre par ce qui s'est RÉALISÉ le rend impropre : un modèle gagnerait à mentir. Les queues sont donc pondérées à
l'intérieur du CRPS (Gneiting et Ranjan 2011), et l'ampleur par une volatilité connue AVANT le mouvement."""
from __future__ import annotations

import numpy as np

from patrick.validation.metrics import crps_sample


def tail_crps(y, point, residuals, low: float | None = None, high: float | None = None) -> np.ndarray:
    """PC23 : CRPS de la loi `point + résidus` limité aux seuils sous `low` et au-dessus de `high` (l'un des deux peut manquer).

    ∫ w(z) (F(z) - 1{y ≤ z})² dz, avec w = 1 dans les queues, 0 au milieu. Calcul exact : écrêter y et l'échantillon à un seuil donne le CRPS
    au-delà de ce seuil. Reste propre ; tout l'axe pondéré redonne `metrics.crps_sample`."""
    y, point = np.asarray(y, dtype=float).ravel(), np.asarray(point, dtype=float).ravel()
    r = np.asarray(residuals, dtype=float).ravel()
    if low is None and high is None:
        return crps_sample(y, point, r)
    out = np.zeros(len(y))
    for i in range(len(y)):
        sample = point[i] + r
        if low is not None:
            out[i] += crps_sample([min(y[i], low)], [0.0], np.minimum(sample, low))[0]
        if high is not None:
            out[i] += crps_sample([max(y[i], high)], [0.0], np.maximum(sample, high))[0]
    return out


def magnitude_brier(p, y, scale) -> float:
    """PC24 : Brier pondéré par `scale`, une ampleur ATTENDUE (volatilité connue au moment du signal), poids ramenés à une moyenne de 1.

    Donner ici |rendement réalisé| rend le score impropre : son optimum n'est plus P(hausse) mais E[|r| · hausse] / E[|r|]."""
    p, y, w = (np.asarray(a, dtype=float).ravel() for a in (p, y, scale))
    ok = np.isfinite(p) & np.isfinite(y) & np.isfinite(w) & (w >= 0)
    if not ok.any() or w[ok].sum() <= 0:
        return float("nan")
    return float(np.average((p[ok] - y[ok]) ** 2, weights=w[ok]))


def risk_coverage(p, y, *, confidence=None, coverages=(0.1, 0.2, 0.3, 0.5, 0.75, 1.0)) -> dict:
    """PC25 : justesse de la direction quand on ne garde que la part `c` des signaux les plus sûrs.

    `confidence` : |P - 0,5| par défaut. `accuracy` : justesse gardée ; `always_up` : part de hausses sur les MÊMES signaux gardés, la
    référence à battre (un modèle qui ne garde que des hausses en marché haussier n'a pas de talent) ; `aurc` : aire sous la courbe d'erreur
    (plus bas = mieux) et `aurc_random`, celle d'une abstention au hasard, égale au taux d'erreur global."""
    p, y = np.asarray(p, dtype=float).ravel(), np.asarray(y, dtype=float).ravel()
    conf = np.abs(p - 0.5) if confidence is None else np.asarray(confidence, dtype=float).ravel()
    ok = np.isfinite(p) & np.isfinite(y) & np.isfinite(conf)
    p, y, conf = p[ok], y[ok], conf[ok]
    n = len(p)
    if n == 0:
        return {"coverage": [], "accuracy": [], "always_up": [], "aurc": np.nan, "aurc_random": np.nan, "n": 0}
    right = ((p >= 0.5) == (y >= 0.5)).astype(float)
    _, group = np.unique(-conf, return_inverse=True)                  # confiances égales : justesse moyenne du groupe, pas l'ordre des lignes
    size = np.bincount(group)
    smooth, smooth_up = (np.bincount(group, weights=a) / size for a in (right, y))
    order = np.argsort(-conf, kind="mergesort")
    rank = np.arange(1, n + 1)
    acc, up = np.cumsum(smooth[group][order]) / rank, np.cumsum(smooth_up[group][order]) / rank
    at = [max(int(np.ceil(c * n)), 1) - 1 for c in coverages]
    return {"coverage": list(coverages), "accuracy": acc[at].tolist(), "always_up": up[at].tolist(), "aurc": float(np.mean(1 - acc)),
            "aurc_random": float(1 - right.mean()), "n": n}
