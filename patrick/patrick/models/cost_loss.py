"""QT37 : perte de XGBoost qui fait payer les erreurs de direction selon l'ampleur du mouvement manqué.

La log-loss des quatre classes traite « forte baisse prise pour une faible baisse » comme « forte baisse prise pour une hausse ». La
seconde coûte bien plus. Ici, à la log-loss s'ajoute `poids x coût attendu` : la probabilité mise du mauvais côté, multipliée par 2 quand le
mouvement réel est fort et par 1 quand il est faible.

Le second membre n'est pas convexe : la courbure donnée aux arbres est un majorant (`2 p (1 - p) (1 + poids x coût / 2)`), qui garde des pas
prudents. Un pli à moins de trois classes garde la perte ordinaire. À comparer à la perte d'origine avant tout usage : rien n'est prouvé."""
from __future__ import annotations

import numpy as np

from patrick.models.xgb_labels import AnyLabelXGBClassifier

MOVE_COST = np.array([2.0, 1.0, 1.0, 2.0])          # forte baisse, faible baisse, faible hausse, forte hausse


def cost_matrix(classes: np.ndarray) -> np.ndarray:
    """Coût (ligne = classe réelle, colonne = classe prédite) : nul du bon côté, ampleur du mouvement réel du mauvais."""
    classes = np.asarray(classes, dtype=int)
    up = classes >= 2
    return MOVE_COST[classes][:, None] * (up[:, None] != up[None, :])


class DirectionCostLoss:
    """Objectif au format de l'interface scikit-learn de XGBoost ; objet plutôt que fonction locale pour rester sérialisable."""

    def __init__(self, weight: float, classes: np.ndarray):
        self.weight = float(weight)
        self.cost = cost_matrix(classes)

    def value(self, y: np.ndarray, margin: np.ndarray) -> np.ndarray:
        p, rows = _softmax(margin), np.asarray(y, dtype=int)
        return -np.log(p[np.arange(len(p)), rows]) + self.weight * (p * self.cost[rows]).sum(axis=1)

    def __call__(self, y_true, y_pred, sample_weight=None):
        y = np.asarray(y_true, dtype=int)
        p = _softmax(np.asarray(y_pred, dtype=float).reshape(len(y), -1))
        cost = self.cost[y]
        grad = p + self.weight * p * (cost - (p * cost).sum(axis=1, keepdims=True))
        grad[np.arange(len(y)), y] -= 1.0
        hess = np.maximum(2.0 * p * (1.0 - p) * (1.0 + self.weight * cost.max(axis=1, keepdims=True) / 2.0), 1e-6)
        if sample_weight is not None:
            w = np.asarray(sample_weight, dtype=float)[:, None]
            grad, hess = grad * w, hess * w
        return grad, hess


def _softmax(margin: np.ndarray) -> np.ndarray:
    z = np.exp(margin - margin.max(axis=1, keepdims=True))
    return z / z.sum(axis=1, keepdims=True)


class CostAwareXGBClassifier(AnyLabelXGBClassifier):
    def __init__(self, *, cost_weight: float = 1.0, **kwargs):
        self.cost_weight = cost_weight
        super().__init__(**kwargs)

    def get_xgb_params(self) -> dict:
        params = super().get_xgb_params()
        params.pop("cost_weight", None)
        return params

    def fit(self, X, y, **kwargs):
        classes = np.unique(np.asarray(y).ravel())
        plain = self.objective
        if len(classes) >= 3:
            self.objective = DirectionCostLoss(self.cost_weight, classes)
        try:
            return super().fit(X, y, **kwargs)
        finally:
            self.objective = plain          # la prédiction reste celle de `multi:softprob`
