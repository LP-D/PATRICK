"""Sharpe déflaté (Phase 2.3) — patrick.validation.dsr."""
from __future__ import annotations

import numpy as np
import pytest

from patrick.validation.dsr import deflated_sharpe_ratio, expected_max_sharpe


def test_deflated_sharpe_penalizes_more_trials():
    """Le même Sharpe observé doit être jugé moins significatif (p-value plus
    grande) quand il a été choisi parmi plus d'essais — c'est tout le point du
    DSR : corriger le biais de sélection."""
    rng = np.random.default_rng(0)
    returns = rng.normal(0.001, 0.01, 500)  # petit Sharpe positif, bruité

    few = deflated_sharpe_ratio(returns, n_trials=1)
    many = deflated_sharpe_ratio(returns, n_trials=1000)

    assert few["sr"] == many["sr"]  # même série -> même Sharpe brut
    assert many["p_value"] > few["p_value"]
    assert many["dsr"] < few["dsr"]


def test_deflated_sharpe_strong_signal_survives_many_trials():
    """Un Sharpe annualisé très élevé et stable doit rester significatif même
    après correction pour un grand nombre d'essais — sinon la métrique serait
    inutilisable en pratique."""
    rng = np.random.default_rng(1)
    returns = rng.normal(0.01, 0.01, 500)  # Sharpe journalier ~1, très fort
    out = deflated_sharpe_ratio(returns, n_trials=200)
    assert out["p_value"] < 0.01


def test_deflated_sharpe_too_few_observations_returns_nan():
    out = deflated_sharpe_ratio(np.array([0.01, -0.02, 0.03]), n_trials=10)
    assert np.isnan(out["dsr"])
    assert np.isnan(out["p_value"])
    assert out["n_obs"] == 3


def test_expected_max_sharpe_increases_with_n_trials():
    sr_std = 0.1
    e1 = expected_max_sharpe(1, sr_std)
    e100 = expected_max_sharpe(100, sr_std)
    e10000 = expected_max_sharpe(10000, sr_std)
    assert e1 <= e100 < e10000


def test_expected_max_sharpe_zero_for_single_trial():
    assert expected_max_sharpe(1, 0.2) == 0.0


# --- Valeurs exactes (survivants de mutation, 2026-11-02) : références recalculées ici à partir de la formule du papier -----------

def _returns(n: int = 400, seed: int = 0, mu: float = 0.0008, sd: float = 0.01) -> np.ndarray:
    return np.random.default_rng(seed).standard_t(6, n) * sd + mu


def _reference_dsr(r: np.ndarray, n_trials: int, benchmark_sr: float | None = None) -> dict:
    from scipy import stats

    n = len(r)
    sr = r.mean() / r.std(ddof=1)
    skew, kurt = stats.skew(r), stats.kurtosis(r, fisher=False)
    se = np.sqrt((1 - skew * sr + (kurt - 1) / 4 * sr ** 2) / (n - 1))
    g = 0.5772156649015329
    emax = 0.0 if n_trials <= 1 else se * ((1 - g) * stats.norm.ppf(1 - 1 / n_trials) + g * stats.norm.ppf(1 - 1 / (n_trials * np.e)))
    sr0 = emax if benchmark_sr is None else benchmark_sr
    return {"sr": sr, "skew": skew, "kurt": kurt, "se": se, "sr0": sr0, "dsr": stats.norm.cdf((sr - sr0) / se)}


def test_dsr_matches_the_closed_form_of_the_paper():
    r = _returns()
    ref = _reference_dsr(r, 50)
    out = deflated_sharpe_ratio(r, 50)
    assert out["sr"] == pytest.approx(ref["sr"], abs=5e-5)
    assert out["skew"] == pytest.approx(ref["skew"], abs=5e-5) and out["kurtosis"] == pytest.approx(ref["kurt"], abs=5e-5)
    assert out["benchmark_sr"] == pytest.approx(ref["sr0"], abs=5e-7)
    assert out["dsr"] == pytest.approx(ref["dsr"], abs=5e-5)
    assert out["p_value"] == pytest.approx(1 - ref["dsr"], abs=5e-6)
    assert out["n_obs"] == 400 and out["n_trials"] == 50


