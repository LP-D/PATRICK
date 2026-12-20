"""GARCH-M écrit à la main (`econometrics/garch_m.py`) : avec lambda = 0, il doit redonner exactement le GARCH d'`arch` (vraisemblance,
paramètres, erreurs-types robustes) ; avec une prime simulée, il doit la retrouver et le test du rapport de vraisemblance doit la voir."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from arch import arch_model

from patrick.econometrics import garch_m as G
from patrick.econometrics import simulate as SIM


@pytest.fixture(scope="module")
def garch_data():
    return SIM.garch11(2000, 0.05, 0.08, 0.90, seed=11)


def _restricted(r: pd.Series, asym: bool, dist: str):
    y = r.to_numpy()
    return y, G.backcast(y - y.mean())


# ---------------------------------------------------------------- recoupement avec arch (lambda = 0)
@pytest.mark.parametrize("asym, dist", [(False, "normal"), (False, "t"), (True, "normal")])
def test_likelihood_with_lambda_zero_is_the_arch_likelihood(garch_data, asym, dist):
    am = arch_model(garch_data, mean="Constant", vol="GARCH", p=1, o=int(asym), q=1, dist=dist, rescale=False).fit(disp="off")
    y, bc = _restricted(garch_data, asym, dist)
    ll = float(np.sum(G.filter_garch_m(am.params.to_numpy(), y, "vol", asym, dist, bc, with_lambda=False)[0]))
    assert ll == pytest.approx(am.loglikelihood, abs=1e-8)


def test_estimates_and_robust_errors_with_lambda_zero_are_those_of_arch(garch_data):
    am = arch_model(garch_data, mean="Constant", vol="GARCH", p=1, q=1, dist="normal", rescale=False).fit(disp="off")
    y, bc = _restricted(garch_data, False, "normal")
    fit = G._optimise(y, np.array([0.0, 0.05, 0.05, 0.9]), "vol", False, "normal", bc, with_lambda=False)
    np.testing.assert_allclose(fit["theta"], am.params.to_numpy(), atol=2e-3)
    assert -fit["nll"] * len(y) == pytest.approx(am.loglikelihood, abs=1e-4)
    _, rse = G._robust_se(fit["theta"], y, "vol", False, "normal", bc, with_lambda=False)
    np.testing.assert_allclose(rse, am.std_err.to_numpy(), rtol=0.03)


# ---------------------------------------------------------------- prime de risque simulée
@pytest.mark.parametrize("risk, lam", [("vol", 0.3), ("var", 0.15), ("logvar", 0.2)])
def test_recovers_the_simulated_risk_premium(risk, lam):
    df = SIM.garch_m(4000, -0.1, lam, 0.05, 0.08, 0.90, risk=risk, seed=3)
    out = G.fit_garch_m(df["r"] / 100, risk=risk)
    p = out["params"]["lambda"]
    assert out["converged"] is True
    assert abs(p["value"] - lam) < 3 * p["se"]
    assert out["verdict"] == "premium_positive" and out["lr_lambda0"]["p"] < 0.01
    assert out["params"]["beta[1]"]["value"] == pytest.approx(0.90, abs=0.04)
    assert out["loglik"] >= out["restricted"]["loglik"]


def test_no_premium_is_found_when_there_is_none():
    df = SIM.garch_m(3000, 0.05, 0.0, 0.05, 0.08, 0.90, risk="vol", seed=21)
    out = G.fit_garch_m(df["r"] / 100, risk="vol", dist="t")
    assert abs(out["lambda"]) < 3 * out["params"]["lambda"]["se"]
    assert out["verdict"] == "no_premium" and out["delta_bic"] > -2


def test_asymmetric_version_estimates_gamma():
    df = SIM.garch_m(4000, 0.0, 0.2, 0.05, 0.03, 0.88, risk="vol", gamma=0.12, seed=4)
    out = G.fit_garch_m(df["r"] / 100, risk="vol", asym=True)
    assert out["model"] == "gjr_m"
    g = out["params"]["gamma[1]"]
    assert abs(g["value"] - 0.12) < 3 * g["se"]


def test_series_returned_for_the_charts_are_annualised_and_aligned():
    df = SIM.garch_m(1000, 0.0, 0.2, 0.05, 0.08, 0.90, risk="vol", seed=5)
    out = G.fit_garch_m(df["r"] / 100, risk="vol", periods_per_year=252)
    vol, prem = np.array(out["conditional_vol"]["values"]), np.array(out["premium"]["values"])
    assert len(vol) == len(prem) == len(out["conditional_vol"]["dates"]) == 1000
    # la volatilité filtrée suit la vraie (même ordre de grandeur, très corrélée)
    true = np.sqrt(df["sigma2"].to_numpy()) * np.sqrt(252)
    assert np.corrcoef(vol, true)[0, 1] > 0.9
    assert out["premium_mean_annual"] == pytest.approx(float(np.mean(prem)), rel=1e-9)
    assert set(out["diagnostics"]) >= {"ljung_box_p", "ljung_box_squared_p", "arch_lm_p", "jarque_bera_p", "qq"}


def test_input_errors_are_explained():
    with pytest.raises(ValueError, match="terme de risque"):
        G.fit_garch_m(pd.Series(np.zeros(300)), risk="beta")
    with pytest.raises(ValueError, match="loi"):
        G.fit_garch_m(pd.Series(np.zeros(300)), dist="ged")
    with pytest.raises(ValueError, match="minimum"):
        G.fit_garch_m(pd.Series(np.random.default_rng(0).standard_normal(100) / 100))
