"""VaR et ES par valeurs extrêmes, CAViaR, score conjoint et expectiles (`analysis/risk_tails.py`), sur des lois à quantiles connus."""
from __future__ import annotations

import math

import numpy as np
import pytest
from scipy import stats
from test_risk_measures import _garch

from patrick.analysis import risk_backtests as b
from patrick.analysis import risk_measures as rm
from patrick.analysis import risk_tails as t


# ------------------------------------------------------------------------------------------------------------------ RM1
@pytest.mark.parametrize("xi", [-0.2, 0.0, 0.3])
def test_pareto_fit_recovers_the_known_shape_and_agrees_with_maximum_likelihood(xi):
    x = stats.genpareto.rvs(xi, scale=2.0, size=(300, 400), random_state=0)
    got_xi, got_beta = t.gpd_fit(x)
    assert got_xi.mean() == pytest.approx(xi, abs=0.03) and got_beta.mean() == pytest.approx(2.0, abs=0.06)
    ml = stats.genpareto.fit(x[0], floc=0)
    assert got_xi[0] == pytest.approx(ml[0], abs=0.05) and got_beta[0] == pytest.approx(ml[2], rel=0.05)


def test_extreme_value_var_and_es_match_a_student_law():
    x = -stats.t.rvs(4, size=200_000, random_state=1)
    out = t.evt_var_es(x, 0.99, threshold=0.05)
    q = stats.t.ppf(0.99, 4)
    es = stats.t.pdf(q, 4) / 0.01 * (4 + q * q) / 3
    assert out["var"] == pytest.approx(q, rel=0.03) and out["es"] == pytest.approx(es, rel=0.05) and out["xi"] == pytest.approx(0.25, abs=0.06)


def test_extreme_value_forecasts_cover_and_never_see_the_day_they_judge():
    r, s = _garch(9000, 2)
    sig = np.append(s, s[-1])
    fc = t.evt_forecasts(r, sig, 0.99)
    ok = np.isfinite(fc["var"][:-1])
    assert ok.sum() == 8000 and np.mean(r[ok] < -fc["var"][:-1][ok]) == pytest.approx(0.01, abs=0.0035)
    changed = r.copy()
    changed[5000] = -0.5
    again = t.evt_forecasts(changed, sig, 0.99)
    assert np.array_equal(again["var"][:5001], fc["var"][:5001], equal_nan=True) and again["es"][5001] > fc["es"][5001]


def test_too_few_losses_are_refused_with_the_number_needed():
    with pytest.raises(ValueError, match="300 jours"):
        t.evt_var_es(np.random.default_rng(0).normal(size=200))
    with pytest.raises(ValueError, match="probabilité"):
        t.evt_var_es(np.random.default_rng(0).normal(size=5000), 0.90, 0.10)
    with pytest.raises(ValueError, match="au moins 30"):
        t.gpd_fit(np.ones(10))


# ------------------------------------------------------------------------------------------------------------------ RM2
def test_the_pareto_test_has_its_size_and_rejects_another_law():
    x = stats.genpareto.rvs(0.2, size=(400, 100), random_state=3)
    assert 0.025 < np.mean([t.gpd_pvalue(v) < 0.05 for v in x]) < 0.08
    bumpy = np.abs(np.random.default_rng(4).normal(3, 0.5, size=(50, 100)))
    assert np.mean([t.gpd_pvalue(v) < 0.05 for v in bumpy]) > 0.95


def test_the_scan_keeps_the_lowest_threshold_when_the_tail_is_pareto_and_moves_up_when_the_body_is_not():
    rng = np.random.default_rng(5)
    pure = [t.threshold_scan(stats.genpareto.rvs(0.2, size=2000, random_state=rng))["rejected"] for _ in range(40)]
    assert np.mean(np.array(pure) == 0) > 0.8
    n = 4000                                                  # 10 % de queue de Pareto posée sur un corps loin d'elle
    mixed = np.where(rng.random(n) < 0.10, 3.0 + stats.genpareto.rvs(0.2, size=n, random_state=rng), rng.normal(2.7, 0.05, n))
    out = t.threshold_scan(mixed)
    assert out["rejected"] >= 3 and (out["share"] is None or out["share"] <= 0.125)
    with pytest.raises(ValueError, match="600 jours"):
        t.threshold_scan(rng.normal(size=500))


