"""Lot 4 du 26/12/2026, modèles à arbres : ML1 ExtraTrees, ML2 forêt honnête, ML3 DART, ML4 feuilles linéaires, ML5 boosting probabiliste,
ML12 perte focale, ML24 arbre distillé. Mesures : `docs/research/quant-4-modeles-2026-12-26.md`."""
from __future__ import annotations

from typing import Any

import numpy as np
from lightgbm import Booster, Dataset, LGBMClassifier, train
from sklearn.base import BaseEstimator, ClassifierMixin
from sklearn.ensemble import ExtraTreesClassifier, RandomForestClassifier
from sklearn.tree import DecisionTreeRegressor, export_text

BOOST: dict[str, Any] = {"n_estimators": 200, "max_depth": 5, "learning_rate": 0.05, "num_leaves": 31, "min_child_samples": 10,
                         "subsample": 0.8, "verbose": -1, "n_jobs": 1}         # réglages de LightGBM dans `models/registry.py`


def build_extra_trees(seed: int = 42, **overrides) -> ExtraTreesClassifier:
    """ML1 : mêmes réglages que la forêt du registre ; les coupures sont tirées au hasard au lieu d'être cherchées."""
    return ExtraTreesClassifier(**{"n_estimators": 200, "max_depth": 6, "min_samples_leaf": 5, "random_state": seed, "n_jobs": 1, **overrides})


def build_dart(seed: int = 42, **overrides) -> LGBMClassifier:
    """ML3 : à chaque tour, 10 % des arbres déjà construits sont mis de côté (Vinayak et Gilad-Bachrach, 2015)."""
    return LGBMClassifier(**{**BOOST, "boosting_type": "dart", "drop_rate": 0.1, "random_state": seed, **overrides})


def build_linear_tree(seed: int = 42, **overrides) -> LGBMClassifier:
    """ML4 : une régression linéaire dans chaque feuille (Shi et al., 2019), régularisée."""
    return LGBMClassifier(**{**BOOST, "linear_tree": True, "linear_lambda": 1.0, "random_state": seed, **overrides})


