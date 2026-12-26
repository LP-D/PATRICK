"""Calibration de P(hausse) par actif, rétrécie vers sa classe d'actifs (PC7 du lot quant 2). Outil non branché.

Mesure et décision : `docs/research/quant-2-probabilites-2026-12-26.md`."""
from __future__ import annotations

import numpy as np

from patrick.models.calib_binary import expit, fit_logistic, logit


class GroupedPlatt:
    """PC7 : une carte de Platt par actif, rétrécie vers celle de son groupe (classe d'actifs) par Bayes empirique.

    Chaque actif donne un estimateur (constante, pente) et sa covariance, multipliée par l'horizon (labels qui se chevauchent). La
    dispersion VRAIE entre actifs est estimée par moments (DerSimonian et Laird) : nulle, tous les actifs prennent la carte du groupe ;
    grande, chacun garde la sienne. Un actif inconnu ou à une seule direction reçoit la carte du groupe."""

    def __init__(self, horizon: int = 1, ridge: float = 1e-3):
        self.horizon, self.ridge = horizon, ridge

    def _estimate(self, p, y) -> tuple[np.ndarray, np.ndarray]:
        z = logit(p)
        X = np.column_stack([np.ones(len(z)), z])
        prior = self.ridge * np.eye(2)
        theta = fit_logistic(X, y, penalty=prior, center=np.array([0.0, 1.0]))
        q = expit(X @ theta)
        return theta, np.linalg.inv((X * (q * (1 - q))[:, None]).T @ X + prior) * self.horizon

    def fit(self, series: dict[str, tuple[np.ndarray, np.ndarray]]) -> GroupedPlatt:
        est = {k: self._estimate(p, y) for k, (p, y) in series.items() if len(y) and 0 < np.mean(y) < 1}
        if not est:
            raise ValueError("aucune série du groupe n'a les deux directions")
        theta = np.array([t for t, _ in est.values()])
        var = np.array([np.diag(v) for _, v in est.values()])
        w = 1 / var
        mean = (w * theta).sum(axis=0) / w.sum(axis=0)
        k = len(theta)
        spread = (w * (theta - mean) ** 2).sum(axis=0)
        denom = w.sum(axis=0) - (w ** 2).sum(axis=0) / w.sum(axis=0)
        self.tau2_ = np.maximum((spread - (k - 1)) / np.maximum(denom, 1e-12), 0.0) if k > 1 else np.zeros(2)
        w = 1 / (var + self.tau2_)
        self.group_ = (w * theta).sum(axis=0) / w.sum(axis=0)
        self.coef_, prior_precision = {}, np.diag(1 / np.maximum(self.tau2_, 1e-9))
        for name, (t, v) in est.items():
            precision = np.linalg.inv(v)
            self.coef_[name] = np.linalg.solve(precision + prior_precision, precision @ t + prior_precision @ self.group_)
        return self

    def predict(self, name: str, p) -> np.ndarray:
        c, a = self.coef_.get(name, self.group_)
        return expit(c + max(a, 0.0) * logit(p))
