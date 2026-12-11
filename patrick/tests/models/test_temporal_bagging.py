"""I46 (200 idées, 2026-12-11) : bagging temporel sur plusieurs fenêtres de départ."""
from __future__ import annotations

import pickle

import numpy as np

from patrick.models import registry
from patrick.models.temporal_bagging import TemporalBaggingClassifier, window_starts


def _data(n=600, seed=0):
    rng = np.random.default_rng(seed)
    X = rng.normal(size=(n, 5))
    y = (X[:, 0] + rng.normal(0, 1, n) > 0).astype(int) + 2 * (X[:, 1] > 1.2)
    return X, y


def test_windows_start_later_and_later_but_all_reach_the_train_end():
    assert window_starts(1000, 4) == [0, 125, 250, 375]
    assert window_starts(60, 4) == [0, 7]                    # moins de 50 lignes : fenêtre écartée
    assert window_starts(40, 4) == [0]                       # trop court : une seule fenêtre plutôt que des fenêtres vides
    assert window_starts(1000, 1) == [0]


def test_the_registry_wraps_only_when_asked_and_probabilities_stay_a_distribution():
    X, y = _data()
    assert not isinstance(registry.get_classifier("LightGBM", seed=1), TemporalBaggingClassifier)
    clf = registry.get_classifier("LightGBM", seed=1, temporal_bags=3, n_estimators=20)
    assert isinstance(clf, TemporalBaggingClassifier)
    clf.fit(X[:500], y[:500])
    assert len(clf.estimators_) == 3 and clf.estimators_[1].random_state == 2
    proba = clf.predict_proba(X[500:])
    assert proba.shape == (100, len(np.unique(y[:500]))) and np.allclose(proba.sum(axis=1), 1)
    assert clf.feature_importances_.shape == (5,)
    again = pickle.loads(pickle.dumps(clf))
    assert np.allclose(again.predict_proba(X[500:]), proba)


def test_the_run_setting_wraps_every_tree_classifier_but_not_stacking_or_deep():
    try:
        registry.set_temporal_bags(2)
        assert isinstance(registry.get_classifier("RandomForest", seed=0), TemporalBaggingClassifier)
        assert not isinstance(registry.get_classifier("Stacking", seed=0), TemporalBaggingClassifier)
    finally:
        registry.set_temporal_bags(None)
    assert not isinstance(registry.get_classifier("RandomForest", seed=0), TemporalBaggingClassifier)
