"""Calibration de Dirichlet des 4 classes (PC4 ; Kull et al. 2019) : q = softmax(W · ln p + b), W pleine.

La température n'a qu'un paramètre et garde l'ordre des classes ; ici une classe peut emprunter à une autre. 20 paramètres pour 4 classes :
la pénalité « ODIR » (coefficients hors diagonale et biais) est indispensable, sa force est choisie sur la fin des lignes de `fit`."""
from __future__ import annotations

from typing import Any

import numpy as np

EPS = 1e-6


def _log_softmax(z: np.ndarray) -> np.ndarray:
    z = z - z.max(axis=1, keepdims=True)
    return z - np.log(np.exp(z).sum(axis=1, keepdims=True))


class DirichletMap:
    """`fit(proba, y)` avec `y` = indice de colonne (0..K-1). La pénalité tire W vers l'identité et b vers 0 : infinie, p est inchangé."""

    def __init__(self, penalties: tuple[float, ...] = (0.003, 0.03, 0.3, 3.0), gap: int = 0):
        self.penalties, self.gap = penalties, gap

    @staticmethod
    def _log(proba) -> np.ndarray:
        return np.log(np.clip(np.asarray(proba, dtype=float), EPS, 1.0))

    @staticmethod
    def _solve(x: np.ndarray, y: np.ndarray, lam: float) -> np.ndarray:
        from scipy.optimize import minimize

        n, k = x.shape
        X = np.column_stack([x, np.ones(n)])
        ident = np.column_stack([np.eye(k), np.zeros(k)])
        onehot = np.eye(k)[y]

        def objective(flat: np.ndarray) -> tuple[float, np.ndarray]:
            M = flat.reshape(k, k + 1)
            logq = _log_softmax(X @ M.T)
            d = M - ident
            return (float(-(onehot * logq).sum() / n + lam * (d ** 2).sum()),
                    (((np.exp(logq) - onehot).T @ X) / n + 2 * lam * d).ravel())

        res: Any = minimize(objective, ident.ravel(), jac=True, method="L-BFGS-B")
        return np.asarray(res.x, dtype=float).reshape(k, k + 1)

    def fit(self, proba, y) -> DirichletMap:
        x, y = self._log(proba), np.asarray(y, dtype=int)
        cut = 2 * len(y) // 3
        head = max(cut - self.gap, 1)
        losses = []
        for lam in self.penalties:
            M = self._solve(x[:head], y[:head], lam)
            q = _log_softmax(np.column_stack([x[cut:], np.ones(len(y) - cut)]) @ M.T)
            losses.append(-float(q[np.arange(len(q)), y[cut:]].mean()))
        self.penalty_ = self.penalties[int(np.argmin(losses))]
        self.coef_ = self._solve(x, y, self.penalty_)
        return self

    def predict(self, proba) -> np.ndarray:
        x = self._log(proba)
        return np.exp(_log_softmax(np.column_stack([x, np.ones(len(x))]) @ self.coef_.T))
