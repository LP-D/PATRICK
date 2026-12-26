"""VO3, VO4, VO5, VO25 : composantes, régimes, volatilité stochastique et fréquences mixtes."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.econometrics import midas as M
from patrick.econometrics import regime_vol as R
from patrick.econometrics import stochastic_vol as S
from patrick.econometrics.sample_size import SeriesTooShort


def _macro(seed=0, start="2000-01-01", n=400):
    rng = np.random.default_rng(seed)
    x = np.zeros(n)
    for t in range(1, n):
        x[t] = 0.9 * x[t - 1] + np.sqrt(1 - 0.81) * rng.standard_normal()
    return pd.Series(x, index=pd.date_range(start, periods=n, freq="MS") + pd.Timedelta(days=14))


def _daily(n=5000, seed=0):
    rng = np.random.default_rng(seed)
    return pd.Series(rng.standard_normal(n), index=pd.bdate_range("2000-01-03", periods=n))


# ---------------------------------------------------------------- MIDAS
def test_weights_are_flat_at_one_and_lags_exclude_the_date_itself():
    assert np.allclose(M.beta_weights(5, 1.0), 0.2)
    w = M.beta_weights(20, 4.0)
    assert w.sum() == pytest.approx(1.0) and np.all(np.diff(w) < 0)
    s = pd.Series([1.0, 2.0, 3.0, 4.0], index=pd.bdate_range("2024-01-01", periods=4))
    assert M.lag_matrix(s, pd.DatetimeIndex([s.index[3]]), 2).tolist() == [[3.0, 2.0]]
    assert np.isnan(M.lag_matrix(s, pd.DatetimeIndex([s.index[1]]), 2)[0, 1])


def test_midas_recovers_shape_and_slope_and_beats_flat_weights():
    x, rng = _daily(), np.random.default_rng(1)
    dates = pd.date_range("2000-06-01", "2018-12-01", freq="MS")
    y = pd.Series(0.5 + 2.0 * M.lag_matrix(x, dates, 60) @ M.beta_weights(60, 8.0) + 0.3 * rng.standard_normal(len(dates)), index=dates)
    fit = M.fit_midas(y, x, 60)
    assert fit["slope"] == pytest.approx(2.0, abs=0.3) and 5 < fit["w"] < 13 and fit["r2"] > fit["r2_flat"] + 0.1
    f = M.midas_forecasts(y, x, 60)
    mse = ((f[["midas", "flat", "none"]].sub(f["actual"], axis=0)) ** 2).mean()
    assert mse["midas"] < mse["flat"] < mse["none"]
    later = y.copy()
    later.iloc[150:] += 50
    pd.testing.assert_series_equal(f["midas"].iloc[:90], M.midas_forecasts(later, x, 60)["midas"].iloc[:90])


def test_midas_degenerate_inputs():
    x = _daily(3000)
    dates = pd.date_range("2000-06-01", periods=90, freq="MS")
    y = pd.Series(np.arange(90.0), index=dates)
    with pytest.raises(ValueError, match="constante"):
        M.fit_midas(y * 0, x, 20)
    with pytest.raises(ValueError, match="Trop peu"):
        M.fit_midas(y.iloc[:30], x, 20)
    with pytest.raises(ValueError, match="retards"):
        M.fit_midas(y, x.iloc[:5], 20)


# ---------------------------------------------------------------- GARCH-MIDAS
def test_garch_midas_recovers_the_long_run_effect():
    macro = _macro()
    r = R.simulate_garch_midas(5000, macro, 0.0, 0.8, 4.0, 0.08, 0.85, seed=2)
    fit = R.fit_garch_midas(r, macro)
    assert fit["params"]["theta"] == pytest.approx(0.8 * macro.loc["2003":"2024"].std(), abs=0.2)
    assert fit["params"]["alpha"] == pytest.approx(0.08, abs=0.03) and fit["params"]["beta"] == pytest.approx(0.85, abs=0.06)
    assert fit["lr_stat"] > 10


def test_garch_midas_forecast_is_causal_and_refuses_bad_macro():
    macro = _macro()
    r = R.simulate_garch_midas(1300, macro, 0.0, 0.8, 4.0, 0.08, 0.85, seed=3)
    f = R.garch_midas_forecasts(r, macro, 1000, 150)["var"]
    later = r.copy()
    later.iloc[1101:] *= 4
    assert np.allclose(f.iloc[:102], R.garch_midas_forecasts(later, macro, 1000, 150)["var"].iloc[:102])
    with pytest.raises(ValueError, match="macro constante"):
        R.fit_garch_midas(r, macro * 0 + 1)
    with pytest.raises(SeriesTooShort, match="commence trop tard"):
        R.fit_garch_midas(r, macro.loc["2008":])
    with pytest.raises(ValueError, match="Série constante"):
        R.fit_garch_midas(r * 0, macro)


# ---------------------------------------------------------------- MS-GARCH
def test_ms_garch_recovers_two_regimes():
    r, states = R.simulate_ms_garch(4000, (0.02, 0.6), (0.03, 0.1), (0.9, 0.75), (0.99, 0.97), seed=5)
    fit = R.fit_ms_garch(r)
    p = fit["params"]
    assert p["level"][1] > 3 * p["level"][0]
    assert p["stay"][0] == pytest.approx(0.99, abs=0.01) and p["stay"][1] == pytest.approx(0.97, abs=0.03)
    prob = fit["prob_turbulent"].to_numpy()
    assert prob[states == 1].mean() > 0.6 and prob[states == 0].mean() < 0.25


def test_ms_garch_forecast_is_causal_and_degenerate_inputs():
    r, _ = R.simulate_ms_garch(1100, (0.02, 0.6), (0.03, 0.1), (0.9, 0.75), (0.99, 0.97), seed=6)
    f = R.ms_garch_forecasts(r, 900, 100)["var"]
    later = r.copy()
    later.iloc[951:] *= 2
    assert np.allclose(f.iloc[:52], R.ms_garch_forecasts(later, 900, 100)["var"].iloc[:52])
    with pytest.raises(SeriesTooShort):
        R.fit_ms_garch(r.iloc[:300])


# ---------------------------------------------------------------- SV
def test_sv_recovers_its_parameters_and_filters_well():
    r, true = S.simulate_sv(4000, 0.0, 0.97, 0.2, seed=1)
    fit = S.fit_sv(r, refine=40, particles=200, window=2000)
    assert fit["params"]["phi"] == pytest.approx(0.97, abs=0.02) and fit["params"]["eta"] == pytest.approx(0.2, abs=0.07)
    assert np.corrcoef(np.log(fit["variance"]), np.log(true))[0, 1] > 0.65


def test_particle_likelihood_matches_a_grid_integration():
    """Filtre exact sur une grille fine : la vraisemblance particulaire doit s'en approcher."""
    r, _ = S.simulate_sv(300, 0.0, 0.95, 0.3, seed=2)
    y, (mu, phi, eta) = r.to_numpy() * 100, (0.0, 0.95, 0.3)
    grid = np.linspace(-6, 6, 601)
    step = grid[1] - grid[0]
    trans = np.exp(-0.5 * ((grid[:, None] - phi * grid[None, :]) / eta) ** 2) / (eta * np.sqrt(2 * np.pi)) * step
    p = np.exp(-0.5 * grid ** 2 * (1 - phi ** 2) / eta ** 2)
    p, loglik = p / p.sum(), 0.0
    for v in y:
        like = p * np.exp(-0.5 * (grid + v * v / np.exp(grid))) / np.sqrt(2 * np.pi)
        loglik += np.log(like.sum())
        p = trans @ (like / like.sum())
    assert S.particle_filter(y, (mu, phi, eta), S._draws(300, 2000, 0))[0] == pytest.approx(loglik, abs=0.6)


def test_sv_degenerate_inputs():
    idx = pd.bdate_range("2010-01-04", periods=500)
    with pytest.raises(ValueError, match="constante"):
        S.fit_sv(pd.Series(0.0, index=idx))
    with pytest.raises(SeriesTooShort):
        S.fit_sv(pd.Series(0.01, index=idx[:50]))
