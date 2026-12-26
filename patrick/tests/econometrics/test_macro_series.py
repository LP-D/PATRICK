"""VO17, VO19 et VO20 : projections locales, contagion, causalité variable dans le temps."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.econometrics import local_projections as L
from patrick.econometrics import spillovers as V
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
