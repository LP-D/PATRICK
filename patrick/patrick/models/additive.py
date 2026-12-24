"""QT34 et QT35 : deux modèles de plus dans la grille, proposés et jamais cochés d'office.

- `AdditiveModel` (QT34) : entre la logistique et les arbres. Chaque variable a sa propre courbe, faite de segments de droite entre ses
  quantiles, et le score est la SOMME de ces courbes. Aucune interaction : `curve` rend l'effet exact d'une variable, sans approximation SHAP.
- `GaussianProcess` (QT35) : pour les horizons longs, où il reste peu d'observations indépendantes. Loin de ce qu'il a vu, il revient à la
  fréquence moyenne des classes au lieu d'extrapoler. Son coût croît avec le cube du nombre de lignes : au plus `MAX_ROWS` lignes réparties sur
  tout l'entraînement et `MAX_FEATURES` variables, les plus corrélées à la direction DANS l'entraînement. La classification suit la
  régression sur indicatrices (Rasmussen et Williams, 2006, §6.5) : une seule factorisation pour toutes les classes, et des poids exacts."""
from __future__ import annotations

import numpy as np
from sklearn.base import BaseEstimator, ClassifierMixin, RegressorMixin
from sklearn.linear_model import LogisticRegression, Ridge

ADDITIVE_ALGO = "AdditiveModel"
GP_ALGO = "GaussianProcess"
MAX_ROWS = 1200
MAX_FEATURES = 12


class _Hinges:
    """Base de segments de droite : la variable, puis `max(0, x - noeud)` à chacun de ses quantiles intérieurs. Hors de l'intervalle vu à
    l'entraînement, la valeur est ramenée au bord : la courbe devient plate au lieu de s'envoler."""

    def __init__(self, n_knots: int):
        self.n_knots = int(n_knots)

    def fit(self, X: np.ndarray) -> _Hinges:
        self.low_, self.high_ = np.quantile(X, [0.005, 0.995], axis=0)
        grid = np.linspace(0, 1, self.n_knots + 2)[1:-1]
        self.knots_ = []
        for j in range(X.shape[1]):
            inner = np.unique(np.quantile(X[:, j], grid))
            self.knots_.append(inner[(inner > self.low_[j]) & (inner < self.high_[j])])
        self.owner_ = np.concatenate([np.full(1 + len(k), j) for j, k in enumerate(self.knots_)])
        raw = self._raw(X)
        self.mean_, sd = raw.mean(axis=0), raw.std(axis=0)
        self.scale_ = np.where(sd > 1e-12, sd, np.inf)              # variable constante : effet nul
        return self

    def _raw(self, X: np.ndarray) -> np.ndarray:
        clipped = np.clip(X, self.low_, self.high_)
        return np.column_stack([np.column_stack([clipped[:, j], *(np.maximum(clipped[:, j] - k, 0.0) for k in knots)])
                                for j, knots in enumerate(self.knots_)])

    def transform(self, X: np.ndarray) -> np.ndarray:
        return (self._raw(X) - self.mean_) / self.scale_


class _Additive(BaseEstimator):
    is_stack = True             # explication par permutation (pas un arbre), comme la logistique (`live/explain.py`)

    def __init__(self, C: float = 0.1, n_knots: int = 4, random_state: int | None = 42):
        self.C = C
        self.n_knots = n_knots
        self.random_state = random_state

    def _basis(self, X) -> np.ndarray:
        X = np.asarray(X, dtype=float)
        self.n_features_in_ = X.shape[1]
        self.hinges_ = _Hinges(self.n_knots).fit(X)
        return self.hinges_.transform(X)

    def _coef(self) -> np.ndarray:
        return np.atleast_2d(self.model_.coef_)

    def curve(self, feature: int, values) -> np.ndarray:
        """Effet de la variable `feature` aux points `values`, une ligne par classe (une seule pour un rendement) : ce que cette variable
        ajoute au score, exactement."""
        grid = np.zeros((len(values), self.n_features_in_))
        grid[:, feature] = values
        own = self.hinges_.owner_ == feature
        return self._coef()[:, own] @ self.hinges_.transform(grid)[:, own].T


class AdditiveClassifier(ClassifierMixin, _Additive):
    def fit(self, X, y, sample_weight=None):
        self.model_ = LogisticRegression(C=self.C, max_iter=500, class_weight="balanced")
        self.model_.fit(self._basis(X), np.asarray(y), sample_weight=sample_weight)
        self.classes_ = self.model_.classes_
        return self

    def predict_proba(self, X) -> np.ndarray:
        return self.model_.predict_proba(self.hinges_.transform(np.asarray(X, dtype=float)))

    def predict(self, X) -> np.ndarray:
        return self.classes_[np.argmax(self.predict_proba(X), axis=1)]

    def proba_function(self, _X_hist: np.ndarray, class_index: int):
        return lambda X: self.predict_proba(X)[:, class_index]


