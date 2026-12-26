"""Scénarios (`analysis/risk_scenarios.py`) sur des lois normales ou à facteurs dont la réponse est connue."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest
from scipy import stats

from patrick.analysis import risk_scenarios as s


def _frame(X, names):
    return pd.DataFrame(X, columns=list(names), index=pd.bdate_range("2010-01-01", periods=len(X)))


COV = pd.DataFrame([[4.0, 1.2, 0.6], [1.2, 1.0, 0.1], [0.6, 0.1, 2.0]], index=list("abc"), columns=list("abc")) * 1e-4


# ------------------------------------------------------------------------------------------------------------------ RM9
def test_quantile_line_leaves_the_right_share_below_and_finds_the_slope():
    rng = np.random.default_rng(0)
    x = rng.normal(size=20_000)
    a, b = s.quantile_line(x, 1.0 + 0.5 * x + rng.normal(size=20_000), 0.05)
    assert b == pytest.approx(0.5, abs=0.04) and a == pytest.approx(1 - 1.645, abs=0.04)
    import statsmodels.api as sm
    y = 0.3 * x[:800] + rng.standard_t(4, 800)
    ref = sm.QuantReg(y, sm.add_constant(x[:800])).fit(q=0.05, p_tol=1e-10, max_iter=5000).params
    assert s.quantile_line(x[:800], y, 0.05) == pytest.approx(tuple(ref), abs=1e-3)


def test_covar_matches_the_normal_formula_and_refuses_a_short_history():
    X = np.random.default_rng(1).multivariate_normal(np.zeros(3), COV, 20_000)
    out = s.covar(_frame(X, "abc"), {"a": 1 / 3, "b": 1 / 3, "c": 1 / 3})
    w = np.full(3, 1 / 3)
    vp = float(w @ COV.to_numpy() @ w)
    for row in out["rows"]:
        j = "abc".index(row["symbol"])
        cov, sd = float(COV.to_numpy()[j] @ w), math.sqrt(COV.iloc[j, j])
        slope = cov / sd ** 2
        assert row["delta"] == pytest.approx(slope * 1.645 * sd, rel=0.08)
        assert row["covar"] == pytest.approx(1.645 * (slope * sd + math.sqrt(vp - slope * cov)), rel=0.06)
    assert out["rows"][0]["symbol"] == "a" and s.covar(_frame(X[:500], "abc"), dict.fromkeys("abc", 1.0))["needed"] == 1000


# ----------------------------------------------------------------------------------------------------------------- RM10
def test_marginal_losses_follow_the_betas_and_add_up():
    rng = np.random.default_rng(2)
    m = rng.normal(0, 0.012, 6000)
    X = _frame(np.column_stack([0.5 * m, 1.5 * m]) + rng.normal(0, 0.003, (6000, 2)), "ab")
    out = s.marginal_losses(X, {"a": 0.6, "b": 0.4}, pd.Series(m, index=X.index))
    by = {r["symbol"]: r for r in out["rows"]}
    assert out["n"] == (m <= -0.02).sum() and by["b"]["loss"] / by["a"]["loss"] == pytest.approx(3, rel=0.06)
    assert by["a"]["lo"] < 0.5 * out["market_loss"] < by["a"]["hi"]
    assert sum(r["contribution"] for r in out["rows"]) == pytest.approx(out["portfolio"]["loss"]) and sum(r["share"] for r in out["rows"]) == pytest.approx(1)
    few = s.marginal_losses(X.iloc[:60], {"a": 0.6, "b": 0.4}, pd.Series(m, index=X.index))
    assert few["reason"] == "too_few_crash_days" and few["needed"] == 10


# ----------------------------------------------------------------------------------------------------------------- RM13
def test_conditional_scenario_is_the_regression_of_the_rest_on_the_shock():
    out = s.conditional_scenario(COV, {"a": -0.04}, {"b": 0.5, "c": 0.5})
    assert out["moves"]["a"] == pytest.approx(-0.04) and out["moves"]["b"] == pytest.approx(-0.04 * 1.2 / 4) and out["distance"] == pytest.approx(2)
    X = np.random.default_rng(3).multivariate_normal(np.zeros(3), COV, 400_000)
    near = X[np.abs(X[:, 0] + 0.04) < 0.001][:, 1:] @ [0.5, 0.5]
    assert out["portfolio"] == pytest.approx(near.mean(), abs=4 * near.std() / math.sqrt(len(near))) and out["sd"] == pytest.approx(near.std(), rel=0.03)
    both = s.conditional_scenario(COV, {"a": -0.04, "b": 0.02}, {"c": 1.0})
    assert both["moves"]["b"] == pytest.approx(0.02) and sum(both["contributions"].values()) == pytest.approx(both["portfolio"])


def test_conditional_scenario_refuses_an_unknown_or_redundant_shock():
    with pytest.raises(ValueError, match="Absents"):
        s.conditional_scenario(COV, {"z": 1.0}, {"b": 1.0})
    twin = pd.DataFrame(np.ones((2, 2)), index=list("ab"), columns=list("ab"))
    with pytest.raises(ValueError, match="presque identiques"):
        s.conditional_scenario(twin, {"a": 1.0, "b": 2.0}, {"a": 1.0})


# ----------------------------------------------------------------------------------------------------------------- RM14
def test_reverse_stress_reaches_the_loss_with_the_smallest_shock():
    w = {"a": 0.5, "b": 0.3, "c": 0.2}
    out = s.reverse_stress(COV, w, 0.20)
    x = np.array([next(r["move"] for r in out["rows"] if r["symbol"] == k) for k in "abc"])
    wv, inv = np.array(list(w.values())), np.linalg.inv(COV.to_numpy())
    assert wv @ x == pytest.approx(-0.20) and math.sqrt(x @ inv @ x) == pytest.approx(out["distance"])
    rng = np.random.default_rng(4)
    for y in rng.normal(size=(500, 3)):
        y = y * (-0.20 / (wv @ y))
        assert y @ inv @ y >= x @ inv @ x - 1e-9


def test_reverse_stress_probability_matches_known_tails():
    one = pd.DataFrame([[1e-4]], index=["a"], columns=["a"])
    assert s.reverse_stress(one, {"a": 1.0}, 0.02)["probability"] == pytest.approx(stats.norm.sf(2))
    fat = s.reverse_stress(one, {"a": 1.0}, 0.05, dof=4)["probability"]
    draws = np.random.default_rng(5).standard_t(4, 2_000_000) / math.sqrt(2) * 0.01
    assert fat == pytest.approx(np.mean(draws < -0.05), rel=0.05) and fat > 1000 * s.reverse_stress(one, {"a": 1.0}, 0.05)["probability"]
    with pytest.raises(ValueError, match="sans risque"):
        s.reverse_stress(one, {"a": 0.0}, 0.2)
    assert s.reverse_stress(one, {"a": 0.1}, 0.2)["impossible"]


# ----------------------------------------------------------------------------------------------------------------- RM15
def test_a_crisis_is_transposed_with_an_interval_that_covers():
    rng, inside = np.random.default_rng(6), []
    for _ in range(300):
        F = rng.normal(0, 0.02, (260, 2))
        crisis = rng.normal([-0.02, 0.005], 0.02, (20, 2))
        beta = np.array([1.2, -0.4])
        y = F @ beta + rng.normal(0, 0.015, 260)
        true = np.prod(1 + crisis @ beta + rng.normal(0, 0.015, 20)) - 1
        f = _frame(F, "mr")
        out = s.transpose_crisis(pd.Series(y, index=f.index), f, _frame(crisis, "mr"))
        inside.append(out["lo"] <= true <= out["hi"])
    assert 0.85 < np.mean(inside) < 0.95 and out["betas"]["m"] == pytest.approx(1.2, abs=0.2)
    assert s.transpose_crisis(pd.Series(y[:50], index=f.index[:50]), f, f)["reason"] == "short_history"


# ----------------------------------------------------------------------------------------------------------------- RM16
def test_entropy_pooling_gives_the_exponential_tilt_of_a_normal_law():
    x = np.random.default_rng(7).normal(size=200_000)
    out = s.entropy_pooling(x, 0.5)                                       # N(0,1) penchée vers la moyenne 0,5 : N(0,5, 1), entropie relative 0,125
    m = float(out["p"] @ x)
    assert m == pytest.approx(0.5, abs=1e-8) and float(out["p"] @ (x - m) ** 2) == pytest.approx(1, abs=0.02) and out["kl"] == pytest.approx(0.125, abs=0.003)
    same = s.entropy_pooling(x, x.mean())
    assert same["kl"] == pytest.approx(0, abs=1e-12) and same["effective"] == pytest.approx(len(x))


def test_entropy_pooling_respects_several_views_and_refuses_the_impossible():
    x = np.random.default_rng(8).normal(size=(5000, 2))
    V = np.column_stack([x[:, 0], x[:, 0] * x[:, 1]])
    p = s.entropy_pooling(V, [0.2, 0.4])["p"]
    assert p @ V == pytest.approx([0.2, 0.4], abs=1e-7) and p.sum() == pytest.approx(1) and (p >= 0).all()
    with pytest.raises(ValueError, match="hors de portée"):
        s.entropy_pooling(x[:, 0], 50.0)


def test_weighted_var_and_the_pooled_var_follow_the_volatility():
    r = np.random.default_rng(9).normal(0, 0.01, 3000)
    v, e = s.weighted_var_es(r, np.full(3000, 1 / 3000))
    assert v == pytest.approx(0.01645, rel=0.06) and e == pytest.approx(0.02063, rel=0.06)
    sigma = np.full(1011, 0.01)
    sigma[-1] = 0.015
    out = s.pooled_var(r[:1010], sigma)
    assert out["var"][-1] / out["var"][-2] == pytest.approx(1.5, abs=0.12) and np.isnan(out["var"][:1000]).all()
