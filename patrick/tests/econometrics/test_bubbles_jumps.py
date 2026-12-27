"""VO21, VO22, VO23 : bulles, chocs groupés, cointégration à seuil."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.econometrics import bubbles as B
from patrick.econometrics import threshold_coint as T
from patrick.econometrics.sample_size import SeriesTooShort


# ---------------------------------------------------------------- GSADF
def test_bsadf_matches_direct_regressions():
    import statsmodels.api as sm

    y, w = np.cumsum(np.random.default_rng(0).standard_normal(60)), 20
    out = B.bsadf(y, w)
    for e in (19, 40, 59):
        best = max(sm.OLS(np.diff(y[s:e + 1]), sm.add_constant(y[s:e])).fit().tvalues[1] for s in range(e - w + 2))
        assert out[e] == pytest.approx(best)
    assert np.isnan(out[w - 2])


def test_gaussian_critical_value_is_the_published_one():
    """Table 1 de Phillips, Shi et Yu (2015) : GSADF à 95 %, n = 100, fenêtre 0,19 : environ 2,0."""
    sims = B._simulated(np.zeros(99), 19, 600, "gaussian", 1)
    assert np.quantile(np.nanmax(sims, axis=1), 0.95) == pytest.approx(2.0, abs=0.25)


def _bubble(n=240, start=100, end=140, rho=1.05, seed=0):
    rng = np.random.default_rng(seed)
    y = np.empty(n)
    y[0] = 100.0
    for t in range(1, n):
        y[t] = (rho * y[t - 1] if start <= t < end else y[t - 1]) + rng.standard_normal()
        if t == end:
            y[t] = y[start - 1]
    return pd.Series(y, index=pd.date_range("2000-01-31", periods=n, freq="ME"))


def test_a_bubble_is_found_and_dated():
    s = _bubble()
    res = B.gsadf_test(s, reps=99, method="gaussian")
    assert res["pvalue"] <= 0.02
    longest = max(res["episodes"], key=lambda e: e["length"])
    assert abs(s.index.get_loc(longest["start"]) - 100) <= 12
    assert abs(s.index.get_loc(longest["end"]) - 140) <= 3


def test_no_bubble_and_degenerate_inputs():
    walk = pd.Series(np.cumsum(np.random.default_rng(4).standard_normal(200)), index=pd.date_range("2000-01-31", periods=200, freq="ME"))
    assert B.gsadf_test(walk, reps=99)["pvalue"] > 0.05
    with pytest.raises(SeriesTooShort):
        B.gsadf_test(walk.iloc[:40])
    with pytest.raises(ValueError, match="constantes"):
        B.gsadf_test(pd.Series(np.arange(100.0)))
    with pytest.raises(ValueError, match="trop longue"):
        B.gsadf_test(pd.Series(np.random.default_rng(0).standard_normal(2000)))


# ---------------------------------------------------------------- seuil
def test_threshold_pair_is_recovered():
    d = T.simulate_threshold_pair(3000, 0.04, -0.25, seed=1)
    fit = T.threshold_cointegration(d["a"], d["b"], lags=0, reps=39)
    assert fit["pvalue"] <= 0.05 and fit["coint_pvalue"] < 0.05
    assert fit["speed_outside"] < -0.1 < fit["speed_inside"]
    assert fit["slope"] == pytest.approx(1.0, abs=0.1) and 0.02 < fit["threshold"] < 0.07


def test_linear_pair_has_no_threshold_and_degenerate_inputs():
    d = T.simulate_threshold_pair(1200, 0.0, -0.1, seed=3)
    assert T.threshold_cointegration(d["a"], d["b"], reps=39)["pvalue"] > 0.05
    with pytest.raises(SeriesTooShort):
        T.threshold_cointegration(d["a"].iloc[:100], d["b"])
    with pytest.raises(ValueError, match="positifs"):
        T.threshold_cointegration(d["a"] - 1000, d["b"])
    with pytest.raises(ValueError, match="constante"):
        T.threshold_cointegration(d["a"] * 0 + 1, d["b"])
