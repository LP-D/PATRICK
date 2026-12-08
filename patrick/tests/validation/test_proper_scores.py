"""Scores propres à 4 classes (I4), ECE adaptative (A27), test de Spiegelhalter (A26), ensembles conformes Mondrian (I18)."""
from __future__ import annotations

import math

import numpy as np
import pytest

from patrick.models.calibration import expected_calibration_error
from patrick.validation import conformal
from patrick.validation.calibration_drift import calibration_drift, spiegelhalter
from patrick.validation.metrics import (
    metrics,
    multiclass_log_loss,
    ranked_probability_score,
)


def test_rps_is_zero_when_perfect_and_one_at_the_wrong_extreme():
    y = np.array([0, 3])
    assert ranked_probability_score(y, np.eye(4)[[0, 3]]) == pytest.approx(0.0)
    assert ranked_probability_score(y, np.eye(4)[[3, 0]]) == pytest.approx(1.0)


def test_rps_charges_a_near_miss_less_than_a_far_one():
    y = np.array([3])
    near = ranked_probability_score(y, np.array([[0.0, 0.0, 1.0, 0.0]]))
    far = ranked_probability_score(y, np.array([[1.0, 0.0, 0.0, 0.0]]))
    assert near is not None and far is not None and near < far
    # la log-loss, elle, ne voit pas l'ordre des classes
    assert multiclass_log_loss(y, np.array([[0.0, 0.0, 1.0, 0.0]])) == pytest.approx(
        multiclass_log_loss(y, np.array([[1.0, 0.0, 0.0, 0.0]])))


def test_log_loss_of_the_uniform_forecast_is_log_4():
    y = np.array([0, 1, 2, 3, 1])
    assert multiclass_log_loss(y, np.full((5, 4), 0.25)) == pytest.approx(math.log(4))


def test_scores_refuse_unusable_probabilities():
    y = np.array([0, 1])
    assert ranked_probability_score(y, None) is None
    assert ranked_probability_score(y, np.full((2, 3), 1 / 3)) is None
    assert multiclass_log_loss(y, np.array([[np.nan, 0.5, 0.25, 0.25], [0.25] * 4])) is None


def test_metrics_reports_rps_and_log_loss():
    rng = np.random.default_rng(0)
    y = rng.integers(0, 4, 200)
    proba = rng.dirichlet(np.ones(4), 200)
    m = metrics(y, proba.argmax(axis=1), proba)
    assert m["RPS_4cls"] == pytest.approx(round(ranked_probability_score(y, proba), 4))
    assert m["LogLoss_4cls"] == pytest.approx(round(multiclass_log_loss(y, proba), 4))
    unrounded = metrics(y, proba.argmax(axis=1), proba, digits=None)
    assert unrounded["RPS_4cls"] == pytest.approx(ranked_probability_score(y, proba))
    assert math.isnan(metrics(y, proba.argmax(axis=1))["RPS_4cls"])


def test_quantile_ece_follows_concentrated_probabilities():
    """P(hausse) toutes entre 0,45 et 0,55 : en bacs de largeur égale tout tombe dans deux bacs, l'ECE adaptative découpe là où sont
    les prédictions et voit le défaut de pente (le modèle prédit 0,45 et 0,55 quand la fréquence vaut 0,30 et 0,70)."""
    rng = np.random.default_rng(1)
    n = 4000
    p = rng.uniform(0.45, 0.55, n)
    y = (rng.random(n) < 0.5 + 4 * (p - 0.5)).astype(float)
    uniform = expected_calibration_error(p, y)
    adaptive = expected_calibration_error(p, y, strategy="quantile")
    assert adaptive > 0.05 and adaptive > uniform * 0.9
    calibrated = rng.uniform(0, 1, n)
    assert expected_calibration_error(calibrated, (rng.random(n) < calibrated).astype(float), strategy="quantile") < 0.04
    with pytest.raises(ValueError):
        expected_calibration_error(p, y, strategy="kmeans")
    assert math.isnan(expected_calibration_error(np.empty(0), np.empty(0), strategy="quantile"))


def test_spiegelhalter_accepts_a_calibrated_model_and_rejects_an_overconfident_one():
    rng = np.random.default_rng(2)
    n = 2000
    p = rng.uniform(0.2, 0.8, n)
    y = (rng.random(n) < p).astype(float)
    ok = spiegelhalter(p, y)
    assert ok is not None and ok["p_value"] > 0.01
    overconfident = np.where(p > 0.5, 0.95, 0.05)
    bad = spiegelhalter(overconfident, y)
    assert bad is not None and bad["p_value"] < 1e-6
    # l'horizon élargit la variance (signaux qui se chevauchent) : z plus petit en valeur absolue
    assert abs(spiegelhalter(overconfident, y, horizon=5)["z"]) < abs(bad["z"])
    assert spiegelhalter(np.full(10, 0.5), np.ones(10)) is None


def test_calibration_drift_carries_the_spiegelhalter_verdict():
    rng = np.random.default_rng(3)
    n = 400
    y = (rng.random(n) < 0.5).astype(float)
    overconfident = np.where(rng.random(n) < 0.5, 0.95, 0.05)
    out = calibration_drift(overconfident, y, 0.25)
    assert out["miscalibrated"] is True and out["spiegelhalter_p"] < 0.05


def test_mondrian_sets_cover_every_class_including_the_rare_ones():
    rng = np.random.default_rng(4)
    n = 6000
    y = rng.choice(4, size=n, p=[0.1, 0.4, 0.4, 0.1])
    # un modèle peu informatif qui sous-estime les classes rares : un seuil commun les sacrifierait
    logits = rng.normal(0, 1, (n, 4)) + 0.8 * np.eye(4)[y] + np.log([0.05, 0.45, 0.45, 0.05])
    proba = np.exp(logits) / np.exp(logits).sum(axis=1, keepdims=True)
    out = conformal.class_sets(proba, y, alpha=0.2, window=1000)
    assert out["nominal"] == pytest.approx(0.8)
    assert out["coverage"] == pytest.approx(0.8, abs=0.03)
    for k in range(4):
        assert out["by_class"][k]["coverage"] == pytest.approx(0.8, abs=0.06), k
    assert out["member"].shape == (n, 4) and 1 <= out["mean_size"] <= 4


def test_mondrian_sets_include_every_class_before_calibration_exists():
    proba = np.full((10, 4), 0.25)
    out = conformal.class_sets(proba, np.arange(10) % 4, min_calibration=20)
    assert out["member"].all() and out["singleton_rate"] == 0.0
    empty = conformal.class_sets(np.empty((0, 4)), np.empty(0, dtype=int))
    assert empty["n"] == 0 and math.isnan(empty["coverage"])
