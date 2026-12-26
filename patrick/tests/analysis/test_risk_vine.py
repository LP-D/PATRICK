"""Copule en vigne (`analysis/risk_vine.py`) : fonctions inverses l'une de l'autre, dépendance retrouvée, VaR couverte."""
from __future__ import annotations

import numpy as np
import pytest
from scipy import stats

from patrick.analysis import risk_vine as v


def _student(n, corr, nu, seed=0):
    return stats.multivariate_t.rvs(np.zeros(len(corr)), corr, nu, size=n, random_state=seed)


CORR = np.array([[1, 0.7, 0.5, 0.2], [0.7, 1, 0.6, 0.3], [0.5, 0.6, 1, 0.4], [0.2, 0.3, 0.4, 1.0]])


def test_h_function_and_its_inverse_cancel():
    u, w = np.random.default_rng(0).random((2, 1000))
    assert v.h_inverse(v.h_function(u, w, -0.6, 3.5), w, -0.6, 3.5) == pytest.approx(u, abs=1e-6)


def test_the_vine_gives_back_dependence_and_joint_crashes():
    z = _student(5000, CORR, 4)
    u = v.simulate_vine(v.fit_vine(z), 40_000)
    assert u.min() > 0 and u.max() < 1 and u.mean(axis=0) == pytest.approx(0.5, abs=0.01)
    assert stats.spearmanr(u).statistic == pytest.approx(stats.spearmanr(z).statistic, abs=0.04)
    r = stats.rankdata(z, axis=0) / 5001
    for i, j in ((0, 1), (0, 3), (2, 3)):
        assert np.mean((u[:, i] < 0.05) & (u[:, j] < 0.05)) == pytest.approx(np.mean((r[:, i] < 0.05) & (r[:, j] < 0.05)), abs=0.007)


def test_both_forecasts_cover_and_only_know_the_past():
    R = _student(3000, CORR, 5, seed=1) * 0.01
    S = np.full((3001, 4), 0.01)
    for vine in (True, False):
        out = v.scenario_forecasts(R, S, np.full(4, 0.25), 0.95, refit=1000, n_draws=4000, vine=vine)
        ok = np.isfinite(out["var"][:-1])
        assert ok.sum() == 2000 and np.mean(R.mean(axis=1)[ok] < -out["var"][:-1][ok]) == pytest.approx(0.05, abs=0.015)
        assert (out["es"][:-1][ok] > out["var"][:-1][ok]).all()


def test_a_short_history_is_refused():
    with pytest.raises(ValueError, match="au moins 500 jours"):
        v.fit_vine(np.zeros((100, 3)))
