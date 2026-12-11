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
