"""Référence linéaire de la grille (I1 des 200 idées, 2026-12-08) : régression logistique multinomiale régularisée (filet élastique).

La grille n'avait aucun modèle linéaire : la logistique n'apparaissait que dans l'empilement, le méta-étiquetage et la sélection lasso.
Un champion à arbres qui ne bat pas une logistique sur les mêmes variables n'apporte rien (A35). Les variables arrivent déjà mises à
l'échelle par le pipeline (scaler ajusté sur l'entraînement du pli), comme pour les réseaux.

Séparé des algorithmes à arbres (`ML_ALGOS`, `DEFAULT_OPTUNA_BOUNDS`) pour la même raison que les réseaux (`config/defaults.py`) : les
bornes par défaut entrent dans la configuration de tout run et dans son hachage. Explication par valeurs de Shapley estimées par
permutation (`live/explain.py`, comme l'empilement) : `is_stack` vaut vrai pour ce chemin, ce n'est pas un arbre.
"""
from __future__ import annotations

from typing import Any

import numpy as np
import sklearn
from sklearn.base import BaseEstimator, ClassifierMixin
from sklearn.linear_model import LogisticRegression

LINEAR_ALGO = "LogisticRegression"
# scikit-learn 1.8 déprécie `penalty` (retiré en 1.10) : un `l1_ratio` entre 0 et 1 suffit à demander le filet élastique. Avant 1.8,
# `l1_ratio` est ignoré sans `penalty="elasticnet"`.
_SKLEARN = tuple(int(part) for part in sklearn.__version__.split(".")[:2] if part.isdigit())
_PENALTY: dict[str, Any] = {} if _SKLEARN >= (1, 8) else {"penalty": "elasticnet"}


class LinearClassifier(LogisticRegression):
    """`LogisticRegression` à filet élastique (solveur saga), classes pondérées ; `C` et `l1_ratio` réglés par Optuna."""

    is_stack = True            # chemin « pas un arbre » de l'explication (permutation), partagé avec l'empilement
    is_linear = True

    def __init__(self, C: float = 1.0, l1_ratio: float = 0.5, max_iter: int = 2000, class_weight="balanced",
                 random_state: int | None = 42, tol: float = 1e-4):
        super().__init__(C=C, l1_ratio=l1_ratio, solver="saga", max_iter=max_iter, **_PENALTY,
                         class_weight=class_weight, random_state=random_state, tol=tol)

    def get_params(self, deep: bool = True) -> dict:
        return {"C": self.C, "l1_ratio": self.l1_ratio, "max_iter": self.max_iter, "class_weight": self.class_weight,
                "random_state": self.random_state, "tol": self.tol}

    def set_params(self, **params):
        for key, value in params.items():
            setattr(self, key, value)
        return self

    def proba_function(self, _X_hist: np.ndarray, class_index: int):
        """Même contrat que `models/stacking.py` : `X (n, variables) -> probabilité de la classe d'indice `class_index``."""
        return lambda X: self.predict_proba(np.asarray(X, dtype=float))[:, class_index]


def build_linear(seed: int = 42, **overrides) -> LinearClassifier:
    params = {"C": 1.0, "l1_ratio": 0.5, "random_state": seed}
    params.update({k: v for k, v in overrides.items() if k in ("C", "l1_ratio", "max_iter", "class_weight", "tol")})
    return LinearClassifier(**params)


# --------------------------------------------------------------------------- I2 : modèle ordinal

ORDINAL_ALGO = "OrdinalLogit"


class OrdinalClassifier(ClassifierMixin, BaseEstimator):
    """I2 (200 idées, 2026-12-11) : les 4 classes (baisse forte < baisse < hausse < hausse forte) sont ORDONNÉES, tous les autres
    algorithmes les traitent comme nominales. Méthode de Frank et Hall (2001) : K-1 régressions logistiques P(y > k), d'où
    P(y = k) = P(y > k-1) - P(y > k), ramenées à une loi de probabilité (bornées à 0, renormalisées). Une seule force de
    régularisation `C` (L2), réglée par Optuna ; classes pondérées comme la logistique multinomiale. [S] : gain à mesurer contre elle."""

    is_stack = True            # explication par permutation (pas un arbre)
    is_linear = True

    def __init__(self, C: float = 1.0, max_iter: int = 2000, class_weight="balanced", random_state: int | None = 42,
                 tol: float = 1e-4):
        self.C, self.max_iter, self.class_weight, self.random_state, self.tol = C, max_iter, class_weight, random_state, tol

    def get_params(self, deep: bool = True) -> dict:
        return {"C": self.C, "max_iter": self.max_iter, "class_weight": self.class_weight, "random_state": self.random_state,
                "tol": self.tol}

    def set_params(self, **params) -> OrdinalClassifier:
        for key, value in params.items():
            setattr(self, key, value)
        return self

    def fit(self, X, y, sample_weight=None) -> OrdinalClassifier:
        y = np.asarray(y)
        self.classes_ = np.unique(y)
        weights = np.ones(len(y)) if sample_weight is None else np.asarray(sample_weight, dtype=float)
        if self.class_weight == "balanced":
            counts = {c: (y == c).sum() for c in self.classes_}
            weights = weights * np.array([len(y) / (len(self.classes_) * counts[c]) for c in y])
        self.models_ = []
        for k in self.classes_[:-1]:
            above = (y > k).astype(int)
            if above.min() == above.max():                       # seuil sans les deux côtés dans ce pli : probabilité constante
                self.models_.append(float(above[0]))
                continue
            model = LogisticRegression(C=self.C, max_iter=self.max_iter, tol=self.tol, random_state=self.random_state)
            model.fit(X, above, sample_weight=weights)
            self.models_.append(model)
        self.n_features_in_ = np.asarray(X).shape[1]
        return self

    def _above(self, X) -> np.ndarray:
        n = np.asarray(X).shape[0]
        cols = [np.full(n, m) if isinstance(m, float) else m.predict_proba(X)[:, 1] for m in self.models_]
        above = np.column_stack(cols) if cols else np.zeros((n, 0))
        return np.minimum.accumulate(above, axis=1)               # P(y > k) ne peut que décroître avec k

    def predict_proba(self, X) -> np.ndarray:
        above = self._above(X)
        n = above.shape[0]
        ones, zeros = np.ones((n, 1)), np.zeros((n, 1))
        cumulative = np.hstack([ones, above, zeros])
        proba = np.clip(cumulative[:, :-1] - cumulative[:, 1:], 0.0, None)
        total = proba.sum(axis=1, keepdims=True)
        return np.where(total > 0, proba / np.where(total > 0, total, 1.0), 1.0 / proba.shape[1])

    def predict(self, X) -> np.ndarray:
        return self.classes_[np.argmax(self.predict_proba(X), axis=1)]


def build_ordinal(seed: int = 42, **overrides) -> OrdinalClassifier:
    params = {"C": 1.0, "random_state": seed}
    params.update({k: v for k, v in overrides.items() if k in ("C", "max_iter", "class_weight", "tol")})
    return OrdinalClassifier(**params)
