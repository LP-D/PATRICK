"""Combinaisons de probabilités à poids fixes ou ajustés sur le passé (lot quant 2) : linéaire étalée par une loi bêta (PC10),
logarithmique (PC11), rétrécie vers l'équipondération (PC14), extrémisée (PC16), entre horizons (PC17).

Entrée commune : `P` de forme (n dates, k modèles), sans trou. La référence est la moyenne simple, `P.mean(axis=1)`."""
from __future__ import annotations

from typing import Any

import numpy as np

from patrick.models.calib_binary import EPS, TemperatureMap, expit, fit_logistic, logit


def log_pool(P, weights=None) -> np.ndarray:
    """PC11 : mélange logarithmique, moyenne pondérée des logits (somme des poids = 1 : consensus préservé, étalement moyen)."""
    z = logit(P)
    w = np.full(z.shape[1], 1 / z.shape[1]) if weights is None else np.asarray(weights, dtype=float)
    return expit(z @ w)


def brier_weights(P, y) -> np.ndarray:
    """Poids ≥ 0 de somme 1 qui minimisent le Brier sur les lignes données (moindres carrés contraints)."""
    from scipy.optimize import nnls

    P, y = np.asarray(P, dtype=float), np.asarray(y, dtype=float)
    big = 1e3 * np.sqrt(len(y))                                     # la contrainte de somme, comme une ligne de poids énorme
    w, _ = nnls(np.vstack([P, np.full(P.shape[1], big)]), np.r_[y, big])
    return w / w.sum()


def shrunk_weights(P, y, *, shrinks: tuple[float, ...] = (0.0, 0.25, 0.5, 0.75, 1.0), gap: int = 0) -> tuple[np.ndarray, float]:
    """PC14 : (1 - s) · poids optimaux + s · équipondération ; s choisi sur le dernier tiers des lignes reçues (donc dans le passé)."""
    P, y = np.asarray(P, dtype=float), np.asarray(y, dtype=float)
    equal = np.full(P.shape[1], 1 / P.shape[1])
    cut = 2 * len(y) // 3
    head = max(cut - gap, 1)
    w = brier_weights(P[:head], y[:head])
    losses = [float(np.mean((P[cut:] @ ((1 - s) * w + s * equal) - y[cut:]) ** 2)) for s in shrinks]
    s = shrinks[len(shrinks) - 1 - int(np.argmin(losses[::-1]))]    # à égalité, le plus proche de l'équipondération
    return (1 - s) * brier_weights(P, y) + s * equal, s


class BetaLinearPool:
    """PC10 (Ranjan et Gneiting 2010) : q = B(Σ w p ; a, b), B = répartition d'une loi bêta.

    Une moyenne de probabilités calibrées est trop timide : a = b > 1 l'étale. `fit_weights=False` garde la moyenne simple (2 paramètres)."""

    def __init__(self, fit_weights: bool = False):
        self.fit_weights = fit_weights

    def fit(self, P, y) -> BetaLinearPool:
        from scipy.optimize import minimize
        from scipy.special import betainc

        P, y = np.asarray(P, dtype=float), np.asarray(y, dtype=float)
        self.weights_ = brier_weights(P, y) if self.fit_weights else np.full(P.shape[1], 1 / P.shape[1])
        m = np.clip(P @ self.weights_, EPS, 1 - EPS)

        def nll(theta: np.ndarray) -> float:
            q = np.clip(betainc(np.exp(theta[0]), np.exp(theta[1]), m), EPS, 1 - EPS)
            return float(-np.mean(y * np.log(q) + (1 - y) * np.log(1 - q)))

        res: Any = minimize(nll, np.zeros(2), method="L-BFGS-B", bounds=[(-5, 5)] * 2)
        self.a_, self.b_ = float(np.exp(res.x[0])), float(np.exp(res.x[1]))
        return self

    def predict(self, P) -> np.ndarray:
        from scipy.special import betainc

        return np.asarray(betainc(self.a_, self.b_, np.clip(np.asarray(P, dtype=float) @ self.weights_, EPS, 1 - EPS)))


class ExtremizedPool:
    """PC16 (Satopää et al. 2014) : logit(q) = a · moyenne des logits. a > 1 étale (informations différentes), a < 1 resserre.

    Un seul paramètre, estimé sur le passé : c'est la température appliquée au mélange logarithmique."""

    def fit(self, P, y) -> ExtremizedPool:
        self.map_ = TemperatureMap().fit(log_pool(P), y)
        self.a_ = float(self.map_.coef_[0])
        return self

    def predict(self, P) -> np.ndarray:
        return self.map_.predict(log_pool(P))


class HorizonCombiner:
    """PC17 : logit(q) = c + Σ a_j · logit(p_j), une colonne par horizon, la première étant celle de l'horizon visé.

    Pénalité de crête sur les horizons d'appoint seulement : très forte, on retrouve Platt sur l'horizon visé."""

    def __init__(self, ridge: float = 10.0):
        self.ridge = ridge

    def fit(self, P, y) -> HorizonCombiner:
        z = logit(P)
        penalty = np.diag(np.r_[0.0, 0.0, np.full(z.shape[1] - 1, self.ridge)])
        self.coef_ = fit_logistic(np.column_stack([np.ones(len(z)), z]), y, penalty=penalty)
        return self

    def predict(self, P) -> np.ndarray:
        z = logit(P)
        return expit(np.column_stack([np.ones(len(z)), z]) @ self.coef_)
