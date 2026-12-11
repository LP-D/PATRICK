"""I26 (200 idées, 2026-12-11) : prévision du niveau de volatilité, QLIKE contre la persistance et HAR-RV."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.analysis import vol_forecast


def _garch_close(n=3000, seed=0):
    rng = np.random.default_rng(seed)
    var, r = 1e-4, np.zeros(n)
    for t in range(n):
        r[t] = np.sqrt(var) * rng.standard_normal()
        var = 2e-6 + 0.08 * r[t] ** 2 + 0.9 * var
    return pd.Series(100 * np.exp(np.cumsum(r)), index=pd.bdate_range("2010-01-01", periods=n))


def test_qlike_is_zero_when_the_forecast_is_exact_and_positive_otherwise():
    s = np.array([0.01, 0.02, 0.015])
    assert vol_forecast.qlike(s, s) == pytest.approx(0.0)
    assert vol_forecast.qlike(s, s * 1.5) > 0 and vol_forecast.qlike(s, s / 1.5) > 0


def test_har_beats_persistence_out_of_sample_on_a_garch_series():
    out = vol_forecast.evaluate(_garch_close(), horizon=20, models=("persistence", "har"))
    assert out["ok"] and out["n"] > 1000
    assert out["models"]["har"]["qlike"] < out["models"]["persistence"]["qlike"]
    assert out["models"]["har"]["skill_vs_har"] == pytest.approx(0.0)


def test_the_label_never_sees_the_features_day_and_a_short_series_is_refused():
    close = _garch_close(400)
    data = vol_forecast.frame(close, 5)
    r2 = np.log(close).diff() ** 2
    t = data.index[50]
    pos = close.index.get_loc(t)
    assert data.loc[t, "target"] == pytest.approx(0.5 * np.log(r2.iloc[pos + 1:pos + 6].mean()))
    assert not vol_forecast.evaluate(close, horizon=5)["ok"]
    assert vol_forecast.latest_forecast(_garch_close(1200), 20) > 0
