"""AL8 : juge commun hors échantillon. Données inventées, réponses calculées à la main."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.placements import oos_judge as J
from patrick.placements.convex import equal_risk, min_variance, tangent


def _frame(rows, start="2000-01-31"):
    return pd.DataFrame(rows, index=pd.date_range(start, periods=len(rows["a"]), freq="ME"))


def _noise(seed, months=360, n=4):
    rng = np.random.default_rng(seed)
    f = rng.normal(0, 0.03, months)
    out = pd.DataFrame({f"f{i}": 0.006 + f + rng.normal(0, 0.02, months) for i in range(n)}, index=pd.date_range("1990-01-31", periods=months, freq="ME"))
    return out.assign(cash=0.002)


def test_a_single_purchase_pays_the_cost_once_and_the_tax_on_the_final_gain():
    R = _frame({"a": [0.10, 0.10], "cash": [0.0, 0.0]})
    p = J.simulate(R, {0: pd.Series({"a": 1.0})}, "cash", cost=0.01, tax=0.30)
    invested = 1 / 1.01                                   # x + 1 % de x = 1
    assert p.costs == pytest.approx(1 - invested) and p.turnover == 0 and p.trades == 0
    gain = invested * 1.21 - invested
    assert p.final == pytest.approx(invested * 1.21 - 0.30 * gain) and p.taxes == pytest.approx(0.30 * gain)


def test_a_sale_is_taxed_in_december_on_the_average_cost():
    R = _frame({"a": [1.0, 0.0], "cash": [0.0, 0.0]}, "2000-11-30")
    p = J.simulate(R, {0: pd.Series({"a": 1.0}), 1: pd.Series({"a": 0.5, "cash": 0.5})}, "cash", cost=0.0, tax=0.30)
    # 1 -> 2 ; on vend 1 dont 0,5 de gain : 0,15 d'impôt en décembre, puis tout le reste du gain (0,5) taxé à la fin
    assert p.net.iloc[1] == pytest.approx(-0.15 / 2) and p.final == pytest.approx(2 - 0.30) and p.turnover * 2 / 12 == pytest.approx(0.5)


def test_losses_are_carried_forward_ten_years_only():
    losses: list = []
    assert J._tax(-100, losses, 2000, 0.3) == 0 and J._tax(60, losses, 2005, 0.3) == 0
    assert J._tax(60, losses, 2010, 0.3) == pytest.approx(20 * 0.3)
    J._tax(-100, losses, 2011, 0.3)
    assert J._tax(50, losses, 2022, 0.3) == pytest.approx(15)


def test_without_cost_or_tax_the_path_is_the_weighted_return():
    R = _noise(1, 24)
    w = pd.Series(0.25, index=["f0", "f1", "f2", "f3"])
    p = J.simulate(R, lambda t, held: w, "cash", cost=0.0)
    assert p.net.to_numpy() == pytest.approx(R[w.index].mean(axis=1).to_numpy())
    with pytest.raises(ValueError):
        J.simulate(R, {0: w * 0.5}, "cash")


def test_the_weights_never_see_the_months_they_are_judged_on():
    R = _noise(2, 180)
    seen = []

    def spy(train, cash, held):
        seen.append(train.index[-1])
        return J.equal_weight(train, cash)

    plan = J.schedule(R, spy, "cash", 60, 12)
    assert all(end < R.index[t] for end, t in zip(seen, plan, strict=True)) and list(plan) == list(range(60, 180, 12))


def test_the_test_keeps_its_size_and_sees_a_real_edge():
    rng = np.random.default_rng(3)
    base = rng.normal(0.005, 0.04, (80, 240))
    twin = base + rng.normal(0, 0.01, base.shape)
    rejects = np.mean([J.paired_gap(a, b, draws=300, block=6, seed=i)["p"] < 0.05 for i, (a, b) in enumerate(zip(twin, base, strict=True))])
    assert rejects <= 0.13
    assert J.paired_gap(twin[0] + 0.004, base[0], draws=500)["p"] < 0.01


def test_holm_by_hand():
    assert J.holm({"a": 0.01, "b": 0.04, "c": 0.03}) == pytest.approx({"a": 0.03, "c": 0.06, "b": 0.06})


def test_judging_the_reference_against_itself_finds_no_gap():
    got = J.judge(_noise(4), "cash", {"copie": J.equal_weight})
    g = got["gaps"]["equal"]["copie"]
    assert g["gap"] == 0 and g["p"] == 1 and "copie" in J.table(got)
    assert got["rows"]["equal"]["cagr_cto"] < got["rows"]["equal"]["cagr_pea"] < got["rows"]["equal"]["cagr"]


def test_convex_portfolios_match_closed_forms():
    C = np.diag([0.01, 0.04])
    assert min_variance(C) == pytest.approx([0.8, 0.2], abs=1e-6)
    assert tangent(C, np.array([0.02, 0.04])) == pytest.approx([2 / 3, 1 / 3], abs=1e-6)
    assert equal_risk(C) == pytest.approx([2 / 3, 1 / 3])
    A = np.random.default_rng(0).normal(size=(60, 6))
    S = np.cov(A, rowvar=False)
    w = min_variance(S)
    grad = S @ w
    assert (w >= 0).all() and w.sum() == pytest.approx(1) and grad[w > 1e-9] == pytest.approx(grad.min(), rel=1e-4)
    x = equal_risk(S, np.arange(1, 7))
    assert x * (S @ x) / (x @ S @ x) == pytest.approx(np.arange(1, 7) / 21, abs=1e-8)
