"""A44 : les filets d'erreur des calculs statistiques n'avalent que les erreurs numériques (ou de base) attendues ; un défaut du code
remonte au lieu de vider une variable, de compter un réajustement raté ou de faire sauter une garde du duel en silence."""
from __future__ import annotations

import sqlite3

import numpy as np
import pandas as pd
import pytest

from patrick.econometrics import forecast_eval
from patrick.features import vol_models
from patrick.pipeline import champion_duel


def _series(n=200):
    rng = np.random.default_rng(0)
    return pd.Series(100 + np.cumsum(rng.normal(0, 1, n)), index=pd.bdate_range("2020-01-01", periods=n))


def test_arima_residual_turns_a_numerical_failure_into_missing(monkeypatch):
    import statsmodels.tsa.arima.model as arima

    def boom(*args, **kwargs):
        raise np.linalg.LinAlgError("singular")
    monkeypatch.setattr(arima, "ARIMA", boom)
    out = vol_models.ar_resid(_series())
    assert out.isna().all()


def test_arima_residual_lets_a_code_defect_through(monkeypatch):
    import statsmodels.tsa.arima.model as arima

    def bug(*args, **kwargs):
        raise TypeError("unexpected keyword")
    monkeypatch.setattr(arima, "ARIMA", bug)
    with pytest.raises(TypeError):
        vol_models.ar_resid(_series())


def test_variance_refit_counts_only_numerical_failures(monkeypatch):
    real = forecast_eval.V._fit_one
    calls = {"n": 0}

    def flaky(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 2:
            raise TypeError("defect")
        return real(*args, **kwargs)
    monkeypatch.setattr(forecast_eval.V, "_fit_one", flaky)
    x = pd.Series(np.random.default_rng(1).normal(0, 1, 400), index=pd.bdate_range("2018-01-01", periods=400))
    with pytest.raises(TypeError):
        forecast_eval.variance_forecasts(x, "garch", "normal", min_train=250, refit_every=50)


def test_worse_than_baseline_guard_only_skips_a_missing_table():
    conn = sqlite3.connect(":memory:")
    assert champion_duel.worse_than_baseline(conn, "r") is None          # base sans la table dm_result

    class Broken:
        def execute(self, *args):
            raise RuntimeError("defect")
    with pytest.raises(RuntimeError):
        champion_duel.worse_than_baseline(Broken(), "r")
