"""Covariances et découpages du risque (`analysis/risk_covariance.py`), jugés contre une covariance vraie connue."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest
from sklearn.covariance import LedoitWolf
from test_risk_measures import _garch

from patrick.analysis import risk_covariance as c


def _frame(X, names=None):
    return pd.DataFrame(X, columns=list(names) if names else [f"x{j}" for j in range(X.shape[1])], index=pd.bdate_range("2010-01-01", periods=len(X)))


# ----------------------------------------------------------------------------------------------------------------- RM11
def test_factor_var_covers_and_splits_the_known_shares():
    f, _ = _garch(6000, 0)
    own = np.random.default_rng(1).normal(0, 0.5 * f.std(), 6000)
    out = c.factor_var(1.0 * f + own, f, 0.95)
    y, v = f + own, out["var"][:-1]
    ok = np.isfinite(v)
    assert np.mean(y[ok] < -v[ok]) == pytest.approx(0.05, abs=0.01) and out["beta"][0] == pytest.approx(1, abs=0.1)
    assert np.nanmean(out["common"]) == pytest.approx(0.76, abs=0.08)                    # 1 / (1 + 0,25) = 0,8, abaissé par les jours calmes
    assert c.factor_var(y[:600], f[:600])["needed"] == 780
    with pytest.raises(ValueError, match="sans trou"):
        c.factor_var(np.append(y[:-1], np.nan), f)


# ----------------------------------------------------------------------------------------------------------------- RM20
def test_pure_noise_is_flattened_and_a_common_factor_is_kept():
    rng = np.random.default_rng(2)
    noise = c.denoised_correlation(_frame(rng.normal(size=(1000, 50))))
    assert noise.attrs["kept"] <= 1 and np.abs(noise.to_numpy() - np.eye(50)).max() < 0.12
    X = rng.normal(size=(500, 50)) + rng.normal(size=(500, 1))
    true = np.full((50, 50), 0.5) + 0.5 * np.eye(50)
    clean = c.denoised_correlation(_frame(X))
    raw = np.corrcoef(X.T)
    assert clean.attrs["kept"] == 1 and np.linalg.norm(clean.to_numpy() - true) < 0.8 * np.linalg.norm(raw - true)
    assert np.diag(clean) == pytest.approx(1) and np.linalg.eigvalsh(clean.to_numpy())[0] > 0
    with pytest.raises(ValueError, match="plus de jours"):
        c.denoised_correlation(_frame(X[:40]))


# ----------------------------------------------------------------------------------------------------------------- RM21
def test_nonlinear_shrinkage_beats_the_linear_one_on_spread_eigenvalues():
    rng, N, T = np.random.default_rng(3), 60, 180
    true = np.repeat([1.0, 3.0, 10.0], [12, 24, 24])                                     # exemple de Ledoit et Wolf
    gain = []
    for _ in range(20):
        X = rng.normal(size=(T, N)) * np.sqrt(true)
        err = [np.linalg.norm(S - np.diag(true)) for S in (c.nonlinear_shrinkage(X), LedoitWolf().fit(X).covariance_, np.cov(X.T))]
        gain.append(err)
    nl, lin, raw = np.mean(gain, axis=0)
    assert nl < lin < raw
    with pytest.raises(ValueError, match="plus de jours"):
        c.nonlinear_shrinkage(X[:50])


# ----------------------------------------------------------------------------------------------------------------- RM22
def test_a_market_that_closes_early_gets_its_true_correlation_back():
    rng = np.random.default_rng(4)
    half = rng.normal(size=(20_001, 2)) * 0.01                                           # nouvelles du matin et du soir, communes
    morning, evening = half[:, 0], half[:, 1]
    early = morning[1:] + evening[:-1] + rng.normal(0, 0.005, 20_000)                    # ferme à midi : le soir y paraît le lendemain
    late = morning[1:] + evening[1:] + rng.normal(0, 0.005, 20_000)
    df = _frame(np.column_stack([early, late]), ["tokyo", "newyork"])
    true = 2 / 2.25
    fixed = c.synchronized_covariance(df)
    sd = np.sqrt(np.diag(fixed))
    assert df.corr().iloc[0, 1] == pytest.approx(true / 2, abs=0.02) and fixed.iloc[0, 1] / sd.prod() == pytest.approx(true, abs=0.03)
    assert np.diag(fixed) == pytest.approx(np.var(df.to_numpy(), axis=0))
    with pytest.raises(ValueError, match="60 jours"):
        c.synchronized_covariance(df.iloc[:40])


def test_an_invalid_matrix_is_repaired():
    bad = np.array([[1, 0.9, -0.9], [0.9, 1, 0.9], [-0.9, 0.9, 1.0]])
    good = c.nearest_psd(bad)
    assert np.linalg.eigvalsh(good)[0] >= 0 and np.diag(good) == pytest.approx(1) and c.nearest_psd(np.eye(3)) is not None


# ----------------------------------------------------------------------------------------------------------------- RM23
def test_currency_share_is_exact_for_independent_moves():
    rng = np.random.default_rng(5)
    local = _frame(rng.normal(0, 0.01, (50_000, 2)), ["US", "FR"])
    fx = _frame(rng.normal(0, 0.006, (50_000, 1)), ["USD"])
    out = c.currency_risk(local, fx, {"US": "USD", "FR": "EUR"}, {"US": 0.5, "FR": 0.5})
    assert out["share"] == pytest.approx(0.09 / (0.09 + 0.5), abs=0.01) and out["rows"][0]["exposure"] == 0.5
    assert out["vol_hedged"] == pytest.approx(out["vol_local"]) and out["vol"] > out["vol_local"]
    assert c.currency_risk(local.iloc[:20], fx, {"US": "USD", "FR": "EUR"}, {"US": 0.5, "FR": 0.5})["reason"] == "too_few_days"


def test_a_currency_that_offsets_the_assets_has_a_negative_share():
    x = np.random.default_rng(6).normal(0, 0.01, 5000)
    out = c.currency_risk(_frame(x[:, None], ["US"]), _frame(-0.4 * x[:, None], ["USD"]), {"US": "USD"}, {"US": 1.0})
    assert out["share"] < 0 and out["vol_hedged"] > out["vol"]


# ----------------------------------------------------------------------------------------------------------------- RM24
def test_lines_that_are_one_bet_are_grouped():
    rng = np.random.default_rng(7)
    a, b = rng.normal(size=(2, 2000, 1))
    X = np.hstack([a + 0.4 * rng.normal(size=(2000, 4)), b + 0.4 * rng.normal(size=(2000, 1))]) * 0.01
    df = _frame(X, "pqrst")
    out = c.exposure_groups(df.cov(), dict.fromkeys("pqrst", 0.2))
    assert out["n_groups"] == 2 and out["groups"][0]["symbols"] == list("pqrs") and out["groups"][0]["risk_share"] > 0.9
    assert sum(g["risk_share"] for g in out["groups"]) == pytest.approx(1) and 1 < out["effective"] < 1.3
    alone = c.exposure_groups(pd.DataFrame(np.eye(4), index=list("abcd"), columns=list("abcd")), dict.fromkeys("abcd", 0.25))
    assert alone["n_groups"] == 4 and alone["effective"] == pytest.approx(4)
    with pytest.raises(ValueError, match="deux lignes"):
        c.exposure_groups(pd.DataFrame([[1.0]], index=["a"], columns=["a"]), {"a": 1.0})


def test_nothing_here_needs_a_long_history_silently():
    assert math.isclose(c.marchenko_pastur_edge(100, 400), 2.25)