# ------------------------------------------------------------------------------------------------------------------ RM3
def test_caviar_recovers_the_quantile_of_a_process_it_describes():
    rng = np.random.default_rng(6)
    n, q = 6000, 1.645
    r, v = np.empty(n), np.empty(n)
    v[0] = 0.016
    for i in range(n):
        r[i] = v[i] / q * rng.normal()
        if i + 1 < n:
            v[i + 1] = 0.0006 + 0.85 * v[i] + 0.20 * abs(r[i])
    fit = t.caviar_fit(r, 0.95)
    path = t.caviar_path(r, fit["params"], start=fit["start"])[:-1]
    assert np.corrcoef(path[200:], v[200:])[0, 1] > 0.97 and np.mean(path / v) == pytest.approx(1, abs=0.05)
    assert fit["params"][1] == pytest.approx(0.85, abs=0.07) and np.mean(r < -path) == pytest.approx(0.05, abs=0.003)


def test_caviar_out_of_sample_covers_and_only_knows_the_past():
    r, _ = _garch(3000, 7)
    fc = t.caviar_forecasts(r, 0.95, "asymmetric", min_train=1000, refit=500)
    ok = np.isfinite(fc["var"][:-1])
    assert ok.sum() == 2000 and np.mean(r[ok] < -fc["var"][:-1][ok]) == pytest.approx(0.05, abs=0.015) and (fc["es"][:-1][ok] >= fc["var"][:-1][ok]).all()
    changed = r.copy()
    changed[2200:] *= 3
    assert np.array_equal(t.caviar_forecasts(changed, 0.95, "asymmetric", 1000, 500)["var"][:2201], fc["var"][:2201], equal_nan=True)
    with pytest.raises(ValueError, match="il en faut 1000"):
        t.caviar_fit(r[:900], 0.99)


# ------------------------------------------------------------------------------------------------------------------ RM4
@pytest.mark.parametrize("model", t.FZ_MODELS)
def test_the_joint_model_covers_out_of_sample_and_beats_a_constant_risk(model):
    r, _ = _garch(4000, 8)
    fc = t.fz_forecasts(r, 0.95, model, min_train=2000, refit=2000)
    at = np.arange(2000, 4000)
    hits = r[at] < -fc["var"][at]
    assert hits.mean() == pytest.approx(0.05, abs=0.02)
    flat = np.full(len(at), -np.quantile(r[:2000], 0.05))
    out = b.compare_fz(r[at], (fc["var"][at], fc["es"][at]), (flat, flat * 1.35), 0.95)
    assert out["gap"] < 0
    with pytest.raises(ValueError, match="il en faut 1000"):
        t.fz_fit(r[:700], 0.99, model)


# ------------------------------------------------------------------------------------------------------------------ RM8
def test_expectile_solves_its_equation_and_matches_the_normal_table():
    x = np.random.default_rng(9).normal(size=2_000_000)
    for level, tau in t.NORMAL_TAU.items():
        assert float(t.expectile(x, tau)) == pytest.approx(stats.norm.ppf(1 - level), abs=0.02)
        z = stats.norm.ppf(1 - level)                         # τ·E[(X - z)⁺] = (1 - τ)·E[(z - X)⁺], valeurs exactes
        below = z * stats.norm.cdf(z) + stats.norm.pdf(z)
        assert tau == pytest.approx(below / (2 * below - z), rel=1e-3)
    assert float(t.expectile([1.0, 2.0, 6.0], 0.5)) == pytest.approx(3.0)


def test_expectile_is_elicited_by_its_loss_and_is_subadditive():
    rng = np.random.default_rng(10)
    x, y = rng.standard_t(4, 50_000), rng.standard_t(3, 50_000)
    tau = 0.01
    e = -float(t.expectile(x, tau))
    assert t.expectile_loss(x, e, tau).mean() < min(t.expectile_loss(x, e * 1.05, tau).mean(), t.expectile_loss(x, e * 0.95, tau).mean())
    assert -t.expectile(x + y, tau) <= -t.expectile(x, tau) - t.expectile(y, tau)


def test_filtered_expectile_follows_the_volatility_of_the_day():
    r, s = _garch(3000, 11)
    out = t.filtered_expectile(r, np.append(s, s[-1]))
    ok = np.isfinite(out[:-1])
    assert ok.sum() == 2750 and np.corrcoef(out[:-1][ok], s[ok])[0, 1] > 0.8 and math.isfinite(out[-1])
    assert np.isnan(t.filtered_expectile(r[:100], rm.ewma_vol(r[:100]))).all()
