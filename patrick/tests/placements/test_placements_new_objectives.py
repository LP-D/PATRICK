"""Sharpe au pire cas (QT41), frontière rééchantillonnée (QT42), CDaR minimale (QT43) ; données inventées."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.placements import optimize as opt


def _panel(seed=0, months=96, n=5):
    rng = np.random.default_rng(seed)
    f = rng.normal(0, 0.02, months)
    data = {f"f{i}": 0.002 + 0.001 * i + f * (0.3 + 0.25 * i) + rng.normal(0, 0.008, months) for i in range(n)}
    return pd.DataFrame({**data, "cash": 0.001}, index=pd.date_range("2012-01-31", periods=months, freq="ME"))


GROUPS = [(["f3", "f4"], 0.2, 0.5)]


@pytest.mark.parametrize("name", ["robust_sharpe", "min_cdar"])
def test_the_new_objectives_respect_caps_bounds_groups_and_the_cash_floor(name):
    w = opt.OPTIMIZERS[name](_panel(), "cash", 0.4, k=4, bounds={"cash": (0.1, 1.0), "f0": (0.05, 0.3)}, groups=GROUPS)
    assert w.sum() == pytest.approx(1) and w["cash"] == pytest.approx(0.1) and (w >= -1e-9).all() and w.drop("cash").max() <= 0.4 + 1e-6
    assert 0.05 - 1e-6 <= w["f0"] <= 0.3 + 1e-6 and 0.2 - 1e-6 <= w["f3"] + w["f4"] <= 0.5 + 1e-6
    assert name in opt.OBJECTIVES and name not in opt.DEFAULT_OBJECTIVES


def test_cdar_is_the_mean_of_the_deepest_falls():
    p = np.array([0.10, -0.20, 0.05, -0.05, 0.30] + [0.0] * 15)          # baisses 0,20 ; 0,15 ; 0,20 puis 0
    assert opt.cdar(p, 0.10) == pytest.approx(0.20) and opt.cdar(p, 0.15) == pytest.approx((0.20 + 0.20 + 0.15) / 3)
    assert opt.cdar(p, 0.075) == pytest.approx(0.20)


def test_the_linear_program_reaches_the_smallest_cdar():
    R = _panel(3, 72, 3)
    best = opt.cdar(R.to_numpy() @ opt.opt_min_cdar(R, "cash").to_numpy())
    rng = np.random.default_rng(1)
    others = [opt.cdar(R.to_numpy() @ np.append(w, 0.0)) for w in rng.dirichlet(np.ones(3), 400)]
    assert best <= min(others) + 1e-9


def test_the_worst_case_sharpe_spreads_what_the_data_cannot_tell_apart():
    rng = np.random.default_rng(8)
    R = pd.DataFrame(rng.normal(0.006, 0.02, (60, 4)), columns=list("abcd"))          # même loi pour tous : seul le hasard les distingue
    R["cash"] = 0.0005
    plain, robust = opt.opt_max_sharpe(R, "cash", k=5), opt.opt_robust_sharpe(R, "cash", k=5)
    assert (robust ** 2).sum() < (plain ** 2).sum()


def test_without_any_positive_worst_case_the_robust_objective_falls_back_to_minimum_variance():
    R = _panel(2)
    R.iloc[:, :5] -= 0.02
    assert opt.opt_robust_sharpe(R, "cash", k=3).to_numpy() == pytest.approx(opt.opt_min_vol(R, "cash", k=2).to_numpy(), abs=1e-6)


def test_the_resampled_frontier_averages_the_cloud_and_is_reproducible():
    R = _panel(4, 72, 4)
    a, b = (opt.resampled_frontier(R, "cash", 0.6, groups=[(["f3"], 0.0, 0.4)], draws=12, ranks=5) for _ in range(2))
    assert a["cloud"].shape == (12, 5, 5) and np.allclose(a["weights"], a["cloud"].mean(axis=0)) and np.array_equal(a["cloud"], b["cloud"])
    assert np.allclose(a["cloud"].sum(axis=2), 1, atol=1e-6) and a["cloud"][:, :, 3].max() <= 0.4 + 1e-6
    C = R.cov().to_numpy()
    vols = [w @ C @ w for w in a["classic"]]
    assert vols == sorted(vols)
