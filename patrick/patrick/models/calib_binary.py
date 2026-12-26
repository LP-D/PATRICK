"""Cartes de calibration de P(hausse) à forme contrôlée : bêta (PC3) et spline monotone (PC5) du lot quant 2 (26/12/2026).

Même contrat pour toutes : `fit(p, y)` sur des lignes PASSÉES et dénouées, puis `predict(p)`. `PlattMap` et `TemperatureMap` sont les
références à 2 et 1 paramètres, écrites ici sur la probabilité binaire (celles de `models/calibration.py` enveloppent un classifieur)."""
from __future__ import annotations

from typing import Any

import numpy as np

EPS = 1e-6


def logit(p) -> np.ndarray:
    q = np.clip(np.asarray(p, dtype=float), EPS, 1 - EPS)
    return np.log(q / (1 - q))


def expit(z) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-np.clip(np.asarray(z, dtype=float), -35, 35)))


def fit_logistic(X: np.ndarray, y: np.ndarray, *, lower: np.ndarray | None = None, penalty: np.ndarray | None = None,
                 center: np.ndarray | None = None) -> np.ndarray:
    """Coefficients de la régression logistique de `y` sur les colonnes de `X`, bornes basses et pénalité quadratique facultatives.

    Minimise la log-loss SOMMÉE + ½ (θ - center)' penalty (θ - center)."""
    from scipy.optimize import minimize

    X, y = np.asarray(X, dtype=float), np.asarray(y, dtype=float)
    k = X.shape[1]
    c = np.zeros(k) if center is None else np.asarray(center, dtype=float)
    P = np.zeros((k, k)) if penalty is None else np.asarray(penalty, dtype=float)

    def objective(theta: np.ndarray) -> tuple[float, np.ndarray]:
        z = X @ theta
        d = P @ (theta - c)
        value = float(np.sum(np.logaddexp(0.0, z) - y * z) + 0.5 * (theta - c) @ d)
        return value / len(y), (X.T @ (expit(z) - y) + d) / len(y)

    bounds: Any = None if lower is None else [(None if not np.isfinite(b) else float(b), None) for b in lower]
    start = c if lower is None else np.maximum(c, np.where(np.isfinite(lower), lower, c))
    res: Any = minimize(objective, start, jac=True, method="L-BFGS-B", bounds=bounds)
    return np.asarray(res.x, dtype=float)


class TemperatureMap:
    """logit(q) = a · logit(p), a ≥ 0 : un paramètre, 0,5 reste 0,5."""

    def fit(self, p, y) -> TemperatureMap:
        self.coef_ = fit_logistic(logit(p)[:, None], y, lower=np.zeros(1), center=np.ones(1))
        return self

    def predict(self, p) -> np.ndarray:
        return expit(self.coef_[0] * logit(p))


class PlattMap:
    """logit(q) = c + a · logit(p), a ≥ 0 (une pente négative inverserait le modèle : elle est ramenée à 0)."""

    def fit(self, p, y) -> PlattMap:
        z = logit(p)
        self.coef_ = fit_logistic(np.column_stack([np.ones(len(z)), z]), y, lower=np.array([-np.inf, 0.0]))
        return self

    def predict(self, p) -> np.ndarray:
        return expit(self.coef_[0] + self.coef_[1] * logit(p))


class BetaMap:
    """PC3, calibration bêta (Kull, Silva Filho et Flach 2017) : logit(q) = c + a · ln p - b · ln(1 - p), a et b ≥ 0.

    Contient l'identité (a = b = 1, c = 0), que Platt sur le score brut ne contient pas ; a ≠ b rend la carte asymétrique."""

    @staticmethod
    def _design(p) -> np.ndarray:
        q = np.clip(np.asarray(p, dtype=float), EPS, 1 - EPS)
        return np.column_stack([np.ones(len(q)), np.log(q), -np.log(1 - q)])

    def fit(self, p, y) -> BetaMap:
        self.coef_ = fit_logistic(self._design(p), y, lower=np.array([-np.inf, 0.0, 0.0]))
        return self

    def predict(self, p) -> np.ndarray:
        return expit(self._design(p) @ self.coef_)


class MonotoneSplineMap:
    """PC5 : logit(q) = spline cubique croissante de logit(p). La pénalité porte sur la courbure : très forte, elle redonne Platt.

    La force de la pénalité est choisie dans `penalties` sur le dernier tiers des lignes de `fit` (dans l'ordre du temps), donc sur le passé."""

    def __init__(self, n_knots: int = 6, penalties: tuple[float, ...] = (0.1, 1.0, 10.0, 100.0, 1000.0), gap: int = 0):
        self.n_knots, self.penalties, self.gap = n_knots, penalties, gap

    def _basis(self, z: np.ndarray) -> np.ndarray:
        return self._spline.transform(np.clip(z, self._lo, self._hi)[:, None])

    def _fit_one(self, z: np.ndarray, y: np.ndarray, lam: float) -> np.ndarray:
        B = self._basis(z)
        k = B.shape[1]
        cum = np.tril(np.ones((k, k)))                       # coefficients = cumul d'incréments ≥ 0 : la courbe est croissante
        second = np.diff(np.eye(k), n=2, axis=0) @ cum
        lower = np.r_[-np.inf, np.zeros(k - 1)]
        return cum @ fit_logistic(B @ cum, y, lower=lower, penalty=lam * second.T @ second + 1e-3 * np.eye(k))

    def fit(self, p, y) -> MonotoneSplineMap:
        from sklearn.preprocessing import SplineTransformer

        z, y = logit(p), np.asarray(y, dtype=float)
        self._lo, self._hi = float(z.min()), float(max(z.max(), z.min() + 1e-6))
        self._spline: Any = SplineTransformer(n_knots=self.n_knots, degree=3, knots="uniform").fit(np.array([[self._lo], [self._hi]]))
        cut = 2 * len(z) // 3
        losses = []
        for lam in self.penalties:
            c = self._fit_one(z[:max(cut - self.gap, 1)], y[:max(cut - self.gap, 1)], lam)
            s = self._basis(z[cut:]) @ c
            losses.append(float(np.mean(np.logaddexp(0.0, s) - y[cut:] * s)))
        self.penalty_ = self.penalties[int(np.argmin(losses))]
        self.coef_ = self._fit_one(z, y, self.penalty_)
        return self

    def predict(self, p) -> np.ndarray:
        return expit(self._basis(logit(p)) @ self.coef_)