class HonestForest(ClassifierMixin, BaseEstimator):
    """ML2 : chaque arbre choisit ses coupures sur une moitié de l'échantillon et estime ses fréquences sur l'autre (Wager et Athey, 2018).

    Les moitiés sont faites de blocs de `block` lignes consécutives : deux lignes voisines partagent presque la même étiquette à un horizon
    long, un partage ligne à ligne ne séparerait rien. Une feuille vide côté estimation rend la fréquence d'ensemble (`prior` observations)."""

    def __init__(self, n_estimators: int = 200, max_depth: int = 6, min_samples_leaf: int = 5, block: int = 63, prior: float = 5.0,
                 random_state: int = 42):
        self.n_estimators, self.max_depth, self.min_samples_leaf = n_estimators, max_depth, min_samples_leaf
        self.block, self.prior, self.random_state = block, prior, random_state

    def fit(self, X, y, sample_weight=None) -> HonestForest:
        X, y = np.asarray(X, dtype=float), np.asarray(y)
        w = np.ones(len(X)) if sample_weight is None else np.asarray(sample_weight, dtype=float)
        self.classes_, codes = np.unique(y, return_inverse=True)
        hits = np.eye(len(self.classes_))[codes] * w[:, None]
        share = hits.sum(axis=0) / w.sum()
        rng = np.random.default_rng(self.random_state)
        blocks = np.arange(len(X)) // self.block
        self.trees_, self.values_ = [], []
        for _ in range(self.n_estimators):
            order = rng.permutation(blocks[-1] + 1)
            split = np.isin(blocks, order[: max(1, len(order) // 2)])
            if split.all():                                     # un seul bloc : partage au hasard
                split = rng.random(len(X)) < 0.5
            tree = RandomForestClassifier(n_estimators=1, max_depth=self.max_depth, min_samples_leaf=self.min_samples_leaf, bootstrap=False,
                                          max_features="sqrt", random_state=int(rng.integers(2 ** 31))).fit(X[split], codes[split])
            leaves = tree.apply(X[~split])[:, 0]
            count = np.zeros((tree.estimators_[0].tree_.node_count, len(self.classes_)))
            np.add.at(count, leaves, hits[~split])
            count += self.prior * share
            self.trees_.append(tree)
            self.values_.append(count / count.sum(axis=1, keepdims=True))
        self.n_features_in_ = X.shape[1]
        return self

    def predict_proba(self, X) -> np.ndarray:
        X = np.asarray(X, dtype=float)
        return np.mean([v[t.apply(X)[:, 0]] for t, v in zip(self.trees_, self.values_, strict=True)], axis=0)

    def predict(self, X) -> np.ndarray:
        return self.classes_[self.predict_proba(X).argmax(axis=1)]


class NaturalBoosting(BaseEstimator):
    """ML5 : boosting probabiliste (Duan et al., 2020) pour la valeur exacte. Prédit une loi normale : moyenne et écart-type dépendent des variables.

    À chaque tour, deux petits arbres apprennent le gradient NATUREL de la log-vraisemblance (celui de la moyenne : l'écart ; celui du log
    de l'écart-type : (1 - écart²/variance) / 2), et leur pas commun est choisi par recherche linéaire sur l'échantillon."""

    def __init__(self, n_estimators: int = 200, learning_rate: float = 0.03, max_depth: int = 3, min_samples_leaf: int = 50,
                 subsample: float = 0.5, random_state: int = 42):
        self.n_estimators, self.learning_rate, self.max_depth = n_estimators, learning_rate, max_depth
        self.min_samples_leaf, self.subsample, self.random_state = min_samples_leaf, subsample, random_state

    @staticmethod
    def _nll(y, mu, log_sd) -> float:
        return float(np.mean(log_sd + 0.5 * (y - mu) ** 2 * np.exp(-2 * log_sd)))

    def fit(self, X, y, sample_weight=None) -> NaturalBoosting:
        X, y = np.asarray(X, dtype=float), np.asarray(y, dtype=float)
        w = np.ones(len(y)) if sample_weight is None else np.asarray(sample_weight, dtype=float)
        self.start_ = (float(np.average(y, weights=w)), float(np.log(max(np.sqrt(np.average((y - np.average(y, weights=w)) ** 2, weights=w)), 1e-9))))
        mu, log_sd = np.full(len(y), self.start_[0]), np.full(len(y), self.start_[1])
        rng = np.random.default_rng(self.random_state)
        self.stages_ = []
        for _ in range(self.n_estimators):
            rows = np.flatnonzero(rng.random(len(y)) < self.subsample)
            resid = y - mu
            steps = []
            for target in (resid, 0.5 * (resid ** 2 * np.exp(-2 * log_sd) - 1)):
                tree = DecisionTreeRegressor(max_depth=self.max_depth, min_samples_leaf=self.min_samples_leaf, random_state=int(rng.integers(2 ** 31)))
                steps.append(tree.fit(X[rows], target[rows], sample_weight=w[rows]))
            d_mu, d_log = steps[0].predict(X), np.clip(steps[1].predict(X), -2, 2)
            now, scale = self._nll(y, mu, log_sd), 1.0
            while scale > 1e-3 and self._nll(y, mu + scale * d_mu, log_sd + scale * d_log) > now:
                scale /= 2
            step = self.learning_rate * scale
            mu, log_sd = mu + step * d_mu, log_sd + step * d_log
            self.stages_.append((steps[0], steps[1], step))
        self.n_features_in_ = X.shape[1]
        return self

    def predict_dist(self, X) -> tuple[np.ndarray, np.ndarray]:
        """(moyenne, écart-type) de chaque ligne."""
        X = np.asarray(X, dtype=float)
        mu, log_sd = np.full(len(X), self.start_[0]), np.full(len(X), self.start_[1])
        for a, b, step in self.stages_:
            mu, log_sd = mu + step * a.predict(X), log_sd + step * np.clip(b.predict(X), -2, 2)
        return mu, np.exp(log_sd)

    def predict(self, X) -> np.ndarray:
        return self.predict_dist(X)[0]

    def probability_up(self, X) -> np.ndarray:
        from scipy.stats import norm
        mu, sd = self.predict_dist(X)
        return np.asarray(norm.cdf(mu / sd))


def softmax(raw: np.ndarray) -> np.ndarray:
    e = np.exp(raw - raw.max(axis=1, keepdims=True))
    return e / e.sum(axis=1, keepdims=True)


class FocalBoosting(ClassifierMixin, BaseEstimator):
    """ML12 : LightGBM à perte focale (Lin et al., 2017), `-(1 - p)^gamma log p` pour la vraie classe. `gamma = 0` : l'entropie croisée."""

    def __init__(self, gamma: float = 2.0, n_estimators: int = 200, max_depth: int = 5, learning_rate: float = 0.05, num_leaves: int = 31,
                 min_child_samples: int = 10, random_state: int = 42):
        self.gamma, self.n_estimators, self.max_depth, self.learning_rate = gamma, n_estimators, max_depth, learning_rate
        self.num_leaves, self.min_child_samples, self.random_state = num_leaves, min_child_samples, random_state

    def gradient(self, raw: np.ndarray, codes: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Gradient exact et hessienne approchée (positive) par rapport aux scores."""
        p = np.clip(softmax(raw), 1e-7, 1 - 1e-7)
        hit = np.eye(raw.shape[1])[codes]
        pt = (p * hit).sum(axis=1, keepdims=True)
        slope = self.gamma * pt * (1 - pt) ** (self.gamma - 1) * np.log(pt) - (1 - pt) ** self.gamma
        k = raw.shape[1]
        return slope * (hit - p), np.maximum(-slope * p * (1 - p) * k / (k - 1), 1e-6)

    def fit(self, X, y, sample_weight=None) -> FocalBoosting:
        X = np.asarray(X, dtype=float)
        self.classes_, codes = np.unique(np.asarray(y), return_inverse=True)
        k = len(self.classes_)
        w = np.ones(len(codes)) if sample_weight is None else np.asarray(sample_weight, dtype=float)
        self.prior_ = np.log(np.bincount(codes, weights=w, minlength=k) / w.sum())

        def objective(raw, _data):
            grad, hess = self.gradient(np.asarray(raw).reshape((len(codes), k), order="F") + self.prior_, codes)
            return (grad * w[:, None]).ravel(order="F"), (hess * w[:, None]).ravel(order="F")

        params = {"objective": objective, "num_class": k, "max_depth": self.max_depth, "learning_rate": self.learning_rate, "verbose": -1,
                  "num_leaves": self.num_leaves, "min_data_in_leaf": self.min_child_samples, "num_threads": 1, "seed": self.random_state}
        self.booster_: Booster = train(params, Dataset(X, label=codes), num_boost_round=self.n_estimators)
        self.n_features_in_ = X.shape[1]
        return self

    def predict_proba(self, X) -> np.ndarray:
        raw = np.asarray(self.booster_.predict(np.asarray(X, dtype=float), raw_score=True))
        return softmax(raw + self.prior_)

    def predict(self, X) -> np.ndarray:
        return self.classes_[self.predict_proba(X).argmax(axis=1)]


class DistilledTree(BaseEstimator):
    """ML24 : un arbre court qui imite P(hausse) d'un modèle déjà ajusté (Craven et Shavlik, 1996). `fidelity_` : part de la variance du
    modèle que l'arbre reproduit sur l'entraînement ; `rules` : l'arbre en clair."""

    def __init__(self, max_depth: int = 3, min_samples_leaf: int = 100, random_state: int = 42):
        self.max_depth, self.min_samples_leaf, self.random_state = max_depth, min_samples_leaf, random_state

    def fit(self, X, teacher_p, sample_weight=None) -> DistilledTree:
        self.tree_ = DecisionTreeRegressor(max_depth=self.max_depth, min_samples_leaf=self.min_samples_leaf, random_state=self.random_state)
        self.tree_.fit(X, teacher_p, sample_weight=sample_weight)
        self.fidelity_ = float(self.tree_.score(X, teacher_p, sample_weight=sample_weight))
        return self

    def probability_up(self, X) -> np.ndarray:
        return np.clip(self.tree_.predict(X), 0.0, 1.0)

    def rules(self, names: list[str]) -> str:
        return export_text(self.tree_, feature_names=names, decimals=2)
