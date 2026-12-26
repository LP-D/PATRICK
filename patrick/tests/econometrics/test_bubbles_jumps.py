"""VO21, VO22, VO23 : bulles, chocs groupés, cointégration à seuil."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.econometrics import bubbles as B
from patrick.econometrics import hawkes as H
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


# ---------------------------------------------------------------- Hawkes
def test_hawkes_recovers_its_parameters_and_rejects_no_memory():
    fit = H.fit_hawkes(H.simulate_hawkes(12000, 0.03, 0.5, 0.2, seed=1), reps=19)
    assert fit["branching"] == pytest.approx(0.5, abs=0.12) and fit["decay"] == pytest.approx(0.2, abs=0.08)
    assert fit["pvalue"] == 0.05
    calm = H.fit_hawkes(H.simulate_hawkes(3000, 0.05, 0.0, 0.2, seed=2), reps=39)
    assert calm["pvalue"] > 0.05


def test_hawkes_intensity_and_forecasts_only_read_the_past():
    e = H.simulate_hawkes(2000, 0.03, 0.5, 0.2, seed=3)
    lam = H.intensity(e.to_numpy(float), 0.03, 0.5, 0.2)
    first = int(np.flatnonzero(e)[0])
    assert np.allclose(lam[:first + 1], 0.03) and lam[first + 1] == pytest.approx(0.03 + 0.5 * (1 - np.exp(-0.2)))
    f = H.hawkes_forecasts(e, 1000, 500)
    later = e.copy()
    later.iloc[1101:] = (np.arange(899) % 3 == 0).astype(int)
    assert np.allclose(f["hawkes"].iloc[:102], H.hawkes_forecasts(later, 1000, 500)["hawkes"].iloc[:102])


def test_shock_threshold_uses_previous_days_only():
    r = pd.Series(np.random.default_rng(0).standard_normal(1500), index=pd.bdate_range("2010-01-04", periods=1500))
    e = H.shock_days(r, rate=0.05, window=500)
    assert len(e) == 1000 and e.mean() == pytest.approx(0.05, abs=0.02)
    r2 = r.copy()
    r2.iloc[1000:] *= 10
    assert (H.shock_days(r2).iloc[:500] == e.iloc[:500]).all()
    with pytest.raises(ValueError, match="15 chocs"):
        H.fit_hawkes(pd.Series(np.zeros(500)))
    with pytest.raises(ValueError, match="0 et de 1"):
        H.fit_hawkes(r)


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
