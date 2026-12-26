"""Lot 4 du 26/12/2026, modèles sur plusieurs actifs ou plusieurs horizons : ML16 LambdaRank, ML18 multi-tâche, ML19 transfert. Mesures :
`docs/research/quant-4-modeles-2026-12-26.md`."""
from __future__ import annotations

import warnings

import numpy as np
from lightgbm import LGBMClassifier, LGBMRanker
from sklearn.base import BaseEstimator, ClassifierMixin
from sklearn.exceptions import ConvergenceWarning
from sklearn.neural_network import MLPClassifier

from patrick.models.ml_trees import BOOST, softmax


class DateRanker(BaseEstimator):
    """ML16 : LambdaRank (Burges, 2010) entre les actifs d'une même date. `fit(X, z, dates)` : `z` rendement en volatilités ; la pertinence est le
    rang de l'actif ce jour-là, en `levels` niveaux. `predict` rend un score qui ne se compare qu'entre actifs d'une même date."""

    def __init__(self, levels: int = 5, min_assets: int = 3, random_state: int = 42):
        self.levels, self.min_assets, self.random_state = levels, min_assets, random_state

    def relevance(self, z: np.ndarray, groups: np.ndarray) -> np.ndarray:
        """Rang de chaque ligne dans sa date, ramené à 0 ... levels - 1. `groups` : tailles des dates, lignes déjà triées par date."""
        out, start = np.empty(len(z), dtype=int), 0
        for size in groups:
            rank = z[start:start + size].argsort().argsort()
            out[start:start + size] = rank * self.levels // size
            start += size
        return out

    def fit(self, X, z, dates) -> DateRanker:
        X, z, dates = np.asarray(X, dtype=float), np.asarray(z, dtype=float), np.asarray(dates)
        order = np.argsort(dates, kind="stable")
        _, index, counts = np.unique(dates[order], return_inverse=True, return_counts=True)
        order = order[counts[index] >= self.min_assets]
        groups = np.unique(dates[order], return_counts=True)[1]
        self.model_ = LGBMRanker(**{**BOOST, "random_state": self.random_state}).fit(X[order], self.relevance(z[order], groups), group=groups)
        self.n_features_in_ = X.shape[1]
        return self

    def predict(self, X) -> np.ndarray:
        return np.asarray(self.model_.predict(np.asarray(X, dtype=float)))


class MultiHorizonNet(ClassifierMixin, BaseEstimator):
    """ML18 : une couche commune, une sortie par horizon (Caruana, 1997). `fit(X, Y)` : `Y (lignes, horizons)` en 0 / 1 ; `predict_proba` rend la
    direction à l'horizon `main` (colonne). Moyenne de `n_nets` réseaux de graines différentes. Une seule colonne : le même réseau sans aide."""

    def __init__(self, main: int = 0, hidden: int = 16, alpha: float = 1.0, epochs: int = 30, n_nets: int = 3, random_state: int = 42):
        self.main, self.hidden, self.alpha, self.epochs, self.n_nets, self.random_state = main, hidden, alpha, epochs, n_nets, random_state

    def fit(self, X, y, sample_weight=None) -> MultiHorizonNet:
        X, Y = np.asarray(X, dtype=float), np.asarray(y).astype(int)
        Y = Y[:, None] if Y.ndim == 1 else Y
        self.nets_ = []
        for i in range(self.n_nets):
            net = MLPClassifier((self.hidden,), alpha=self.alpha, max_iter=self.epochs, batch_size=128, random_state=self.random_state + i)          # type: ignore[arg-type]
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", ConvergenceWarning)             # nombre d'époques fixé, volontairement court
                self.nets_.append(net.fit(X, Y if Y.shape[1] > 1 else Y[:, 0], sample_weight=sample_weight))
        self.single_ = Y.shape[1] == 1
        self.classes_, self.n_features_in_ = np.array([0, 1]), X.shape[1]
        return self

    def predict_proba(self, X) -> np.ndarray:
        column = 1 if self.single_ else self.main                              # une sortie : (non, oui) ; plusieurs : P(oui) par horizon
        p = np.mean([net.predict_proba(np.asarray(X, dtype=float))[:, column] for net in self.nets_], axis=0)
        return np.column_stack([1 - p, p])

    def predict(self, X) -> np.ndarray:
        return (self.predict_proba(X)[:, 1] > 0.5).astype(int)


class TransferBoosting(ClassifierMixin, BaseEstimator):
    """ML19 : LightGBM appris sur toute la classe d'actifs (`source`, déjà ajusté), puis `n_estimators` arbres de plus sur l'actif seul, qui
    partent du score de la classe. `source` doit connaître les mêmes classes que l'actif."""

    def __init__(self, source: LGBMClassifier, n_estimators: int = 50, learning_rate: float = 0.03, random_state: int = 42):
        self.source, self.n_estimators, self.learning_rate, self.random_state = source, n_estimators, learning_rate, random_state

    def _start(self, X) -> np.ndarray:
        return np.asarray(self.source.predict_proba(X, raw_score=True))

    def fit(self, X, y, sample_weight=None) -> TransferBoosting:
        X, y = np.asarray(X, dtype=float), np.asarray(y)
        if not np.array_equal(np.unique(y), self.source.classes_):
            raise ValueError("l'actif et sa classe d'actifs n'ont pas les mêmes étiquettes")
        params = {**BOOST, "n_estimators": self.n_estimators, "learning_rate": self.learning_rate, "random_state": self.random_state}
        self.model_ = LGBMClassifier(**params).fit(X, y, sample_weight=sample_weight, init_score=self._start(X))
        self.classes_, self.n_features_in_ = self.source.classes_, X.shape[1]
        return self

    def predict_proba(self, X) -> np.ndarray:
        X = np.asarray(X, dtype=float)
        raw = self._start(X) + np.asarray(self.model_.predict_proba(X, raw_score=True))
        if raw.ndim == 1:                                                      # deux classes : un seul score
            p = 1 / (1 + np.exp(-raw))
            return np.column_stack([1 - p, p])
        return softmax(raw)

    def predict(self, X) -> np.ndarray:
        return self.classes_[self.predict_proba(X).argmax(axis=1)]
