"""DeLong et Pesaran-Timmermann (validation/forecast_tests.py) contre des calculs directs écrits d'après les articles."""
from __future__ import annotations

import numpy as np
import pytest
from scipy import stats

from patrick.validation.forecast_tests import (
    MIN_BLOCKS,
    delong_test,
    pesaran_timmermann,
)


def _psi(a, b):
    return (a > b) + 0.5 * (a == b)


def _delong_reference(y, a, b):
    """DeLong (1988) en O(m n) : composantes V10 / V01 par définition, covariance empirique."""
    pos, neg = y == 1, y == 0
    out = []
    for s in (a, b):
        sp, sn = s[pos], s[neg]
        psi = _psi(sp[:, None], sn[None, :])
        out.append((psi.mean(), psi.mean(axis=1), psi.mean(axis=0)))
    (auc_a, v10a, v01a), (auc_b, v10b, v01b) = out
    s10, s01 = np.cov(np.vstack([v10a, v10b])), np.cov(np.vstack([v01a, v01b]))
    var = (s10[0, 0] + s10[1, 1] - 2 * s10[0, 1]) / pos.sum() + (s01[0, 0] + s01[1, 1] - 2 * s01[0, 1]) / neg.sum()
    z = (auc_a - auc_b) / np.sqrt(var)
    return auc_a, auc_b, z, 2 * stats.norm.sf(abs(z))


@pytest.mark.parametrize("seed", [0, 1, 2])
def test_delong_matches_the_direct_computation(seed):
    rng = np.random.default_rng(seed)
    y = rng.integers(0, 2, 300)
    a = y * 0.4 + rng.normal(0, 1, 300)
    b = np.round(y * 0.1 + rng.normal(0, 1, 300), 1)               # des ex aequo
    auc_a, auc_b, z, p = _delong_reference(y, a, b)
    out = delong_test(y, a, b)
    assert out["auc_a"] == pytest.approx(auc_a, abs=1e-4) and out["auc_b"] == pytest.approx(auc_b, abs=1e-4)
    assert out["z"] == pytest.approx(z, abs=1e-3) and out["p_value"] == pytest.approx(p, abs=1e-5)


def test_delong_overlap_inflates_the_variance_and_refuses_too_few_blocks():
    rng = np.random.default_rng(3)
    y = rng.integers(0, 2, 300)
    a, b = y + rng.normal(0, 1, 300), rng.normal(0, 1, 300)
    one, five = delong_test(y, a, b), delong_test(y, a, b, h=5)
    assert five["z"] == pytest.approx(one["z"] / np.sqrt(5), abs=1e-3)
    assert np.isnan(delong_test(y, a, b, h=300 // MIN_BLOCKS + 1)["p_value"])


def test_delong_is_undefined_for_identical_scores_or_a_single_direction():
    rng = np.random.default_rng(4)
    y, a = rng.integers(0, 2, 200), rng.normal(0, 1, 200)
    assert np.isnan(delong_test(y, a, a)["p_value"])
    assert np.isnan(delong_test(np.ones(200), a, -a)["p_value"])


def test_pesaran_timmermann_reference_values():
    rng = np.random.default_rng(5)
    y = (rng.random(400) < 0.7).astype(int)
    x = np.where(rng.random(400) < 0.65, y, 1 - y)
    out = pesaran_timmermann(y, x)
    py, px, n = y.mean(), x.mean(), 400
    p_hat, p_star = (y == x).mean(), py * px + (1 - py) * (1 - px)
    v = p_star * (1 - p_star) / n - ((2 * py - 1) ** 2 * px * (1 - px) / n + (2 * px - 1) ** 2 * py * (1 - py) / n
                                     + 4 * py * px * (1 - py) * (1 - px) / n ** 2)
    assert out["stat"] == pytest.approx((p_hat - p_star) / np.sqrt(v), abs=1e-3)
    assert out["p_value"] < 0.01


def test_pesaran_timmermann_does_not_reward_a_constant_forecast_on_an_imbalanced_target():
    y = (np.random.default_rng(6).random(400) < 0.8).astype(int)
    out = pesaran_timmermann(y, np.ones(400))
    assert out["hit_rate"] == pytest.approx(y.mean(), abs=1e-4) and np.isnan(out["p_value"])
