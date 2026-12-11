"""Bagging temporel (I46 des 200 idées, 2026-12-11) : le même algorithme ajusté sur plusieurs fenêtres de départ, toutes finissant à la
fin du train, probabilités moyennées. [S]

But : réduire la variance du modèle choisi, cause identifiée du DM « pire que la baseline » dans les mondes nuls (KNOWN_ISSUES,
lecture (a)). La fenêtre k (k = 0..n−1) commence à `k / n × MAX_DROP` du train : la première prend tout, la dernière la moitié la plus
récente. Graine `seed + k` par fenêtre. Une classe absente d'une fenêtre courte y reçoit une probabilité nulle avant la moyenne.

Sur option (`models.temporal_bags`, 1 = désactivé, hors hachage). Ni les réseaux de neurones (fenêtres glissantes propres) ni
« Stacking » (qui coupe déjà le train) ne sont enveloppés, ni le chemin RandomForest à bootstrap séquentiel (pondération d'unicité).
"""
from __future__ import annotations

import numpy as np
from sklearn.base import BaseEstimator, ClassifierMixin

MAX_DROP = 0.5
MIN_ROWS = 50


def window_starts(n_rows: int, n_bags: int) -> list[int]:
    starts = [int(np.floor(k / n_bags * MAX_DROP * n_rows)) for k in range(n_bags)]
    return [s for s in starts if n_rows - s >= MIN_ROWS] or [0]


class TemporalBaggingClassifier(ClassifierMixin, BaseEstimator):
    """Enveloppe picklable : les modèles de base sont construits par `registry.get_classifier(algo, ...)` à l'ajustement."""

    def __init__(self, algo: str, n_bags: int = 3, seed: int = 42, params: dict | None = None):
        self.algo = algo
        self.n_bags = n_bags
        self.seed = seed
        self.params = params

    def fit(self, X, y, sample_weight=None):
        from patrick.models import registry

        X, y = np.asarray(X), np.asarray(y)
        self.classes_ = np.unique(y)
        self.estimators_ = []
        for k, start in enumerate(window_starts(len(y), int(self.n_bags))):
            clf = registry.get_classifier(self.algo, seed=int(self.seed) + k, temporal_bags=1, **dict(self.params or {}))
            if np.unique(y[start:]).size < 2:
                continue
            if sample_weight is not None:
                clf.fit(X[start:], y[start:], sample_weight=np.asarray(sample_weight)[start:])
            else:
                clf.fit(X[start:], y[start:])
            self.estimators_.append(clf)
        self.n_features_in_ = X.shape[1]
        return self

    def predict_proba(self, X):
        out = np.zeros((len(X), len(self.classes_)))
        pos = {c: i for i, c in enumerate(self.classes_.tolist())}
        for clf in self.estimators_:
            proba = clf.predict_proba(X)
            for j, c in enumerate(np.asarray(clf.classes_).tolist()):
                out[:, pos[c]] += proba[:, j]
        out /= max(len(self.estimators_), 1)
        total = out.sum(axis=1, keepdims=True)
        return np.divide(out, total, out=np.full_like(out, 1 / len(self.classes_)), where=total > 0)

    def predict(self, X):
        return self.classes_[np.argmax(self.predict_proba(X), axis=1)]

    @property
    def feature_importances_(self):
        imps = [np.asarray(c.feature_importances_, dtype=float) for c in self.estimators_ if hasattr(c, "feature_importances_")]
        if not imps:
            raise AttributeError("feature_importances_")
        return np.mean(imps, axis=0)
