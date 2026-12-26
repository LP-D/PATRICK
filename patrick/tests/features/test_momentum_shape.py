"""Momentum de forme (FE1, FE3, FE4, FE5) : valeurs calculées à la main, absence de fuite, profondeur déclarée."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from patrick.features import momentum_shape as M


def _walk(n: int = 700) -> pd.Series:
    steps = np.random.default_rng(3).normal(0, 0.01, n)
    return pd.Series(np.cumsum(steps), index=pd.bdate_range("2020-01-01", periods=n))


@pytest.mark.parametrize("family", list(M.BUILDERS))
def test_aucune_fuite_et_profondeur_declaree(family):
    x = _walk()
    full = M.BUILDERS[family](x)
    for t in (550, 640, 699):
        past = M.BUILDERS[family](x.iloc[:t + 1])
        window = M.BUILDERS[family](x.iloc[t + 1 - M.WINDOWS[family]:t + 1])
        for name, series in full.items():
            assert np.isfinite(series.iloc[t])
            assert past[name].iloc[-1] == pytest.approx(series.iloc[t], abs=1e-9)
            assert window[name].iloc[-1] == pytest.approx(series.iloc[t], abs=1e-9)


def test_plus_haut_connu():
    x = pd.Series(0.0, index=range(252))
    x.iloc[200] = 0.5
    got = M.high_52w(x)
    assert got["high52_gap"].iloc[-1] == pytest.approx(-0.5)
    assert got["high52_age"].iloc[-1] == pytest.approx(51 / 251)


def test_petits_pas_contre_un_saut():
    steady = pd.Series(np.arange(64) * 0.01)
    r = np.full(64, -0.001)
    r[30] = 1.0
    jump = pd.Series(np.cumsum(r))
    assert M.information_continuity(steady)["infodisc_63d"].iloc[-1] == pytest.approx(-1.0)
    assert M.information_continuity(jump)["infodisc_63d"].iloc[-1] == pytest.approx(61 / 63)


def test_acceleration_connue():
    r = np.r_[0.0, np.zeros(21), np.full(21, 0.01)]
    sd = np.std(r[1:], ddof=1) * math.sqrt(42)
    assert M.acceleration(pd.Series(np.cumsum(r)))["momaccel_21d"].iloc[-1] == pytest.approx(0.21 / sd)


def test_max_effect_connu():
    r = np.r_[0.0, np.arange(1, 22) / 1000]
    got = M.max_effect(pd.Series(np.cumsum(r)))
    assert got["max1_21d"].iloc[-1] == pytest.approx(0.021)
    assert got["max5_21d"].iloc[-1] == pytest.approx(0.019)
