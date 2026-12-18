"""Diebold-Mariano test (1995): does the predictive accuracy of two models
differ significantly, or is the observed gap consistent with sampling
noise? Original formulation uses squared loss (regression) — generalized
here to 0/1 loss (misclassified = 1, correct = 0), adapted to this
project's 4-class classification target. H0: both models have the same
predictive accuracy.

F04 -- Harvey, Leybourne & Newbold (1997) small-sample correction, always
applied: DM* = DM * sqrt((T + 1 - 2h + h(h-1)/T) / T), referred to a Student
t(T-1) rather than N(0,1). The uncorrected test over-rejects H0 for small T
and h > 1 (HLN 1997, Table 1) -- exactly this pipeline's regime: DM is
evaluated on a SINGLE walk-forward fold (a few hundred rows) at horizons up
to 756 days.

Testability by horizon (audit 2026-10-19): at horizon h > 1 the losses of
neighbouring rows share h-1 bars, so n rows are worth only about n/h
independent observations. HLN and the autocovariance window do not repair
that: simulated under H0 (loss differential = moving average of h independent
errors), the 5 % test rejected ~7 % of the time with 15 blocks (n/h), ~10 % with
10, ~22 % with 2.6 (15-month holdout, h=120) and more than 80 % at h=504 --
measured with the variance around the sample mean (ADR 0003). With the variance
under H0 below (ADR 0042) the same simulation gives 1.1 % with 15 blocks,
0.2 % with 10 and 0.1 % with 2.6: no longer optimistic, but with so few blocks
the test has almost no power left either. Below `MIN_BLOCKS_PER_HORIZON` blocks
the result is untestable (NaN, `untestable_reason="horizon_too_long"`), never
an optimistic p-value. h=1 has no overlap and keeps the plain 10-row minimum.

Long-run variance UNDER H0 (2026-12-15, ADR 0042): autocovariances of the
loss differential around ZERO -- the mean the null hypothesis imposes --
not around the sample mean, divided by T, rectangular window up to lag h-1.
The textbook estimator (around the sample mean, a Wald-type test) shrinks
exactly when the sample mean moves away from 0: with 0/1 or Brier losses and
persistent predictions, a holdout whose path drifts one way makes the mean
large AND the variance small, the way the Wald interval of a proportion
fails away from 1/2. Measured under H0 (Gaussian random walk, 257 holdout
rows, h=5, 100 000 draws): P(one-sided p <= 0.00015) was 0.0007 to 0.0023
(5 to 15 times nominal) and BH at 10 % rejected at least one of 50 null
worlds 21 to 39 % of the time instead of 10 % (the validity failure of
2026-12-14, NULL_32); with the variance under H0, 0.0000 to 0.0001 and 6 to
16 %. Same fix at long horizons (25 and 16 blocks: 42-83 % -> 0-5 %); at
h=1 both estimators keep their nominal size. Under H1 the variance grows by
about (2h-1) x mean^2, and power falls where BH decides (simulated weak
signal, h=5: P(p1 <= 0.001) 0.0154 -> 0.0037 for the 0/1 loss; BH finding it
in a family of 50, 72 % -> 40 % for the 0/1, 21 % -> 5 % for the Brier against
the train up-rate), much less at 5 % (15.1 % -> 13.4 %). Part of the old power
was the size excess itself: a NULL case reached 25 % on the same BH measure.
In the real pipeline (validity run of 2026-12-15, same models): 0/1 finds 1
signal world of 6 at 5 % before and after, Brier 3 of 6 (ADR 0036 measured 3).
The rectangular window can still be NEGATIVE for h > 1; it
then falls back to Bartlett weights (Newey-West, non-negative by
construction). A variance still <= 0 while the loss differential is not
constant makes the test undefined: `dm_stat`/`p_value` are NaN
("untestable"), never a clamped denominator that turns any nonzero mean into
p=0.
"""
from __future__ import annotations

import numpy as np

from patrick.core.lazy import lazy_module

stats = lazy_module("scipy.stats")      # A48 (200 idées) : `tracking.db` importe ce module, scipy n'est chargé qu'au premier test