def test_dsr_annualises_the_sharpe_with_the_given_periods():
    r = _returns(seed=1)
    daily, monthly = deflated_sharpe_ratio(r, 5), deflated_sharpe_ratio(r, 5, periods_per_year=12)
    assert daily["sr_annualized"] == pytest.approx(daily["sr"] * np.sqrt(252), abs=2e-3)
    assert monthly["sr_annualized"] == pytest.approx(monthly["sr"] * np.sqrt(12), abs=1e-3)


def test_dsr_one_trial_or_a_zero_benchmark_is_the_probabilistic_sharpe_ratio():
    r = _returns(seed=2)
    ref = _reference_dsr(r, 1)
    assert deflated_sharpe_ratio(r, 1)["benchmark_sr"] == 0.0
    assert deflated_sharpe_ratio(r, 1)["dsr"] == pytest.approx(ref["dsr"], abs=5e-5)
    assert deflated_sharpe_ratio(r, 100, benchmark_sr=0.0)["dsr"] == pytest.approx(ref["dsr"], abs=5e-5)
    assert deflated_sharpe_ratio(r, 100, benchmark_sr=0.05)["benchmark_sr"] == 0.05
    assert deflated_sharpe_ratio(r, 0)["benchmark_sr"] == 0.0           # n_trials < 1 compte pour un essai


def test_dsr_needs_exactly_twenty_observations_and_ignores_nans():
    r = _returns(n=20, seed=3)
    assert np.isfinite(deflated_sharpe_ratio(r, 3)["dsr"])
    short = deflated_sharpe_ratio(r[:19], 3)
    assert np.isnan(short["dsr"]) and short["n_obs"] == 19 and short["n_trials"] == 3
    padded = np.concatenate([r, [np.nan, np.nan]])
    out = deflated_sharpe_ratio(padded, 3)
    assert out["n_obs"] == 20 and out["dsr"] == deflated_sharpe_ratio(r, 3)["dsr"]


def test_sharpe_standard_error_reduces_to_one_over_root_n_minus_one_under_normality():
    from patrick.validation.dsr import _sharpe_std_error

    assert _sharpe_std_error(101, 0.0, 3.0, 0.0) == pytest.approx(0.1)
    assert _sharpe_std_error(101, 0.0, 3.0, 0.2) == pytest.approx(np.sqrt((1 + 0.5 * 0.04) / 100))
    assert _sharpe_std_error(101, -0.5, 5.0, 0.2) == pytest.approx(np.sqrt((1 + 0.1 + 1.0 * 0.04) / 100))
    assert _sharpe_std_error(1, 0.0, 3.0, 0.0) == 1.0                    # n - 1 plancher à 1
    assert _sharpe_std_error(50, 10.0, 1.0, 1.0) == 0.0                  # variance négative ramenée à 0


def test_expected_max_sharpe_known_values_and_scaling():
    from scipy import stats

    from patrick.validation.dsr import expected_max_sharpe

    g = 0.5772156649015329
    assert expected_max_sharpe(2, 1.0) == pytest.approx(g * stats.norm.ppf(1 - 1 / (2 * np.e)))
    assert expected_max_sharpe(10, 1.0) == pytest.approx(
        (1 - g) * stats.norm.ppf(0.9) + g * stats.norm.ppf(1 - 1 / (10 * np.e)))
    assert expected_max_sharpe(10, 2.5) == pytest.approx(2.5 * expected_max_sharpe(10, 1.0))
    assert expected_max_sharpe(10, 0.0) == 0.0 and expected_max_sharpe(1, 1.0) == 0.0


# --- Survivants de mutation (2026-12-04) ---------------------------------------------------------------------------------

def test_dsr_default_annualisation_is_252_periods():
    r = _returns(n=120, seed=31)
    out = deflated_sharpe_ratio(r, 3)
    assert out["sr_annualized"] == round(float(np.mean(r) / np.std(r, ddof=1)) * np.sqrt(252), 4)
    assert out["sr_annualized"] == deflated_sharpe_ratio(r, 3, periods_per_year=252)["sr_annualized"]


def test_dsr_missing_values_in_a_plain_list_are_dropped():
    r = _returns(n=40, seed=32)
    with_none = [*r.tolist(), None, None]
    out = deflated_sharpe_ratio(with_none, 3)
    assert out["n_obs"] == 40 and out["dsr"] == deflated_sharpe_ratio(r, 3)["dsr"]


