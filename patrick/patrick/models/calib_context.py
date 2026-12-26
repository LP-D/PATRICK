"""Calibrations qui dépendent du contexte (lot quant 2) : glissante (PC6), groupée et rétrécie (PC7), par régime (PC8), et correction du
décalage de fréquence des classes (PC9).

Règle commune : une ligne ne sert à calibrer qu'une fois DÉNOUÉE. Le signal de la barre i à l'horizon h est jugé à la barre i + h ; au
moment du signal t, seules les lignes i ≤ t - h sont utilisables."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

import numpy as np

from patrick.models.calib_binary import PlattMap, expit, fit_logistic, logit


def rolling_recalibration(p, y, horizon: int, *, window: int = 500, min_rows: int = 100, every: int = 5, start: int = 0,
                          factory: Callable[[], Any] = PlattMap) -> np.ndarray:
    """PC6 : P recalibrée ligne à ligne sur les `window` dernières lignes dénouées, carte réajustée toutes les `every` barres.

    Avant `min_rows` lignes dénouées (ou si une seule direction y figure), la probabilité brute est rendue. `start` : première ligne à
    recalibrer (les précédentes servent seulement d'historique et sont rendues brutes)."""
    p, y = np.asarray(p, dtype=float), np.asarray(y, dtype=float)
    out, model = p.copy(), None
    for t in range(start, len(p)):
        if (t - start) % every == 0:
            end = t - horizon + 1
            lo = max(0, end - window)
            usable = end - lo >= min_rows and 0 < y[lo:end].mean() < 1
            model = factory().fit(p[lo:end], y[lo:end]) if usable else None
        if model is not None:
            out[t] = float(model.predict(p[t:t + 1])[0])
    return out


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


class RegimePlatt:
    """PC8 : une carte de Platt par régime connu au moment du signal ; un régime de moins de `min_rows` lignes prend la carte globale."""

    def __init__(self, min_rows: int = 250):
        self.min_rows = min_rows

    def fit(self, p, y, regime) -> RegimePlatt:
        p, y, regime = np.asarray(p, dtype=float), np.asarray(y, dtype=float), np.asarray(regime)
        self.global_ = PlattMap().fit(p, y)
        self.maps_ = {}
        for r in np.unique(regime):
            m = regime == r
            if m.sum() >= self.min_rows and 0 < y[m].mean() < 1:
                self.maps_[r] = PlattMap().fit(p[m], y[m])
        return self

    def predict(self, p, regime) -> np.ndarray:
        p, regime = np.asarray(p, dtype=float), np.asarray(regime)
        out = self.global_.predict(p)
        for r, model in self.maps_.items():
            m = regime == r
            if m.any():
                out[m] = model.predict(p[m])
        return out


def prior_shift(proba, train_prior, *, max_iter: int = 1000, tol: float = 1e-8) -> tuple[np.ndarray, np.ndarray]:
    """PC9 (Saerens, Latinne et Decaestecker 2002) : probabilités corrigées et nouvelles fréquences, par EM, SANS étiquettes récentes.

    Suppose que seules les fréquences des classes ont bougé (p(x | classe) constant) et que les probabilités d'origine sont calibrées sous
    `train_prior`. `proba` : (n, K). L'appelant ne passe que des lignes déjà émises : les étiquettes ne servent pas, le futur non plus."""
    p, prior0 = np.asarray(proba, dtype=float), np.asarray(train_prior, dtype=float)
    prior = prior0.copy()
    q = p
    for _ in range(max_iter):
        q = p * (prior / prior0)
        q = q / q.sum(axis=1, keepdims=True)
        new = q.mean(axis=0)
        done = np.abs(new - prior).max() < tol
        prior = new
        if done:
            break
    return q, prior
