"""QT48 : copules à queue de Student et de Clayton, contre des tirages dont les paramètres sont connus et contre statsmodels."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from patrick.econometrics import copulas as C
from patrick.econometrics.sample_size import SeriesTooShort


def _frame(values) -> pd.DataFrame:
    return pd.DataFrame(values, columns=["A", "B"], index=pd.bdate_range("2012-01-02", periods=len(values)))


def _student(n, rho, nu, seed):
    rng = np.random.default_rng(seed)
    z = rng.standard_normal((n, 2))
    z[:, 1] = rho * z[:, 0] + math.sqrt(1 - rho * rho) * z[:, 1]
    return z / np.sqrt(rng.chisquare(nu, n) / nu)[:, None]


def _clayton(n, theta, seed):
    a, w = np.random.default_rng(seed).uniform(size=(2, n))
    return np.c_[a, (a ** -theta * (w ** (-theta / (1 + theta)) - 1) + 1) ** (-1 / theta)]


def _by(res):
    return {r["family"]: r for r in res["rows"]}


def test_the_log_densities_are_those_of_statsmodels():
    from statsmodels.distributions.copula.api import (
        ClaytonCopula,
        GaussianCopula,
        StudentTCopula,
    )

    u = np.random.default_rng(1).uniform(0.01, 0.99, (200, 2))
    assert C.clayton_loglik(u[:, 0], u[:, 1], 1.7) == pytest.approx(ClaytonCopula(1.7).logpdf(u).sum(), rel=1e-9)
    assert C.gaussian_loglik(u[:, 0], u[:, 1], 0.4) == pytest.approx(GaussianCopula(0.4).logpdf(u).sum(), rel=1e-9)
    assert C.student_loglik(u[:, 0], u[:, 1], 0.4, 5) == pytest.approx(StudentTCopula(corr=0.4, df=5).logpdf(u).sum(), rel=1e-9)


def test_the_tail_limits_match_published_values():
    # McNeil, Frey et Embrechts (2015), table 7.1. `StudentTCopula.dependence_tail` de statsmodels donne autre chose : il lui manque les
    # parenthèses autour de 1 + ρ ; le test suivant départage par simulation.
    assert C.student_tail(0.5, 4) == pytest.approx(0.25, abs=0.005)
    assert C.student_tail(0.0, 4) == pytest.approx(0.08, abs=0.005)
    assert C.clayton_tail(1.0) == pytest.approx(0.5)


@pytest.mark.parametrize("family, params, sample", [
    ("student", {"rho": 0.4, "nu": 5.0}, lambda: _student(1_000_000, 0.4, 5, 0)),
    ("clayton", {"theta": 2.0}, lambda: _clayton(1_000_000, 2.0, 0)),
    ("gaussian", {"rho": 0.6}, lambda: _student(1_000_000, 0.6, 1e9, 0)),
])
def test_the_joint_tail_of_a_fitted_copula_is_the_simulated_frequency(family, params, sample):
    x = sample()
    q = 0.02
    low = x[:, 0] <= np.quantile(x[:, 0], q)
    seen = (x[low, 1] <= np.quantile(x[:, 1], q)).mean()
    assert C._joint_tail_model(family, params, q) == pytest.approx(seen, abs=0.015)


def test_a_student_link_is_recognised_and_its_parameters_recovered():
    res = C.tail_copulas(_frame(_student(3000, 0.5, 4, 3)), "A", "B")
    fit = _by(res)["student"]
    assert res["verdict"] == "student"
    assert fit["params"]["rho"] == pytest.approx(0.5, abs=0.06)
    assert fit["params"]["nu"] == pytest.approx(4, abs=1.5)
    assert fit["lower_tail"] == fit["upper_tail"] == pytest.approx(0.25, abs=0.06)


def test_a_clayton_link_is_recognised_and_only_ties_the_falls():
    res = C.tail_copulas(_frame(_clayton(3000, 2.0, 4)), "A", "B")
    fit = _by(res)["clayton"]
    assert res["verdict"] == "clayton"
    assert fit["params"]["theta"] == pytest.approx(2.0, abs=0.25)
    assert (fit["lower_tail"], fit["upper_tail"]) == (pytest.approx(2 ** -0.5, abs=0.03), 0.0)
    assert res["observed_lower"] > 2 * res["observed_upper"]


def test_gaussian_and_independent_series_get_no_tail_link():
    assert C.tail_copulas(_frame(_student(2500, 0.6, 1e9, 5)), "A", "B")["verdict"] == "gaussian"
    assert C.tail_copulas(_frame(np.random.default_rng(6).standard_normal((2500, 2))), "A", "B")["verdict"] == "no_link"


def test_only_ranks_matter_and_a_negative_link_has_no_clayton():
    base = _student(1500, 0.5, 4, 7)
    a, b = C.tail_copulas(_frame(base), "A", "B"), C.tail_copulas(_frame(np.c_[np.sinh(base[:, 0]), 5 + 2 * base[:, 1]]), "A", "B")
    assert a["rows"] == b["rows"]
    neg = _by(C.tail_copulas(_frame(np.c_[base[:, 0], -base[:, 1]]), "A", "B"))["clayton"]
    assert neg["bic"] is None and neg["not_applicable"] == "negative_link"


def test_short_constant_or_identical_inputs_are_refused():
    x = _student(300, 0.5, 4, 8)
    with pytest.raises(SeriesTooShort):
        C.tail_copulas(_frame(x[:100]), "A", "B")
    with pytest.raises(ValueError, match="constante"):
        C.tail_copulas(_frame(np.c_[x[:, 0], np.ones(300)]), "A", "B")
    with pytest.raises(ValueError, match="différents"):
        C.tail_copulas(_frame(x), "A", "A")
