"""Lot J, groupe 1 : CRPS, englobement, diagramme de Murphy."""
from __future__ import annotations

import numpy as np
import pytest
from judge_support import HORIZONS, rejection_rate, world
from scipy.stats import norm

from patrick.validation.forecast_tests import encompassing_test, murphy_diagram
from patrick.validation.metrics import crps_sample


def test_crps_of_a_point_forecast_is_its_absolute_error():
    assert crps_sample([1.0, -2.0], [0.5, 1.0], [0.0]).tolist() == pytest.approx([0.5, 3.0])


def test_crps_matches_the_double_sum_definition_and_the_gaussian_formula():
    rng = np.random.default_rng(0)
    res = rng.normal(size=40)
    draws = 0.3 + res
    want = np.abs(draws - 0.9).mean() - 0.5 * np.abs(draws[:, None] - draws[None, :]).mean()
    assert crps_sample([0.9], [0.3], res)[0] == pytest.approx(want)
    grid = norm.ppf((np.arange(4000) + 0.5) / 4000)
    z = 0.7
    exact = z * (2 * norm.cdf(z) - 1) + 2 * norm.pdf(z) - 1 / np.sqrt(np.pi)
    assert crps_sample([z], [0.0], grid)[0] == pytest.approx(exact, abs=1e-3)


def test_crps_without_residuals_or_with_a_missing_value_is_nan():
    assert np.isnan(crps_sample([1.0], [0.0], [])).all()
    assert np.isnan(crps_sample([np.nan, 1.0], [0.0, 1.0], [0.0])).tolist() == [True, False]


def test_twice_the_area_under_the_murphy_curve_is_the_brier_score():
    rng = np.random.default_rng(1)
    y, p, q = rng.integers(0, 2, 300).astype(float), rng.random(300), rng.random(300)
    d = murphy_diagram(y, p, q, n_theta=4001)
    for key, prob in (("score_a", p), ("score_b", q)):
        assert 2 * np.trapezoid(d[key], d["theta"]) == pytest.approx(np.mean((prob - y) ** 2), abs=1e-3)


def test_murphy_says_who_wins_everywhere_and_when_the_curves_cross():
    y = np.array([0.0, 1.0] * 50)
    good, bad = np.where(y == 1, 0.9, 0.1), np.where(y == 1, 0.6, 0.4)
    d = murphy_diagram(y, good, bad)
    assert d["share_a_better"] > 0 and d["share_b_better"] == 0 and d["verdict"] == "a_never_worse"
    assert murphy_diagram(y, bad, good)["verdict"] == "b_never_worse"
    assert murphy_diagram(y, good, good)["verdict"] == "same"
    timid, bold = np.full(100, 0.5), np.where(np.arange(100) < 60, good, 1 - good)
    assert murphy_diagram(y, timid, bold)["verdict"] == "crossing"


def test_encompassing_needs_fifteen_blocks():
    w = world(np.random.default_rng(0), n=260, h=20)
    r = encompassing_test(w["y"], w["p1"], w["p2"], h=20)
    assert np.isnan(r["p_value"]) and r["untestable_reason"] == "horizon_too_long"


def test_encompassing_of_a_model_by_itself_never_rejects():
    w = world(np.random.default_rng(0))
    assert encompassing_test(w["y"], w["p1"], w["p1"])["p_value"] == 1.0


@pytest.mark.parametrize("h", HORIZONS)
def test_encompassing_size_and_power_short(h):
    def pvalue(b2):
        def draw(r):
            w, other = world(r, h=h, b2=b2), world(r, h=h, b2=0.3)
            return encompassing_test(w["y"], w["p1"], w["p2"] if b2 else other["p2"], h)["p_value"]
        return draw

    assert rejection_rate(pvalue(0.0), 400, 3) <= 0.09
    assert rejection_rate(pvalue(0.6), 200, 3) >= (0.9 if h == 1 else 0.3)      # mesuré : 1,00 / 0,90 / 0,45 à h = 1 / 5 / 17


@pytest.mark.slow
@pytest.mark.parametrize("h", HORIZONS)
def test_encompassing_size_long(h):
    def null(r):
        w = world(r, h=h)
        noise = world(r, h=h, b2=0.3)["p2"]             # challenger qui bouge autant que le champion mais ne sait rien
        return encompassing_test(w["y"], w["p1"], noise, h)["p_value"]

    assert rejection_rate(null, 3000, 4) <= 0.065
