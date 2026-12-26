"""Deflated Sharpe Ratio (Bailey & López de Prado, "The Deflated Sharpe
Ratio: Correcting for Selection Bias, Backtest Overfitting and
Non-Normality", 2014). Corrects the observed Sharpe for selection bias (the
best trial among N overestimates its true quality) and return non-normality
(skew/kurtosis, which widen the estimated Sharpe's effective variance).

Benchmark SR0 (expected maximum Sharpe among N trials, eq. 6 of the paper): the
paper scales it by the CROSS-SECTIONAL standard deviation of the N trials'
Sharpe ratios. When those Sharpes are known (`trial_sharpes`), that is what is
used (`sr0_method = "trials"`). Otherwise (most callers: the trials are
classification configs, not P&L streams) the standard error of the evaluated
Sharpe stands in for it (`sr0_method = "se"`): exact under the strict null
(every trial has a true Sharpe of zero, so their estimates scatter by that
standard error), optimistic when the trials truly differ.

Standard error (QT1, ADR 0053): the paper's formula assumes serially independent
returns. It is replaced by the Newey-West one (`core/perf.sharpe_hac_error`) when
that one is LARGER, never when it is smaller: on short samples Newey-West alone
rejects too often (8% instead of 5% with 21-day tranches over 250 days, where the
independent formula is right). `scripts/dsr_size_study.py` measures it.

Callers: `simulate/engine.py`, `fund/kpis.py`, `strategylab/robustness.py`,
`earnings/studies/*`.
"""
from __future__ import annotations

import numpy as np

from patrick.core.lazy import lazy_module
from patrick.core.numeric import is_nan
from patrick.core.perf import newey_west_lags, sharpe_hac_error

# A48 (200 idées, 2026-12-09) : scipy chargé au premier calcul, pas à l'import (démarrage de l'application).
stats = lazy_module("scipy.stats")

_EULER_MASCHERONI = 0.5772156649015329


def _sharpe_std_error(n: int, skew: float, kurtosis: float, sr: float) -> float:
    """Asymptotic standard error of the estimated Sharpe (Mertens 2002 /
    Bailey & López de Prado 2012, eq. 5) — reduces to 1/sqrt(n) under
    normality (skew=0, kurtosis=3)."""
    return float(np.sqrt(max((1 - skew * sr + (kurtosis - 1) / 4 * sr ** 2) / max(n - 1, 1), 0.0)))


def expected_max_sharpe(n_trials: int, sr_std: float) -> float:
    """E[max(SR_1..SR_N)] under H0 (N independent trials, SR ~ N(0, sr_std^2))
    -- approximated via the extreme order statistics of a Gaussian sample
    (Bailey & López de Prado 2014, eq. 6). This is the "benchmark" the
    observed Sharpe must beat to not be explained by the mere fact of having
    tried N configurations."""
    if n_trials <= 1 or sr_std <= 0:
        return 0.0
    return float(sr_std * (
        (1 - _EULER_MASCHERONI) * stats.norm.ppf(1 - 1 / n_trials)
        + _EULER_MASCHERONI * stats.norm.ppf(1 - 1 / (n_trials * np.e))
    ))


def deflated_sharpe_ratio(returns: np.ndarray, n_trials: int, periods_per_year: int = 252,
                           benchmark_sr: float | None = None, trial_sharpes: np.ndarray | None = None,
                           lags: int | None = None) -> dict:
    """`returns`: PERIODIC (not annualized) returns of the evaluated strategy.
    `n_trials`: number of trials among which this strategy was chosen as the
    best one (see `tracking.stats.count_cumulative_trials`).
    `benchmark_sr`: reference Sharpe to beat; defaults to
    `expected_max_sharpe(n_trials, ...)` (the paper's standard benchmark).
    `trial_sharpes`: PERIODIC Sharpe ratios of the trials the strategy was
    chosen among; with at least 2 finite values, their standard deviation
    scales the benchmark (as in the paper) and their count replaces
    `n_trials`.
    `lags`: autocorrelation lags of the standard error (at least the holding
    horizon when positions overlap); None = the Newey-West (1994) rule, 0 = the
    paper's formula for independent returns.

    Returns a dict with `dsr` (probability that the true Sharpe is positive,
    deflated) and `p_value` (1 - dsr); `sr`/`sr_annualized` the raw,
    non-deflated Sharpe, for comparison."""
    r = np.asarray(returns, dtype=float)
    r = r[~np.isnan(r)]
    n = len(r)
    if n < 20:
        return {"sr": np.nan, "sr_annualized": np.nan, "dsr": np.nan, "p_value": np.nan,
                "skew": np.nan, "kurtosis": np.nan, "n_obs": n, "n_trials": n_trials,
                "benchmark_sr": np.nan, "sr0_method": None}

    std = np.std(r, ddof=1)
    sr = float(np.mean(r) / std) if std > 0 else 0.0
    skew = float(stats.skew(r))
    kurt = float(stats.kurtosis(r, fisher=False))  # "normal kurtosis" convention = 3, not excess kurtosis

    sr_std = _sharpe_std_error(n, skew, kurt, sr)
    lags = newey_west_lags(n) if lags is None else max(int(lags), 0)
    if lags:
        sr_std = float(np.fmax(sr_std, sharpe_hac_error(r, lags)))        # NaN (no dispersion): the paper's formula stays
    trials = None if trial_sharpes is None else np.asarray(trial_sharpes, dtype=float)
    trials = None if trials is None else trials[np.isfinite(trials)]
    if benchmark_sr is not None:
        sr0, sr0_method = benchmark_sr, "given"
    elif trials is not None and len(trials) >= 2:
        n_trials = len(trials)
        sr0, sr0_method = expected_max_sharpe(n_trials, float(np.std(trials, ddof=1))), "trials"
    else:
        sr0, sr0_method = expected_max_sharpe(max(n_trials, 1), sr_std), "se"

    if sr_std <= 0:
        z, dsr, p_value = np.nan, np.nan, np.nan
    else:
        z = (sr - sr0) / sr_std
        dsr = float(stats.norm.cdf(z))
        p_value = round(1 - dsr, 6)

    return {
        "sr": round(sr, 4),
        "sr_annualized": round(sr * np.sqrt(periods_per_year), 4),
        "dsr": np.nan if is_nan(dsr) else round(dsr, 4),
        "p_value": np.nan if is_nan(p_value) else p_value,
        "skew": round(skew, 4),
        "kurtosis": round(kurt, 4),
        "n_obs": n,
        "n_trials": n_trials,
        "benchmark_sr": np.nan if is_nan(sr0) else round(sr0, 6),
        "sr0_method": sr0_method,
    }


def probabilistic_sharpe_ratio(returns: np.ndarray, benchmark_sr: float = 0.0, lags: int | None = None) -> float | None:
    """I15 (200 idées) : Sharpe probabiliste (Bailey & López de Prado 2012) -- P(vrai Sharpe périodique > `benchmark_sr`) compte tenu
    de la longueur, de l'asymétrie et des queues épaisses, SANS déflation par le nombre d'essais (c'est `deflated_sharpe_ratio` avec un
    seul essai). `None` sous 30 rendements ou sans dispersion. Seule implémentation du dépôt (`strategylab/robustness.psr` l'appelle)."""
    r = np.asarray(returns, dtype=float)
    r = r[np.isfinite(r)]
    if len(r) < 30 or np.std(r, ddof=1) == 0:
        return None
    out = deflated_sharpe_ratio(r, 1, benchmark_sr=benchmark_sr, lags=lags)
    return None if is_nan(out["dsr"]) else float(out["dsr"])
