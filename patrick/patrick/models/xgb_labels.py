"""`XGBClassifier` qui accepte des étiquettes non consécutives.

XGBoost exige que les étiquettes d'entraînement soient exactement 0..K-1 (`Invalid classes inferred from unique values of y. Expected:
[0 1 2], got [0 2 3]`). Or un pli d'entraînement peut très bien ne contenir que trois des quatre classes (série lissée ou publiée
chaque mois : la classe « baisse faible » y est vide) : le run entier plantait, y compris dans les pilotes de sélection de variables.

Ici les étiquettes sont encodées avant l'ajustement et décodées à la prédiction ; `classes_` redonne les étiquettes d'origine, dans l'ordre
des colonnes de `predict_proba`, comme le font les autres algorithmes (LightGBM, RandomForest, CatBoost).

Avec deux classes seulement, XGBoost ne transmet pas leur nombre à `multi:softprob`, qui refuse alors l'ajustement : il est donné ici."""
from __future__ import annotations

import numpy as np
from xgboost import XGBClassifier


class AnyLabelXGBClassifier(XGBClassifier):
    _label_classes = None
    _fitting = False
    _two_classes = False

    def get_xgb_params(self) -> dict:
        params = super().get_xgb_params()
        if self._two_classes and str(params.get("objective")).startswith("multi:"):
            params["num_class"] = 2
        return params

    @property
    def classes_(self) -> np.ndarray:
        if self._label_classes is not None and not self._fitting:
            return self._label_classes
        return np.arange(self.n_classes_)

    def fit(self, X, y, **kwargs):
        y = np.asarray(y).ravel()
        self._label_classes = np.unique(y)
        encoded = np.searchsorted(self._label_classes, y)
        self._fitting = True                      # XGBoost vérifie ses propres `classes_` (0..K-1) pendant l'ajustement
        self._two_classes = len(self._label_classes) == 2
        try:
            super().fit(X, encoded, **kwargs)
        finally:
            self._fitting = self._two_classes = False
        return self

    def predict(self, X, **kwargs):
        encoded = np.asarray(super().predict(X, **kwargs)).astype(int)
        if encoded.ndim == 2 and encoded.shape[1] == 2:          # deux classes : XGBoost rend une colonne 0/1 par classe
            encoded = encoded.argmax(axis=1)
        encoded = encoded.ravel()
        return self._label_classes[encoded]
