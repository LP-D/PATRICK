"""ARFIMA(p, d, q) par maximum de vraisemblance exact (`econometrics/arfima.py`).

« Exact » se vérifie par des recoupements indépendants, pas seulement par la simulation :
- autocovariances : formules fermées du bruit fractionnaire et intégration numérique de la densité spectrale ;
- vraisemblance : identique à la densité d'une loi normale multivariée de matrice de Toeplitz complète, et, pour d = 0, à celle de l'ARIMA
  exact de statsmodels (filtre de Kalman) ;
- puis on retrouve d (et l'AR) sur des séries simulées EXACTEMENT (Cholesky de la vraie matrice de covariance)."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest
from scipy import integrate
from scipy.linalg import toeplitz
from scipy.special import gammaln
from scipy import stats
from scipy.stats import multivariate_normal

from patrick.econometrics import arfima as A
from patrick.econometrics import simulate as SIM


def _spectral_acvf(d: float, ar, ma, h: int) -> float:
    """gamma(h) = 2 * integrale_0^pi f(l) cos(h l) dl, f = |1 - e^{-il}|^{-2d} |theta|^2 / |phi|^2 / (2 pi) : la singularité l^{-2d} en 0 est
    traitée par le poids algébrique de QUADPACK (aucune troncature, aucun code partagé avec le module)."""
    def smooth(lam):
        e = np.exp(-1j * lam)
        num = abs(1 + sum(m * e ** (j + 1) for j, m in enumerate(ma))) ** 2
        den = abs(1 - sum(a * e ** (j + 1) for j, a in enumerate(ar))) ** 2
        ratio = (2 * np.sin(lam / 2) / lam) ** (-2 * d) if lam > 0 else 1.0
        return ratio * num / den / (2 * np.pi) * np.cos(h * lam)

    val, _ = integrate.quad(smooth, 0, np.pi, weight="alg", wvar=(-2 * d, 0), limit=400)
    return 2 * val


# ---------------------------------------------------------------- autocovariances
@pytest.mark.parametrize("d", [-0.3, 0.1, 0.45])
def test_fractional_noise_autocovariances_match_the_closed_forms(d):
    g = A.fi_acvf(d, 10)
    assert g[0] == pytest.approx(math.exp(gammaln(1 - 2 * d) - 2 * gammaln(1 - d)), rel=1e-12)
    assert g[1] / g[0] == pytest.approx(d / (1 - d), rel=1e-12)
    # rho(k) = Gamma(k + d) Gamma(1 - d) / (Gamma(k - d + 1) Gamma(d)) (Hosking 1981)
    if d > 0:
        k = 7
        rho = math.exp(gammaln(k + d) + gammaln(1 - d) - gammaln(k - d + 1) - gammaln(d))
        assert g[k] / g[0] == pytest.approx(rho, rel=1e-10)


def test_d_zero_is_white_noise():
    np.testing.assert_allclose(A.fi_acvf(0.0, 5), [1, 0, 0, 0, 0])


@pytest.mark.parametrize("d, ar, ma", [(0.3, (), ()), (0.2, (0.5,), ()), (-0.2, (), (0.4,)), (0.35, (0.3, -0.2), (0.25,))])
def test_arfima_autocovariances_match_the_spectral_integral(d, ar, ma):
    g = A.arfima_acvf(d, ar, ma, 50)
    for h in (0, 1, 5, 20, 49):
        assert g[h] == pytest.approx(_spectral_acvf(d, ar, ma, h), abs=1e-10)


def test_d_must_stay_in_the_stationary_band():
    with pytest.raises(ValueError):
        A.fi_acvf(0.5, 10)


# ---------------------------------------------------------------- vraisemblance exacte
def test_durbin_levinson_equals_the_dense_gaussian_density():
    x = np.random.default_rng(0).standard_normal(250)
    g = A.arfima_acvf(0.3, (0.4,), (0.2,), len(x))
    e, v = A.durbin_levinson(g, x)
    ll = -0.5 * (np.sum(np.log(2 * np.pi * v)) + np.sum(e ** 2 / v))
    assert ll == pytest.approx(multivariate_normal(np.zeros(len(x)), toeplitz(g)).logpdf(x), rel=1e-12)


def test_with_d_zero_the_likelihood_is_the_statsmodels_exact_arima_one():
    from statsmodels.tsa.arima.model import ARIMA

    x = SIM.arma(800, ar=(0.5,), ma=(0.3,), seed=4).to_numpy()
    res = ARIMA(x, order=(1, 0, 1), trend="c").fit()
    c, phi, theta, s2 = (float(v) for v in res.params)
    e, v = A.durbin_levinson(A.arfima_acvf(0.0, (phi,), (theta,), len(x)) * s2, x - c)
    assert -0.5 * (np.sum(np.log(2 * np.pi * v)) + np.sum(e ** 2 / v)) == pytest.approx(res.llf, abs=1e-6)


def test_an_all_zero_ar_part_is_white_noise_not_an_error():
    # Point de départ de l'optimiseur (AR = 0) : np.roots ne renvoie aucune racine ; avant correction, la vraisemblance y valait la pénalité
    # et l'ARMA emboîté restait bloqué au bruit blanc (test de d = 0 faussé).
    np.testing.assert_allclose(A.arfima_acvf(0.2, (0.0,), (), 50), A.fi_acvf(0.2, 50), atol=1e-14)
    y = np.random.default_rng(3).standard_normal(300)
    assert A.profile_loglik(y, 0.0, (0.0,), (0.0,))["loglik"] == pytest.approx(A.profile_loglik(y, 0.0)["loglik"], abs=1e-9)


def test_the_nested_arma_reaches_the_statsmodels_maximum():
    from statsmodels.tsa.arima.model import ARIMA

    x = SIM.arma(1000, ar=(0.6,), ma=(-0.3,), seed=9)
    out = A.fit_arfima(x, p=1, q=1)
    assert out["arma"]["loglik"] == pytest.approx(ARIMA(x.to_numpy(), order=(1, 0, 1), trend="c").fit().llf, abs=1e-3)
    assert out["loglik"] >= out["arma"]["loglik"] - 1e-9


def test_profiled_mean_is_the_gls_mean():
    x = SIM.arfima_exact(300, 0.3, mean=2.0, seed=2).to_numpy()
    out = A.profile_loglik(x, 0.3)
    gi = np.linalg.inv(toeplitz(A.fi_acvf(0.3, len(x))))
    one = np.ones(len(x))
    assert out["mu"] == pytest.approx(float(one @ gi @ x / (one @ gi @ one)), rel=1e-9)


def test_partial_autocorrelation_parametrisation_round_trips_and_stays_stationary():
    rng = np.random.default_rng(1)
    for _ in range(20):
        r = rng.uniform(-0.95, 0.95, 2)
        phi = A._pacf_to_poly(r)
        np.testing.assert_allclose(A._poly_to_pacf(phi), r, atol=1e-12)
        assert np.all(np.abs(np.roots(np.r_[1.0, -phi][::-1])) > 1.0)       # racines du polynôme AR hors du disque unité


# ---------------------------------------------------------------- estimation sur des séries simulées exactement
def test_recovers_d_on_exact_fractional_noise():
    out = A.fit_arfima(SIM.arfima_exact(2000, 0.3, seed=7), p=0, q=0)
    assert out["converged"] is True and out["verdict"] == "long_memory"
    assert abs(out["d"] - 0.3) < 3 * out["d_se"] and out["d_se"] < 0.03
    assert out["lr_d0"]["p"] < 1e-6 and out["delta_bic"] < -10
    assert out["loglik"] >= out["arma"]["loglik"]


def test_recovers_d_and_the_ar_term():
    out = A.fit_arfima(SIM.arfima_exact(1200, 0.25, ar=(0.5,), seed=3), p=1, q=0)
    p = out["params"]
    assert abs(p["d"]["value"] - 0.25) < 3 * p["d"]["se"]
    assert abs(p["ar.L1"]["value"] - 0.5) < 3 * p["ar.L1"]["se"]
    assert out["loglik"] >= out["arma"]["loglik"] - 1e-9


def test_short_memory_ar1_does_not_invent_long_memory():
    # Test à 5 % : environ une graine sur vingt rejette d = 0 à tort (la graine 11 donne
    # d = -0,35 compensé par AR = 0,74, la confusion d/AR classique). Graine fixe hors de ces 5 %.
    out = A.fit_arfima(SIM.arfima_exact(1200, 0.0, ar=(0.4,), seed=5), p=1, q=0)
    assert abs(out["d"]) < 3 * out["d_se"]
    assert out["verdict"] == "short_memory"


def test_mean_and_variance_are_back_in_the_units_of_the_series():
    x = SIM.arfima_exact(600, 0.2, sigma=0.5, mean=3.0, seed=5) * 0.01
    out = A.fit_arfima(x, p=0, q=0)
    assert out["params"]["mean"]["value"] == pytest.approx(0.03, abs=0.01)
    assert out["params"]["sigma2"]["value"] == pytest.approx(0.25e-4, rel=0.15)
    mean = out["params"]["mean"]                                # la p-valeur teste « moyenne = 0 » dans les unités de la série
    assert mean["p"] == pytest.approx(2 * stats.norm.sf(abs(mean["value"] / mean["se"])), rel=1e-9) and mean["p"] < 0.01


def test_long_series_keep_the_most_recent_observations_and_say_so():
    x = SIM.arfima_exact(500, 0.2, seed=8)
    out = A.fit_arfima(x, p=0, q=0, max_n=300)
    assert out["n_obs"] == 300 and out["n_total"] == 500 and out["truncated"] is True
    assert out["end"] == x.index[-1].strftime("%Y-%m-%d") and out["start"] == x.index[200].strftime("%Y-%m-%d")


def test_implied_autocorrelations_are_returned_for_the_chart():
    out = A.fit_arfima(SIM.arfima_exact(800, 0.3, seed=9), p=0, q=0)
    acf = out["acf"]
    assert len(acf["lags"]) == len(acf["sample"]) == len(acf["arfima"]) == len(acf["arma"]) == 100
    assert acf["arfima"][49] > 0.05 and abs(acf["arma"][49]) < 1e-9             # mémoire longue : décroissance lente ; d = 0, p = q = 0 : rien


def test_input_errors_are_explained():
    with pytest.raises(ValueError, match="minimum"):
        A.fit_arfima(pd.Series(np.random.default_rng(0).standard_normal(50)))
    with pytest.raises(ValueError, match="entre 0 et"):
        A.fit_arfima(SIM.arfima_exact(300, 0.1, seed=1), p=3)
    with pytest.raises(ValueError, match="constante"):
        A.fit_arfima(pd.Series(np.ones(300)))
