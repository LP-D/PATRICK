"""Carte de Platt posée après coup sur P(hausse) (lot quant 2, `docs/research/quant-2-probabilites-2026-12-26.md`).

`models/calibration.py` calibre les 4 classes DANS un pli, sur 7,5 % de son historique. Ici la carte est ajustée sur toutes les P(hausse)
hors échantillon déjà stockées d'un modèle (plis de test), puis appliquée à la suite : `fit(p, y)` sur des lignes PASSÉES et dénouées,
`predict(p)` ensuite. Bêta et spline monotone ont été mesurées à égalité avec elle, et ne sont pas gardées."""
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


class PlattMap:
    """logit(q) = c + a · logit(p), a ≥ 0 (une pente négative inverserait le modèle : elle est ramenée à 0)."""

    def fit(self, p, y) -> PlattMap:
        z = logit(p)
        self.coef_ = fit_logistic(np.column_stack([np.ones(len(z)), z]), y, lower=np.array([-np.inf, 0.0]))
        return self

    def predict(self, p) -> np.ndarray:
        return expit(self.coef_[0] + self.coef_[1] * logit(p))
