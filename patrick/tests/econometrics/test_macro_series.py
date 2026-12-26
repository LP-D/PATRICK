"""VO17 à VO20 et VO24 : projections locales, VAR bayésien, contagion, causalité variable, facteur d'activité."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.econometrics import activity_factor as A
from patrick.econometrics import large_var as V
from patrick.econometrics import local_projections as L
from patrick.econometrics.sample_size import SeriesTooShort


def _var1(n, a, seed=0, scale=1.0):
    a = np.asarray(a, dtype=float)
    rng = np.random.default_rng(seed)
    y = np.zeros((n, len(a)))
    for t in range(1, n):
        y[t] = a @ y[t - 1] + scale * rng.standard_normal(len(a))
    return pd.DataFrame(y, index=pd.date_range("2000-01-07", periods=n, freq="W-FRI"), columns=[f"v{i}" for i in range(len(a))])


# ---------------------------------------------------------------- VO17
def test_local_projection_recovers_the_true_response():
    """y réagit à x de 0,5 à la date même, puis 0,3 la période d'après ; x est autocorrélé (0,5)."""
    rng, n = np.random.default_rng(0), 4000
    e, x = rng.standard_normal(n), np.zeros(n)
    for t in range(1, n):
        x[t] = 0.5 * x[t - 1] + e[t]
    y = 0.5 * x + 0.3 * np.concatenate([[0.0], x[:-1]]) + 0.5 * rng.standard_normal(n)
    out = L.local_projection(pd.Series(y), pd.Series(x), horizons=3, lags=2)
    level = np.cumsum([0.5 * 0.5 ** h + (0.3 * 0.5 ** (h - 1) if h else 0.0) for h in range(4)])
    assert np.allclose([r["response"] for r in out["rows"]], level, atol=0.08)
    assert out["shock_unit"] == pytest.approx(1.0, abs=0.05) and out["joint_p"] < 1e-6
    with pytest.raises(ValueError, match="constante"):
        L.local_projection(pd.Series(y), pd.Series(np.ones(n)))
    with pytest.raises(SeriesTooShort):
        L.local_projection(pd.Series(y[:60]), pd.Series(x[:60]))


# ---------------------------------------------------------------- VO18
def test_bvar_recovers_coefficients_and_beats_ols_on_a_large_noisy_system():
    a = np.array([[0.5, 0.2], [0.0, 0.3]])
    fit = V.fit_bvar(_var1(3000, a), lags=1)
    assert np.allclose(fit["coefficients"][0], a, atol=0.05)
    noisy = _var1(420, 0.1 * np.eye(8), seed=1)
    f = V.bvar_forecasts(noisy, lags=4, min_train=200, refit_every=50)
    mse = {k: float(((f[k] - f["actual"]) ** 2).to_numpy().mean()) for k in ("bvar", "ols")}
    assert mse["bvar"] < 0.95 * mse["ols"]
    assert V.fit_bvar(noisy, lags=4)["tightness"] <= 0.2


def test_bvar_forecast_is_causal_and_multi_step_sums():
    d = _var1(400, [[0.4, 0.0], [0.2, 0.3]], seed=2)
    f = V.bvar_forecasts(d, lags=1, horizon=4, min_train=300, refit_every=50)
    assert np.allclose(f["actual"].iloc[0], d.iloc[300:304].sum())
    later = d.copy()
    later.iloc[351:] *= 9
    g = V.bvar_forecasts(later, lags=1, horizon=4, min_train=300, refit_every=50)
    pd.testing.assert_frame_equal(f["bvar"].iloc[:52], g["bvar"].iloc[:52])
    with pytest.raises(ValueError, match="constante"):
        V.fit_bvar(d.assign(c=1.0))
    with pytest.raises(ValueError, match="deux séries"):
        V.fit_bvar(d[["v0"]])


# ---------------------------------------------------------------- VO19
def test_generalized_fevd_matches_a_hand_computation():
    a, sigma = np.array([[0.5, 0.2], [0.0, 0.4]]), np.array([[1.0, 0.3], [0.3, 2.0]])
    num, den = np.zeros((2, 2)), np.zeros(2)
    for psi in (np.eye(2), a):
        for i in range(2):
            den[i] += psi[i] @ sigma @ psi[i]
            for j in range(2):
                num[i, j] += (psi[i] @ sigma[:, j]) ** 2 / sigma[j, j]
    expected = num / den[:, None]
    assert np.allclose(V.generalized_fevd(a[None], sigma, 2), expected / expected.sum(axis=1, keepdims=True))


def test_connectedness_direction_and_noise_floor():
    linked = V.connectedness(_var1(1500, [[0.3, 0.0, 0.0], [0.5, 0.3, 0.0], [0.5, 0.0, 0.3]], seed=1), lags=1, window=250, step=50, noise_reps=60)
    assert linked["net"]["v0"] > 5 > linked["net"]["v1"] and linked["total"] > linked["noise_floor"]
    assert (linked["rolling"] > linked["noise_floor"]).mean() > 0.8
    alone = V.connectedness(_var1(1500, 0.3 * np.eye(3), seed=2), lags=1, noise_reps=60)
    assert alone["total"] < 2 and alone["rolling"] is None
    with pytest.raises(ValueError, match="Fenêtre"):
        V.connectedness(_var1(500, 0.3 * np.eye(3)), lags=2, window=20)