@pytest.mark.filterwarnings("ignore:Precision loss occurred:RuntimeWarning")
def test_dsr_constant_returns_have_a_zero_sharpe_not_an_infinite_one():
    out = deflated_sharpe_ratio(np.full(30, 0.5), 3)
    assert out["sr"] == 0.0 and out["sr_annualized"] == 0.0 and out["n_obs"] == 30


def test_dsr_zero_standard_error_gives_no_verdict(monkeypatch):
    """Erreur-type nulle (variance asymptotique ramenée à 0 par le plancher) : pas de z = x / 0, DSR et p-value NaN."""
    from patrick.validation import dsr as dsr_mod

    monkeypatch.setattr(dsr_mod, "_sharpe_std_error", lambda *_: 0.0)
    out = deflated_sharpe_ratio(_returns(n=60, seed=33), 5, benchmark_sr=0.1, lags=0)
    assert np.isnan(out["dsr"]) and np.isnan(out["p_value"])
    assert out["benchmark_sr"] == 0.1 and np.isfinite(out["sr"])


# --- autocorrélation (QT1, ADR 0053) ---------------------------------------------------------------------------------------

def _null_rejections(returns: np.ndarray, **kw) -> float:
    return float(np.mean([deflated_sharpe_ratio(r, 1, **kw)["p_value"] < 0.05 for r in returns]))


def test_overlapping_returns_no_longer_reject_five_times_too_often():
    """Rendements à 5 jours notés chaque jour, vrai Sharpe nul : la formule indépendante conclut « positif » 24 fois sur 100 au lieu de 5."""
    e = np.random.default_rng(26).standard_normal((400, 505))
    r = 0.01 * np.stack([e[:, k:k + 500] for k in range(5)]).sum(axis=0)
    assert _null_rejections(r, lags=0) > 0.18
    assert _null_rejections(r) < 0.13


def test_the_autocorrelation_can_only_widen_the_standard_error():
    """Newey-West seul rejette trop sur un petit échantillon : une erreur-type plus petite que la formule indépendante n'est pas retenue."""
    wider = 0
    for seed in range(30):
        r = np.random.default_rng(seed).normal(0.001, 0.01, 250)
        plain, corrected = (deflated_sharpe_ratio(r, 1, lags=k)["dsr"] for k in (0, 21))
        assert abs(corrected - 0.5) <= abs(plain - 0.5) + 1e-9
        wider += abs(corrected - 0.5) < abs(plain - 0.5) - 1e-4
    assert 0 < wider < 30


# --- SR0 d'après la dispersion des Sharpe essayés (2026-12-06) -------------------------------------------------------------

def test_trial_sharpes_scale_the_benchmark_as_in_the_paper():
    r = _returns(seed=40)
    trials = np.random.default_rng(41).normal(0.0, 0.03, 50)
    out = deflated_sharpe_ratio(r, 999, trial_sharpes=trials)
    assert out["sr0_method"] == "trials" and out["n_trials"] == 50
    assert out["benchmark_sr"] == pytest.approx(expected_max_sharpe(50, float(np.std(trials, ddof=1))), abs=5e-7)


def test_without_trial_sharpes_the_standard_error_stands_in_and_says_so():
    r = _returns(seed=42)
    assert deflated_sharpe_ratio(r, 20)["sr0_method"] == "se"
    assert deflated_sharpe_ratio(r, 20, trial_sharpes=[0.01, np.nan])["sr0_method"] == "se"
    assert deflated_sharpe_ratio(r, 20, benchmark_sr=0.0)["sr0_method"] == "given"
    assert deflated_sharpe_ratio(r[:5], 20)["sr0_method"] is None


def test_strategylab_and_validation_compute_the_same_deflated_sharpe():
    from patrick.strategylab import robustness

    r = _returns(seed=43)
    trials = np.random.default_rng(44).normal(0.0, 0.02, 30)
    assert robustness.deflated(r, trials)["dsr"] == pytest.approx(deflated_sharpe_ratio(r, 30, trial_sharpes=trials)["dsr"], abs=1e-4)
    assert robustness.psr(r) == pytest.approx(deflated_sharpe_ratio(r, 1)["dsr"], abs=1e-4)
