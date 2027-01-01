"""Modèles de VaR, test de l'ES et covariances (`analysis/risk_models.py`), jugés sur des séries dont la vérité est connue."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest
from scipy import stats
from test_risk_measures import _garch

from patrick.analysis import risk_models as m
from patrick.tracking.covariance import (
    ewma_covariance,
    ewma_step,
    point_in_time_covariance,
)


def _series(r):
    return pd.Series(r, index=pd.bdate_range("2010-01-01", periods=len(r)))


# ------------------------------------------------------------------------------------------------------------------ QT4
def test_z2_matches_the_critical_value_published_by_acerbi_and_szekely():
    """Tableau de l'article (2014) : pour T = 250 et p = 2,5 %, seuil à 5 % d'environ -0,70 pour une loi normale."""
    p, q = 0.025, stats.norm.ppf(0.025)
    var, es = np.full(250, -q), np.full(250, stats.norm.pdf(q) / p)
    sims = m.z2(np.random.default_rng(0).normal(size=(20_000, 250)), var, es, 1 - p)
    assert sims.mean() == pytest.approx(0, abs=0.01) and np.quantile(sims, 0.05) == pytest.approx(-0.70, abs=0.03)


def test_the_es_test_has_the_right_size_and_sees_an_understated_es():
    rng, p, T = np.random.default_rng(1), 0.05, 500
    q = stats.norm.ppf(p)
    var, es = np.full(T, -q), np.full(T, stats.norm.pdf(q) / p)
    simulated = rng.normal(size=(1000, T))
    size = np.mean([m.es_test(rng.normal(size=T), var, es, simulated, 1 - p)["pvalue"] < 0.05 for _ in range(400)])
    power = np.mean([m.es_test(1.4 * rng.normal(size=T), var, es, simulated, 1 - p)["pvalue"] < 0.05 for _ in range(200)])
    assert 0.02 < size < 0.085 and power > 0.95


# ------------------------------------------------------------------------------------------------------------ IM9, QT3
def test_pinball_is_lowest_at_the_true_quantile():
    r = np.random.default_rng(2).normal(size=100_000)
    grid = np.arange(1.2, 2.11, 0.05)
    best = grid[np.argmin([m.pinball(r, np.full(len(r), v), 0.95).mean() for v in grid])]
    assert best == pytest.approx(1.645, abs=0.06)


def test_garch_volatility_of_a_day_ignores_that_day():
    r, h = _garch(900, 5)
    s = m.garch_vol(_series(r))
    changed = r.copy()
    changed[800:] = 0.2
    other = m.garch_vol(_series(changed))
    assert len(s) == 901 and np.isnan(s[499]) and np.isfinite(s[500:]).all()
    assert np.allclose(s[500:801], other[500:801]) and not np.isclose(s[801], other[801])
    assert np.corrcoef(s[500:900], h[500:])[0, 1] > 0.9
    assert m.garch_vol(_series(r[:400])) is None


def test_the_models_are_judged_on_the_same_days_and_volatility_models_win_when_it_clusters():
    r, _ = _garch(2500, 7)
    out = m.var_models(_series(r))
    assert [x["window"] for x in out["levels"][0]["rows"]] == [250, 250, 1000]
    assert out["garch"] and out["n"] == 1000 and [x["model"] for x in out["levels"][0]["rows"]] == ["hist", "ewma", "garch"]
    hist, ewma, garch = out["levels"][0]["rows"]
    assert garch["gain"] > 0.02 and garch["dm_p"] < 0.05 and garch["loss"] < hist["loss"]
    for row in (ewma, garch):
        assert row["fz"]["gap"] < 0 and row["fz"]["p"] < 0.05                                       # RP3 : VaR et ES jugées ensemble
        assert row["p_kupiec"] > 0.01 and row["es_test"]["pvalue"] > 0.01 and row["es_next"] >= row["var_next"] > 0
    assert hist["fz"] is None and garch["p_dq"] > 0.05 and hist["p_dq"] < garch["p_dq"]              # les dépassements du vrai modèle ne se prévoient pas
    span = out["levels"][0]["range"]                                                                 # RP4
    kept = [x["var_next"] for x in (hist, ewma, garch)]
    assert span["available"] and span["kept"] == 3 and (span["low"], span["high"]) == (min(kept), max(kept))


def test_the_garch_reads_1000_days_only_when_250_are_left_to_judge():
    r, _ = _garch(1750, 9)
    long, short = m.var_models(_series(r)), m.var_models(_series(r[1:]))
    assert long["n"] == 250 and long["levels"][1]["measurable"] and long["levels"][0]["rows"][2]["window"] == 1000
    assert short["garch"] and short["n"] == 999 and [x["window"] for x in short["levels"][0]["rows"]] == [250, 250, 250]
    s = m.garch_vol(_series(r))
    assert s is not None and long["levels"][0]["rows"][2]["var_next"] == m.rm.filtered_var(r, s, 0.95, 1000)["var"][-1]


def test_without_enough_history_the_garch_is_left_out_then_nothing_is_said():
    r, _ = _garch(700, 8)
    out = m.var_models(_series(r))
    assert out["available"] and not out["garch"] and len(out["levels"][0]["rows"]) == 2
    assert m.var_models(_series(r[:300])) == {"available": False, "n": 300, "needed": 380, "window": 250, "garch": False, "levels": []}


# ------------------------------------------------------------------------------------------------------------------ QT6
def test_the_ewma_covariance_is_the_recursion_and_matches_the_scalar_one():
    X = np.random.default_rng(3).normal(size=(2000, 3)) * [0.01, 0.02, 0.005]
    C = np.zeros((3, 3))
    for r in X:
        C = ewma_step(C, r)
    assert np.allclose(ewma_covariance(X), C, rtol=1e-6)


def test_the_ewma_estimator_exists_but_is_not_the_default():
    idx = pd.bdate_range("2020-01-01", periods=300)
    rng = np.random.default_rng(4)
    prices = {s: pd.Series(100 * np.cumprod(1 + rng.normal(0, 0.01, 300)), index=idx) for s in "AB"}
    ewma = point_in_time_covariance(prices, idx[-1], estimator="ewma")
    returns = pd.DataFrame({s: v.pct_change() for s, v in prices.items()}).dropna()
    assert np.allclose(ewma, ewma_covariance(returns.iloc[-252:].to_numpy())) and ewma.attrs["estimator"] == "ewma"
    assert point_in_time_covariance(prices, idx[-1]).attrs["estimator"] == "sample"


def _world(moving: bool, seed: int) -> pd.DataFrame:
    rng, T = np.random.default_rng(seed), 1002
    common, own = rng.normal(size=(T, 1)), rng.normal(size=(T, 4))
    vol = np.where((np.arange(T) // 60) % 2 == 0, 0.006, 0.02) if moving else np.full(T, 0.01)
    r = (math.sqrt(0.4) * common + math.sqrt(0.6) * own) * vol[:, None]
    return pd.DataFrame(r, columns=list("ABCD"), index=pd.bdate_range("2018-01-01", periods=T))


def test_the_comparison_picks_the_right_side_in_two_known_worlds():
    w = dict.fromkeys("ABCD", 0.25)
    moving = m.covariance_models(_world(True, 1), w)
    lw, fast, _ = moving["rows"]
    assert moving["n"] == 750 and fast["qlike"] < lw["qlike"] and fast["dm_qlike"] < 0.05
    assert fast["score"] > lw["score"]                                    # corrélations estimées sur une trentaine de jours : trop bruitées, même ici
    lw, fast, _ = m.covariance_models(_world(False, 1), w)["rows"]
    assert lw["qlike"] < fast["qlike"] and lw["score"] < fast["score"] and lw["dm_qlike"] is None and lw["vol_ratio"] == pytest.approx(1, abs=0.1)
    assert not m.covariance_models(_world(False, 1).iloc[:300], w)["available"]