# Fewer than this many independent blocks (n / h) at h > 1: no verdict.
MIN_BLOCKS_PER_HORIZON = 15


def _autocovariances(d: np.ndarray, max_lag: int) -> np.ndarray:
    """Autocovariances of the loss differential around ZERO, the mean H0 imposes (2026-12-15, see the module docstring)."""
    n = len(d)
    return np.array([d @ d / n] + [d[k:] @ d[:-k] / n for k in range(1, max_lag + 1) if k < n])


def _long_run_variance(d: np.ndarray, h: int) -> tuple[float, str]:
    gamma = _autocovariances(d, max(h - 1, 0))
    var = gamma[0] + 2 * gamma[1:].sum()
    if var > 0:
        return float(var), "rectangular"
    lags = np.arange(1, len(gamma))
    weights = 1 - lags / len(gamma)
    return float(gamma[0] + 2 * (weights * gamma[1:]).sum()), "bartlett"


def one_sided_better_p(p_value, dm_stat) -> float | None:
    """p-value UNILATÉRALE « le modèle fait mieux que sa baseline », à partir de la p bilatérale stockée dans `dm_result` (ADR 0003).

    `dm_stat < 0` = le modèle a la perte la plus basse : p / 2 ; sinon 1 - p / 2. Lire la p bilatérale telle quelle fait passer un modèle
    SIGNIFICATIVEMENT MOINS BON pour une preuve. None si la p-value manque (non testable)."""
    if p_value is None:
        return None
    p = float(p_value)
    if np.isnan(p):                                   # non testable
        return None
    better = dm_stat is not None and not np.isnan(float(dm_stat)) and float(dm_stat) < 0
    return p / 2 if better else 1 - p / 2


def diebold_mariano(loss_a: np.ndarray, loss_b: np.ndarray, h: int = 1) -> dict:
    """`loss_a`: candidate model's loss, `loss_b`: comparison baseline's loss,
    aligned observation by observation (same order, same length). `h`:
    forecast horizon — the loss-difference series can be autocorrelated up
    to lag h-1 (overlapping label windows), the test variance accounts for
    this rather than assuming independence.

    `dm_stat` < 0: the candidate has a lower (better) mean loss than the
    baseline. `p_value`: two-sided, H0 = equal accuracy, HLN-corrected."""
    d = np.asarray(loss_a, dtype=float) - np.asarray(loss_b, dtype=float)
    n = len(d)
    h = max(int(h), 1)
    nan_result = {"dm_stat": np.nan, "p_value": np.nan, "n_obs": n, "mean_loss_diff": np.nan,
                  "correction": "HLN", "variance_kernel": None}
    if n < 10:
        return {**nan_result, "untestable_reason": "too_few_observations"}
    if h > 1 and n < MIN_BLOCKS_PER_HORIZON * h:
        return {**nan_result, "untestable_reason": "horizon_too_long"}

    d_mean = float(np.mean(d))
    if np.all(d == d[0]):
        # Constant differential: no sampling variability at all. Equal
        # losses -> no evidence against H0; a constant nonzero gap -> the
        # limit of an infinitely significant difference.
        stat = 0.0 if d_mean == 0 else float(np.sign(d_mean) * np.inf)
        return {"dm_stat": stat, "p_value": 1.0 if d_mean == 0 else 0.0, "n_obs": n,
                "mean_loss_diff": round(d_mean, 6), "correction": "HLN", "variance_kernel": None}

    var_d, kernel = _long_run_variance(d, h)
    if not var_d > 0:
        return {**nan_result, "mean_loss_diff": round(d_mean, 6), "variance_kernel": kernel,
                "untestable_reason": "undefined_variance"}

    dm = d_mean / np.sqrt(var_d / n)
    hln_factor = np.sqrt(max((n + 1 - 2 * h + h * (h - 1) / n) / n, 0.0))
    dm_star = float(dm * hln_factor)
    p_value = float(2 * stats.t.sf(abs(dm_star), df=n - 1))
    return {
        "dm_stat": round(dm_star, 4),
        "p_value": round(p_value, 4),
        "n_obs": n,
        "mean_loss_diff": round(d_mean, 6),
        "correction": "HLN",
        "variance_kernel": kernel,
    }
