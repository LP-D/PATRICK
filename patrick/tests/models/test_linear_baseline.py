"""I1 (200 idées) : régression logistique à filet élastique, référence linéaire de la grille (`models/linear.py`)."""
from __future__ import annotations

import numpy as np
import optuna

from patrick.config import defaults as D
from patrick.models import registry
from patrick.models import value as value_lib
from patrick.tuning.optuna_runner import suggest_params
from patrick.webapp import forms


def _data(n=600, seed=0):
    rng = np.random.default_rng(seed)
    X = rng.normal(size=(n, 6))
    score = X[:, 0] - 0.5 * X[:, 1] + rng.normal(scale=0.7, size=n)
    y = np.digitize(score, np.quantile(score, [0.25, 0.5, 0.75]))
    return X, y


def test_the_linear_baseline_learns_a_linear_signal_and_explains_by_permutation():
    X, y = _data()
    clf = registry.get_classifier("LogisticRegression", seed=1, C=1.0, l1_ratio=0.3).fit(X[:450], y[:450])
    proba = clf.predict_proba(X[450:])
    assert proba.shape == (150, 4) and np.allclose(proba.sum(axis=1), 1.0)
    assert (clf.predict(X[450:]) == y[450:]).mean() > 0.45                         # hasard : 0,25
    assert clf.is_stack and clf.proba_function(None, 2)(X[:3]).shape == (3,)       # chemin « pas un arbre » de l'explication


def test_optuna_searches_its_own_space_and_the_default_tree_grid_is_unchanged():
    trial = optuna.trial.FixedTrial({"C": 0.5, "l1_ratio": 0.2})
    assert suggest_params(trial, "LogisticRegression") == {"C": 0.5, "l1_ratio": 0.2}
    assert "LogisticRegression" not in D.DEFAULT_OPTUNA_BOUNDS and "LogisticRegression" not in D.DEFAULT_ML_ALGOS
    assert "LogisticRegression" in forms.ALL_ALGOS


def test_the_value_task_has_a_linear_version_too():
    rng = np.random.default_rng(2)
    X = rng.normal(size=(300, 4))
    r = 0.01 * X[:, 0] + rng.normal(scale=0.005, size=300)
    reg = value_lib.get_regressor("LogisticRegression", seed=0, C=10.0, l1_ratio=0.1).fit(X, r)
    assert np.corrcoef(reg.predict(X), r)[0, 1] > 0.5
