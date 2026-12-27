"""Durée sous l'eau (`analysis/risk_drawdowns.py`) : formule comparée à la simulation."""
from __future__ import annotations

import math

import numpy as np
import pytest

from patrick.analysis import risk_drawdowns as d


@pytest.mark.parametrize("mu", [-0.0003, 0.0, 0.0005])
def test_time_under_water_matches_simulation(mu):
    days = np.array([60, 250, 750])
    x = np.cumsum(np.random.default_rng(5).normal(mu, 0.01, (20_000, 750)), axis=1)
    target = -math.log1p(-0.10)
    seen = [np.mean(x[:, :t].max(axis=1) < target) for t in days]
    assert d.not_recovered(0.10, days, mu, 0.01) == pytest.approx(seen, abs=0.015)


def test_time_under_water_is_coherent_and_drift_uncertainty_fattens_long_waits():
    p = d.not_recovered(0.2, np.arange(1, 2000, 50), 0.0005, 0.01)
    assert (np.diff(p) <= 1e-12).all() and p[0] > 0.999
    assert d.not_recovered(0.2, 2500, 0.0005, 0.01, n_obs=1000)[0] > d.not_recovered(0.2, 2500, 0.0005, 0.01)[0]
    assert d.not_recovered(0.0, [10, 20], 0.0, 0.01).tolist() == [0.0, 0.0]
    with pytest.raises(ValueError, match="entre 0 et 1"):
        d.not_recovered(1.2, 10, 0, 0.01)
