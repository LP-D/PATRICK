"""Assemblage des tests Diebold-Mariano (`pipeline/dm_tests.py`) : quelle baseline, quelles lignes, quelles pertes. Le test lui-même est
vérifié dans `tests/validation/test_diebold_mariano.py`."""
from __future__ import annotations

import math
from types import SimpleNamespace

import numpy as np
import pytest

from patrick.pipeline import dm_tests, engine
from patrick.validation.diebold_mariano import diebold_mariano


def _fold(preds, f1):
    return SimpleNamespace(baseline_predictions=preds, baselines={k: {"F1_dir": v} for k, v in f1.items()})


def test_the_best_baseline_is_chosen_only_among_the_candidates():
    fd = _fold({"A": np.array([1]), "B": np.array([2]), "C": np.array([3])}, {"A": 0.4, "B": 0.5, "C": 0.9})
    name, pred = dm_tests._best_baseline_among(fd, ["A", "B"])
    assert name == "B" and pred.tolist() == [2]


def test_a_baseline_without_prediction_or_score_is_skipped():
    fd = _fold({"A": np.array([1]), "B": np.array([2])}, {"A": 0.1, "B": math.nan, "C": 0.9})
    assert dm_tests._best_baseline_among(fd, ["C", "B", "A"])[0] == "A"
    assert dm_tests._best_baseline_among(fd, ["C", "B"]) == (None, None)
    assert dm_tests._best_baseline_among(SimpleNamespace(baseline_predictions=None, baselines=None), ["A"]) == (None, None)


def test_every_known_baseline_kind_is_computed_by_the_engine():
    """Une clé mal écrite donnerait un test absent, sans erreur."""
    import inspect

    from patrick.validation import baselines
    source = inspect.getsource(baselines) + inspect.getsource(engine)
    for key in dm_tests._BASELINE_KIND_TO_KEY.values():
        assert key in source or key.removeprefix("BASELINE_") in source, key
    assert dm_tests._COMMON_BASELINE_KEY in dm_tests._BASELINE_KIND_TO_KEY.values()


def test_each_kind_is_compared_on_its_own_baseline():
    rng = np.random.default_rng(0)
    y, pred, majority, persist = (rng.integers(0, 4, 300) for _ in range(4))
    out = dm_tests._dm_against_baselines(y, pred, {"BASELINE_majority": majority, "BASELINE_persistence": persist}, "BASELINE_majority", 2)
    for kind, base, name in (("class_specific", majority, "BASELINE_majority"), ("common", persist, "BASELINE_persistence")):
        ref = diebold_mariano((pred != y).astype(float), (base != y).astype(float), h=2)
        assert (out[kind]["baseline"], out[kind]["p_value"], out[kind]["dm_stat"]) == (name, ref["p_value"], ref["dm_stat"])


def test_a_missing_baseline_and_an_untestable_one_give_none():
    y = np.array([0, 3] * 10)
    assert dm_tests._dm_against_baselines(y, y, None, "BASELINE_majority", 1) == {"class_specific": None, "common": None}
    long = dm_tests._dm_against_baselines(y, y, {"BASELINE_persistence": y[::-1]}, None, 20)            # 20 lignes à 20 jours : un seul bloc
    assert long["common"] is None


def test_brier_and_log_losses_by_hand():
    """Classes 2 et 3 = hausse. Une ligne sans probabilité est écartée des deux pertes."""
    y = np.array([3, 0, 2, 1] * 5 + [3])
    p = np.array([0.8, 0.4, 0.6, 0.1] * 5 + [np.nan])
    brier = dm_tests.dm_brier(y, p, 0.5, 1)
    assert brier["n_obs"] == 20 and brier["brier_baseline"] == pytest.approx(0.25)
    assert brier["brier_model"] == pytest.approx((0.2 ** 2 + 0.4 ** 2 + 0.4 ** 2 + 0.1 ** 2) / 4)
    log = dm_tests.dm_logloss(y, p, 0.5, 1)
    assert log["logloss_baseline"] == pytest.approx(math.log(2))
    assert log["logloss_model"] == pytest.approx(-math.log(0.8 * 0.6 * 0.6 * 0.9) / 4)


def test_a_certain_and_wrong_probability_costs_a_finite_loss():
    out = dm_tests.dm_logloss(np.zeros(20), np.ones(20), 0.5, 1)
    assert out["logloss_model"] == pytest.approx(-math.log(dm_tests.LOGLOSS_EPS))


def test_no_result_without_probabilities_matching_rows_or_ten_rows():
    y = np.array([0, 3] * 10)
    for fn in (dm_tests.dm_brier, dm_tests.dm_logloss):
        assert fn(y, None, 0.5, 1) is None and fn(y, np.full(20, 0.5), None, 1) is None
        assert fn(y, np.full(19, 0.5), 0.5, 1) is None
        assert fn(y, np.r_[np.full(9, 0.5), np.full(11, np.nan)], 0.5, 1) is None
