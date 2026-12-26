"""Replis attendus (`analysis/risk_drawdowns.py`) : formules exactes comparées à la simulation et à leurs valeurs connues."""
from __future__ import annotations

import math

import numpy as np
import pytest
from test_risk_measures import _garch

from patrick.analysis import risk_drawdowns as d


def _paths(mu, sigma, n, paths, seed=0):
    return np.expm1(np.random.default_rng(seed).normal(mu, sigma, (paths, n)))


def test_max_drawdown_counts_the_starting_point():
    assert float(d.max_drawdown([0.10, -0.50, 0.20])) == pytest.approx(0.5)
    assert float(d.max_drawdown([-0.10, 0.5])) == pytest.approx(0.1) and float(d.max_drawdown([0.1, 0.1])) == 0.0


# ----------------------------------------------------------------------------------------------------------------- RM17
def test_simulated_drawdown_depends_on_the_volatility_of_the_day():
    r, _ = _garch(3000, 0)
    calm, rough = np.concatenate([r, 0.0005 * np.resize([1, -1], 60)]), np.concatenate([r, 0.03 * np.resize([1, -1], 60)])
    a, b = d.simulate_drawdown(calm), d.simulate_drawdown(rough)
    assert a["vol_today"] < b["vol_today"] and a["quantiles"]["0.5"] < b["quantiles"]["0.5"]
    assert np.isfinite(b["draws"]).all() and b["draws"].max() < 1
    assert d.simulate_drawdown(r[:300]) == {"available": False, "reason": "too_few_days", "n": 300, "needed": 500}


def test_simulated_drawdown_covers_when_returns_are_independent():
    rng = np.random.default_rng(1)
    r = rng.normal(0, 0.01, 4000)
    out = d.simulate_drawdown(r, n_paths=4000)
    truth = d.max_drawdown(_paths(0, 0.01, 252, 4000, seed=2))
    for p in ("0.5", "0.95"):
        assert np.mean(truth <= out["quantiles"][p]) == pytest.approx(float(p), abs=0.05)


# ----------------------------------------------------------------------------------------------------------------- RM18
@pytest.mark.parametrize("mu", [-0.0040, -0.0004, 0.0, 0.0002, 0.0004, 0.0015])
def test_theoretical_tail_matches_simulation(mu):
    sigma, n = 0.01, 750
    log_dd = -np.log1p(-d.max_drawdown(_paths(mu, sigma, n, 20_000, seed=3)))
    for h in np.quantile(log_dd, [0.2, 0.5, 0.9]):
        assert d.max_drawdown_tail(h + 2 * d.DISCRETE * sigma, mu, sigma, n) == pytest.approx(np.mean(log_dd > h), abs=0.015)


def test_expected_drawdown_without_drift_is_the_published_constant():
    assert d.expected_max_drawdown(0.0, 0.01, 1000) == pytest.approx(math.sqrt(math.pi / 2) * 0.01 * math.sqrt(1000), rel=1e-3)
    assert d.expected_max_drawdown(0.0005, 0.01, 1000) < d.expected_max_drawdown(0.0, 0.01, 1000) < d.expected_max_drawdown(-0.0005, 0.01, 1000)


def test_tail_is_continuous_where_the_formula_changes_form():
    s, n = 0.01, 500                                                    # a = mu·h/sigma² = 1
    a, b, c = (d.max_drawdown_tail(0.1, x * s * s / 0.1, s, n) for x in (0.9999, 1.0, 1.0001))
    assert a == pytest.approx(b, abs=1e-3) and c == pytest.approx(b, abs=1e-3)
    assert d.max_drawdown_tail(0.0, 0, s, n) == 1.0
    with pytest.raises(ValueError, match="positives"):
        d.max_drawdown_tail(0.1, 0, 0.0, n)


def test_the_check_flags_a_crash_and_refuses_a_short_history():
    r = np.random.default_rng(4).normal(0.0003, 0.01, 1000)
    normal = d.drawdown_check(r, n_boot=300)
    bad = np.random.default_rng(5).normal(-0.002, 0.01, 500)
    out = d.drawdown_check(bad, r, n_boot=300)
    blind = d.drawdown_check(bad, n_boot=300)
    assert normal["p_theory"] > 0.05 and out["p_theory"] < 0.01 and out["p_blocks"] < 0.02
    assert blind["p_theory"] > 0.05                                    # la dérive lue sur la période jugée excuse le repli
    assert d.drawdown_check(r[:100])["reason"] == "too_few_days" and d.drawdown_check(r, r[:100])["reason"] == "short_reference"


# ----------------------------------------------------------------------------------------------------------------- RM19
@pytest.mark.parametrize("mu", [-0.0003, 0.0, 0.0005])
def test_time_under_water_matches_simulation(mu):
    days = np.array([60, 250, 750])
    x = np.cumsum(np.random.default_rng(5).normal(mu, 0.01, (20_000, 750)), axis=1)
    target = -math.log1p(-0.10)
    seen = [np.mean(x[:, :t].max(axis=1) < target) for t in days]
    assert d.not_recovered(0.10, days, mu, 0.01) == pytest.approx(seen, abs=0.015)


def test_time_under_water_is_coherent_and_drift_uncertainty_fattens_long_waits():
    p = d.not_recovered(0.2, np.arange(1, 2000, 50), 0.0005, 0.01)
    assert (np.diff(p) <= 1e-12).all() and p[0] > 0.999
    assert d.not_recovered(0.2, 2500, 0.0005, 0.01, n_obs=1000)[0] > d.not_recovered(0.2, 2500, 0.0005, 0.01)[0]
    assert d.not_recovered(0.0, [10, 20], 0.0, 0.01).tolist() == [0.0, 0.0]
    with pytest.raises(ValueError, match="entre 0 et 1"):
        d.not_recovered(1.2, 10, 0, 0.01)