# ---------------------------------------------------------------- VO20
def test_evolving_wald_matches_a_direct_regression():
    d = _var1(120, [[0.2, 0.3], [0.0, 0.2]], seed=4)
    y, x = d["v0"].to_numpy(), d["v1"].to_numpy()
    pos, stat = V._evolving_wald(y, x, 1, 60, 10)
    best = -np.inf
    for s in range(119 - 60 + 1):
        if (119 - 9 - 60 - s) % 10 or s > 110 - 60:
            continue
        t, X = y[1:][s:110], np.column_stack([np.ones(119), y[:-1], x[:-1]])[s:110]
        full = np.sum((t - X @ np.linalg.lstsq(X, t, rcond=None)[0]) ** 2)
        short = np.sum((t - X[:, :2] @ np.linalg.lstsq(X[:, :2], t, rcond=None)[0]) ** 2)
        best = max(best, (len(t) - 3) * (short - full) / full)
    assert pos[-1] == 110 and stat[-1] == pytest.approx(best, rel=1e-6)


def test_causality_is_dated_when_it_starts_midway():
    rng, n = np.random.default_rng(5), 600
    x, y = rng.standard_normal(n), np.zeros(n)
    for t in range(1, n):
        y[t] = (0.6 * x[t - 1] if t >= 300 else 0.0) + rng.standard_normal()
    idx = pd.date_range("2010-01-01", periods=n, freq="W-FRI")
    out = V.time_varying_granger(pd.Series(y, index=idx), pd.Series(x, index=idx), lags=1, window=80, step=10, reps=60)
    assert out["pvalue"] < 0.05 and idx[300] <= out["episodes"][-1]["start"] <= idx[420]
    back = V.time_varying_granger(pd.Series(x, index=idx), pd.Series(y, index=idx), lags=1, window=80, step=10, reps=60)
    assert back["pvalue"] > 0.05
    with pytest.raises(ValueError, match="hors limites"):
        V.time_varying_granger(pd.Series(y, index=idx), pd.Series(x, index=idx), window=20)


# ---------------------------------------------------------------- VO24
LOADINGS = np.array([0.5, 0.4, 0.6, 0.3, 0.5])


def test_factor_recovers_loadings_persistence_and_path():
    v, x = A.simulate_panel(600, LOADINGS, 0.8, 0.7, seed=1)
    v = v.mask(np.random.default_rng(0).random(v.shape) < 0.1)
    fit = A.fit_factor(v)
    assert fit["converged"] and fit["phi"] == pytest.approx(0.8, abs=0.06)
    assert np.allclose(fit["loadings"] * fit["sd"], LOADINGS, atol=0.08)
    assert np.corrcoef(fit["factor"], x)[0, 1] > 0.85


def test_filter_matches_a_dense_gaussian_likelihood():
    from scipy.stats import multivariate_normal

    v, _ = A.simulate_panel(12, LOADINGS[:3], 0.6, 0.5, seed=2)
    z = v.to_numpy().copy()
    z[3, 1] = z[11, 0] = np.nan
    load, noise, phi, t = LOADINGS[:3], np.full(3, 0.25), 0.6, np.arange(12)
    state = phi ** np.abs(t[:, None] - t[None, :]) / (1 - phi ** 2)
    cov = np.kron(state, np.outer(load, load)) + 0.25 * np.eye(36)
    ok = np.isfinite(z.ravel())
    dense = multivariate_normal(np.zeros(ok.sum()), cov[np.ix_(ok, ok)]).logpdf(z.ravel()[ok])
    assert float(A._filter(z, load, noise, phi, (0.0, 1 / (1 - phi ** 2)))[4]) == pytest.approx(dense)


def test_nowcast_only_reads_what_is_published_and_uses_it():
    v, x = A.simulate_panel(200, LOADINGS * 2, 0.8, 0.5, seed=3)
    released = pd.DataFrame({c: v.index + pd.Timedelta(days=35 + 3 * i) for i, c in enumerate(v)}, index=v.index)
    days = pd.date_range("2010-01-10", "2011-06-10", freq="17D")
    out = A.nowcast(v, released, days)
    hidden = v.where(released <= days[10], 1e6)
    pd.testing.assert_frame_equal(out.iloc[:11], A.nowcast(hidden, released, days[:11]))
    truth = pd.Series(x, index=v.index.to_period("M")).reindex(days.to_period("M")).to_numpy()
    assert np.corrcoef(out["activity"], truth)[0, 1] > 0.4
    with pytest.raises(ValueError, match="mêmes mois"):
        A.nowcast(v, released.iloc[1:], days)
    with pytest.raises(ValueError, match="3 séries"):
        A.fit_factor(v.iloc[:, :2])
    with pytest.raises(SeriesTooShort):
        A.fit_factor(v.iloc[:40])
