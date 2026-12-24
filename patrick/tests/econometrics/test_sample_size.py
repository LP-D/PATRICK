"""Série trop courte (CO40) : le message dit toujours combien il faut d'observations et combien il y en a."""
from __future__ import annotations

import re

import numpy as np
import pandas as pd
import pytest

from patrick.econometrics import (
    arfima,
    breaks,
    copulas,
    dcc,
    garch_m,
    mean_models,
    multivariate,
    online_breaks,
    regimes,
    serial,
    unitroot,
    variance_models,
)
from patrick.econometrics.sample_size import MINIMUM, SeriesTooShort
from patrick.exploration import dependence, studies, tails
from patrick.webapp.routes import econometrics as routes

ASKED = re.compile(r"minimum (\d+) observations, reçu (\d+)")


def _s(n: int, seed: int = 0) -> pd.Series:
    return pd.Series(np.random.default_rng(seed).normal(0, 0.01, n), index=pd.bdate_range("2020-01-01", periods=n))


def _df(n: int, k: int = 2) -> pd.DataFrame:
    return pd.DataFrame({f"A{i}": _s(n, i) for i in range(k)})


FIXED = {
    "unit_root": unitroot.unit_root_tests, "zivot_andrews": unitroot.zivot_andrews, "variance_ratio": studies.variance_ratio,
    "local_whittle": breaks.local_whittle_d, "gph": mean_models.gph_d, "autocorrelation": studies.memory, "bds": serial.bds_test,
    "arma": mean_models.fit_arma_grid, "arfima": arfima.fit_arfima, "variance": variance_models.fit_variance_model,
    "garch_m": garch_m.fit_garch_m, "har": lambda s: variance_models.fit_har(s ** 2), "regimes": regimes.markov_switching,
    "seasonality": studies.seasonality, "multivariate": lambda s: multivariate.var_analysis(_df(len(s))),
    "dcc": lambda s: dcc.fit_dcc(_df(len(s))), "nonlinear_dependence": lambda s: dependence.dependence_pair(_df(len(s)), "A0", "A1"),
    "copulas": lambda s: copulas.tail_copulas(_df(len(s)), "A0", "A1"), "online_breaks": online_breaks.online_breaks, "tail_index": tails.tail_index,
}


def test_every_announced_minimum_is_tested():
    assert set(FIXED) == set(MINIMUM)


@pytest.mark.parametrize("key", sorted(FIXED))
def test_one_observation_short_names_both_numbers(key):
    n = MINIMUM[key] - 1
    with pytest.raises(SeriesTooShort) as err:
        FIXED[key](_s(n))
    assert ASKED.search(str(err.value)).groups() == (str(MINIMUM[key]), str(n))


CASES = {
    "ruptures": lambda: breaks.bai_perron(_s(9)),
    "fenêtre": lambda: studies.rolling_correlation(_df(40), "A0", "A1", 60),
    "partielle": lambda: studies.partial_correlation(_df(5, 4)),
    "causalité": lambda: studies.granger_matrix(_df(30, 10)),
}


@pytest.mark.parametrize("name", sorted(CASES))
def test_minimum_that_depends_on_a_setting_is_computed(name):
    with pytest.raises(SeriesTooShort, match=ASKED):
        CASES[name]()


@pytest.mark.parametrize(("make", "size"), [(lambda n: studies.granger_matrix(_df(n, 10)), 30), (lambda n: studies.partial_correlation(_df(n, 4)), 5),
                                              (lambda n: breaks.bai_perron(_s(n)), 9)])
def test_computed_minimum_is_the_real_threshold(make, size):
    with pytest.raises(SeriesTooShort) as err:
        make(size)
    make(err.value.minimum)
    with pytest.raises(SeriesTooShort):
        make(err.value.minimum - 1)


def test_forecast_says_how_long_the_series_must_be(monkeypatch):
    s = _s(400)
    monkeypatch.setattr(routes, "loader", lambda symbol, source: 100 * np.exp(s.cumsum()))
    prep = routes.prepare("^GSPC", None, None, "logret")
    with pytest.raises(SeriesTooShort, match=r"minimum 761 observations, reçu 399"):
        routes.run_study("forecast", prep, routes.Params({}), None, None)


def test_diverged_fit_is_said_in_words():
    """Résidus tous nuls (ajustement parti à l'infini) : une phrase, pas « index 1 is out of bounds »."""
    with pytest.raises(ValueError, match="divergé"):
        variance_models.engle_ng(np.zeros(100))