class AdditiveRegressor(RegressorMixin, _Additive):
    def fit(self, X, y, sample_weight=None):
        basis, r = self._basis(X), np.asarray(y, dtype=float)
        self.model_ = Ridge(alpha=1.0 / max(self.C, 1e-12)).fit(basis, r, sample_weight=sample_weight)
        return self

    def predict(self, X) -> np.ndarray:
        return self.model_.predict(self.hinges_.transform(np.asarray(X, dtype=float)))


class _GaussianProcess(BaseEstimator):
    is_stack = True

    def __init__(self, length_scale: float = 1.0, noise: float = 1.0, random_state: int | None = 42):
        self.length_scale = length_scale
        self.noise = noise
        self.random_state = random_state

    def _prepare(self, X, score, sample_weight):
        """Lignes et variables gardées. `score` : direction ou rendement, qui classe les variables sur le seul entraînement."""
        X = np.asarray(X, dtype=float)
        self.n_features_in_ = X.shape[1]
        w = np.ones(len(X)) if sample_weight is None else np.asarray(sample_weight, dtype=float)
        rows = np.unique(np.linspace(0, len(X) - 1, min(len(X), MAX_ROWS)).round().astype(int))
        sd = X.std(axis=0)
        centred = (score - score.mean()) @ (X - X.mean(axis=0))
        strength = np.abs(np.divide(centred, sd, out=np.zeros_like(sd), where=sd > 1e-12))
        self.columns_ = np.lexsort((np.arange(len(sd)), -strength))[:MAX_FEATURES]
        self.rows_ = X[rows][:, self.columns_]
        self.mean_, scale = self.rows_.mean(axis=0), self.rows_.std(axis=0)
        self.scale_ = np.where(scale > 1e-12, scale, np.inf)
        self.rows_ = np.clip((self.rows_ - self.mean_) / self.scale_, -5, 5)
        return rows, np.maximum(w[rows], 1e-6)

    def _kernel(self, A: np.ndarray) -> np.ndarray:
        d2 = (A ** 2).sum(axis=1)[:, None] + (self.rows_ ** 2).sum(axis=1)[None, :] - 2 * A @ self.rows_.T
        return np.exp(-np.maximum(d2, 0) / (2 * self.length_scale ** 2 * 2 * self.rows_.shape[1]))    # distance typique au carré : 2 x variables

    def _solve(self, targets: np.ndarray, w: np.ndarray) -> None:
        from scipy.linalg import cho_factor, cho_solve
        w = w / w.mean()
        self.prior_ = (targets * w[:, None]).sum(axis=0) / w.sum()
        K = self._kernel(self.rows_)
        K[np.diag_indices_from(K)] += self.noise / w
        self.alpha_ = cho_solve(cho_factor(K, lower=True), targets - self.prior_)

    def _posterior(self, X) -> np.ndarray:
        Z = np.clip((np.asarray(X, dtype=float)[:, self.columns_] - self.mean_) / self.scale_, -5, 5)
        return self.prior_ + self._kernel(Z) @ self.alpha_


class GaussianProcessIndicator(ClassifierMixin, _GaussianProcess):
    def fit(self, X, y, sample_weight=None):
        y = np.asarray(y)
        self.classes_ = np.unique(y)
        rows, w = self._prepare(X, np.where(y >= 2, 1.0, -1.0), sample_weight)
        hits = (y[rows][:, None] == self.classes_[None, :]).astype(float)
        share = (hits * w[:, None]).sum(axis=0)
        w = w * (w.sum() / (len(self.classes_) * np.maximum(share, 1e-12)))[hits.argmax(axis=1)]          # classes équilibrées
        self._solve(hits, w)
        return self

    def predict_proba(self, X) -> np.ndarray:
        p = np.clip(self._posterior(X), 0.01, None)
        return p / p.sum(axis=1, keepdims=True)

    def predict(self, X) -> np.ndarray:
        return self.classes_[np.argmax(self.predict_proba(X), axis=1)]

    def proba_function(self, _X_hist: np.ndarray, class_index: int):
        return lambda X: self.predict_proba(X)[:, class_index]


class GaussianProcessValue(RegressorMixin, _GaussianProcess):
    def fit(self, X, y, sample_weight=None):
        r = np.asarray(y, dtype=float)
        rows, w = self._prepare(X, r, sample_weight)
        self.unit_ = float(r.std()) or 1.0
        self._solve(r[rows][:, None] / self.unit_, w)
        return self

    def predict(self, X) -> np.ndarray:
        return self._posterior(X)[:, 0] * self.unit_


_PARAMS = {ADDITIVE_ALGO: ("C", "n_knots"), GP_ALGO: ("length_scale", "noise")}


def build(algo: str, seed: int = 42, regressor: bool = False, **overrides):
    kinds = {ADDITIVE_ALGO: (AdditiveClassifier, AdditiveRegressor), GP_ALGO: (GaussianProcessIndicator, GaussianProcessValue)}
    return kinds[algo][int(regressor)](random_state=seed, **{k: v for k, v in overrides.items() if k in _PARAMS[algo]})
