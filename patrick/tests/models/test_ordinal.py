"""I2 (200 idées, 2026-12-11) : logit ordinal (Frank et Hall) sur les 4 classes ordonnées."""
from __future__ import annotations

import numpy as np

from patrick.models import registry
from patrick.models.linear import ORDINAL_ALGO, OrdinalClassifier


def _ordered_data(n=600, seed=0):
    rng = np.random.default_rng(seed)
    X = rng.normal(size=(n, 3))
    latent = 1.5 * X[:, 0] + rng.normal(scale=0.7, size=n)
    y = np.digitize(latent, [-1.0, 0.0, 1.0])                    # 0 < 1 < 2 < 3, ordonnées par la première variable
    return X, y


def test_probabilities_are_a_distribution_and_follow_the_order():
    X, y = _ordered_data()
    model = registry.get_classifier(ORDINAL_ALGO, seed=1, C=1.0).fit(X, y)
    proba = model.predict_proba(X)
    assert proba.shape == (len(y), 4) and np.allclose(proba.sum(axis=1), 1.0) and (proba >= 0).all()
    low, high = np.array([[-3.0, 0, 0]]), np.array([[3.0, 0, 0]])
    assert model.predict(low)[0] == 0 and model.predict(high)[0] == 3
    expected = (model.predict_proba(X) * np.arange(4)).sum(axis=1)
    assert np.corrcoef(expected, X[:, 0])[0, 1] > 0.9                  # l'espérance de la classe monte avec la variable
    assert (model.predict(X) == y).mean() > 0.5


def test_a_threshold_missing_from_the_fold_does_not_break_the_fit():
    X, y = _ordered_data()
    y = np.where(y == 3, 2, y)                                          # aucune « hausse forte » dans ce pli
    model = OrdinalClassifier().fit(X, y)
    assert list(model.classes_) == [0, 1, 2] and model.predict_proba(X).shape == (len(y), 3)


def test_ordinal_is_offered_but_never_a_default_algo():
    from patrick.config import defaults as D
    from patrick.webapp import forms

    assert ORDINAL_ALGO in D.LINEAR_ALGOS and ORDINAL_ALGO in forms.ALL_ALGOS
    assert ORDINAL_ALGO not in D.DEFAULT_ML_ALGOS and ORDINAL_ALGO not in D.DEFAULT_OPTUNA_BOUNDS
