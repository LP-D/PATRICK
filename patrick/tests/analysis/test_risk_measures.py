"""Mesures de `analysis/risk_measures.py`, chacune jugée contre une formule connue ou une simulation dont la réponse est connue."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest
from scipy import stats

from patrick.analysis import portfolio_risk as pr
from patrick.analysis import risk_measures as rm


# ------------------------------------------------------------------------------------------------------------------ AM9
def _coverage(level: float, days: int, n_sim=300, n=300) -> tuple[float, float]:
    """Part des intervalles à 95 % qui contiennent la vraie VaR et la vraie ES, pour des rendements de Student à 5 degrés de liberté."""
    p = 1 - level
    q = stats.t.ppf(p, 5)
    var, es = -q, stats.t.pdf(q, 5) / p * (5 + q * q) / 4
    rng = np.random.default_rng(12)
    hits = np.zeros(2)
    for i in range(n_sim):
        ci = rm.var_es_intervals(rng.standard_t(5, days), level, n=n, seed=i)
        hits += [ci["var"]["lo"] <= var <= ci["var"]["hi"], ci["es"]["lo"] <= es <= ci["es"]["hi"]]
    return tuple(hits / n_sim)


def test_the_interval_covers_the_true_var_about_as_often_as_announced():
    var, es = _coverage(0.95, 504)
    assert var > 0.90 and es > 0.83


def test_no_interval_when_the_tail_holds_too_few_days():
    r = np.random.default_rng(0).normal(0, 0.01, 504)
    assert rm.var_es_intervals(r, 0.99)["var"] is None and rm.var_es_intervals(r, 0.99)["tail"] == 5.0
    ci = rm.var_es_intervals(r, 0.95)
    v = pr.var_es(r, 0.95)
    assert ci["var"]["lo"] < v["hist"] < ci["var"]["hi"] and ci["es"]["lo"] < v["es_hist"] < ci["es"]["hi"]


# ------------------------------------------------------------------------------------------------------------------ QT5
def test_es_contributions_add_up_to_the_es_and_match_the_gaussian_formula():
    cov = np.array([[1.0, 0.3, 0.0], [0.3, 4.0, -0.5], [0.0, -0.5, 0.25]]) * 1e-4
    w = np.array([0.5, 0.2, 0.3])
    r = pd.DataFrame(np.random.default_rng(3).multivariate_normal(np.zeros(3), cov, 200_000), columns=list("ABC"))
    out = rm.es_contributions(r, dict(zip("ABC", w, strict=True)))
    assert sum(v["es"] for v in out.values()) == pytest.approx(pr.var_es(r.to_numpy() @ w, 0.95)["es_hist"], rel=1e-9)
    euler = w * (cov @ w) / (w @ cov @ w)                                       # rendements gaussiens centrés : mêmes parts que la volatilité
    assert [out[c]["es_share"] for c in "ABC"] == pytest.approx(euler, abs=0.01)


def test_a_line_that_only_falls_in_crashes_weighs_more_in_the_es_than_in_the_volatility():
    rng = np.random.default_rng(4)
    r = pd.DataFrame({"steady": rng.normal(0, 0.01, 4000), "crash": np.where(rng.random(4000) < 0.03, -0.05, 0.0015)})
    w = {"steady": 0.5, "crash": 0.5}
    vol = {c["symbol"]: c["share"] for c in pr.risk_contributions(w, r.cov())}
    assert rm.es_contributions(r, w)["crash"]["es_share"] > vol["crash"] + 0.1


# ------------------------------------------------------------------------------------------------------------------ QT7
def _equicorrelated(n: int, rho: float) -> np.ndarray:
    return np.full((n, n), rho) + (1 - rho) * np.eye(n)


def test_effective_bets_on_cases_with_a_known_answer():
    w = np.full(5, 0.2)
    free = rm.effective_bets(w, np.eye(5))
    assert free["entropy"] == pytest.approx(5) and free["diversification"] == pytest.approx(5)
    same = rm.effective_bets(w, _equicorrelated(5, 1.0))
    assert same["entropy"] == pytest.approx(1) and same["diversification"] == pytest.approx(1)
    half = rm.effective_bets(w, _equicorrelated(5, 0.5))["diversification"]
    assert half == pytest.approx(5 / (1 + 4 * 0.5))                              # N / (1 + (N - 1)·ρ)
    p = np.array([0.8, 0.2])                                                     # deux composantes indépendantes à 80 % et 20 % de la variance
    assert rm.effective_bets(np.sqrt(p), np.eye(2))["entropy"] == pytest.approx(math.exp(-(p * np.log(p)).sum()))


def test_the_entropy_jumps_at_the_slightest_correlation_and_the_ratio_does_not():
    a, b = rm.effective_bets([0.5, 0.5], np.eye(2)), rm.effective_bets([0.5, 0.5], _equicorrelated(2, 0.01))
    assert (a["entropy"], b["entropy"]) == pytest.approx((2, 1)) and b["diversification"] == pytest.approx(2 / 1.01)


# ------------------------------------------------------------------------------------------------------------------ IM9
def _garch(n: int, seed: int, a=0.09, b=0.90, dof=6) -> tuple[np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    z = rng.standard_t(dof, n) / math.sqrt(dof / (dof - 2))
    h, r = np.empty(n), np.empty(n)
    h[0] = 1e-4
    for t in range(n):
        r[t] = math.sqrt(h[t]) * z[t]
        if t + 1 < n:
            h[t + 1] = 1e-4 * (1 - a - b) + a * r[t] ** 2 + b * h[t]
    return r, np.sqrt(h)


def test_ewma_volatility_is_the_recursion_and_only_knows_the_past():
    r, _ = _garch(400, 1)
    s = rm.ewma_vol(r)
    assert len(s) == 401 and np.isnan(s[29]) and s[30] == pytest.approx(math.sqrt(np.mean(r[:30] ** 2)))
    assert s[31] ** 2 == pytest.approx(0.94 * s[30] ** 2 + 0.06 * r[30] ** 2)
    changed = r.copy()
    changed[200:] = 0.5
    assert np.array_equal(rm.ewma_vol(changed)[:201], s[:201], equal_nan=True)


def test_filtered_var_follows_the_volatility_of_the_day_and_never_reads_it_ahead():
    r, _ = _garch(1500, 2)
    f = rm.filtered_var(r, rm.ewma_vol(r))
    changed = r.copy()
    changed[900:] *= 5
    g = rm.filtered_var(changed, rm.ewma_vol(changed))
    assert np.array_equal(f["var"][:901], g["var"][:901], equal_nan=True) and (f["es"][300:] >= f["var"][300:]).all()
    flat = rm.filtered_var(r, np.ones(len(r) + 1))["var"][:-1]                   # volatilité constante : on retrouve la VaR historique simple
    assert np.allclose(flat, pr.rolling_var(r), equal_nan=True)


def test_filtered_var_is_closer_to_the_true_var_when_volatility_clusters():
    r, h = _garch(6000, 3)
    true = -stats.t.ppf(0.05, 6) / math.sqrt(6 / 4) * h
    filtered, plain = rm.filtered_var(r, rm.ewma_vol(r))["var"][:-1], pr.rolling_var(r)
    ok = np.isfinite(filtered) & np.isfinite(plain)
    err = lambda v: float(np.mean(np.abs(v[ok] / true[ok] - 1)))
    assert err(filtered) < 0.5 * err(plain)
    assert np.mean(r[ok] < -filtered[ok]) == pytest.approx(0.05, abs=0.01)


# ------------------------------------------------------------------------------------------------------------------ AF8
def test_a_constant_correlation_looks_the_same_in_both_regimes():
    cov = _equicorrelated(3, 0.4) * 1e-4
    gaps, covered = [], []
    for seed in range(20):
        r = pd.DataFrame(np.random.default_rng(seed).multivariate_normal(np.zeros(3), cov, 1500), columns=list("ABC"), index=pd.bdate_range("2015-01-01", periods=1500))
        out = rm.correlation_regimes(r, {"A": 0.4, "B": 0.3, "C": 0.3})
        gaps.append(out["stressed"]["mean"] - out["calm"]["mean"])
        covered.append(out["gap_ci"]["lo"] <= 0 <= out["gap_ci"]["hi"])
    assert np.mean(covered) >= 0.85
    assert abs(np.mean(gaps)) < 0.02                                            # trier sur les pires journées donnerait un écart net
    assert out["stressed"]["n"] == pytest.approx(294, abs=2) and out["calm"]["n"] == pytest.approx(735, abs=2)


def test_a_correlation_that_rises_with_volatility_is_seen():
    rng = np.random.default_rng(6)
    wild = (np.arange(1600) // 200) % 4 == 3
    common, own = rng.normal(size=1600), rng.normal(size=(1600, 2))
    rho = np.where(wild, 0.9, 0.2)[:, None]
    r = (np.sqrt(rho) * common[:, None] + np.sqrt(1 - rho) * own) * np.where(wild, 0.03, 0.008)[:, None]
    out = rm.correlation_regimes(pd.DataFrame(r, columns=["A", "B"], index=pd.bdate_range("2015-01-01", periods=1600)), {"A": 0.5, "B": 0.5})
    assert out["stressed"]["mean"] > 0.8 and out["calm"]["mean"] < 0.35 and out["stressed"]["vol"] > 2 * out["calm"]["vol"] and out["gap_ci"]["lo"] > 0.3


def test_short_histories_give_no_regime():
    r = pd.DataFrame(np.random.default_rng(0).normal(size=(200, 2)), columns=["A", "B"], index=pd.bdate_range("2020-01-01", periods=200))
    assert rm.correlation_regimes(r, {"A": 0.5, "B": 0.5}) == {"available": False, "n": 170, "needed": 300}
