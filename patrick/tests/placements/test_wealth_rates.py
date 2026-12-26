"""AL20 à AL25 : courbe des taux et obligations. Valeurs vérifiées à la main ou sur les chiffres publiés par la BCE."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.wealth import bonds, rates_bond, rates_forecast, rates_premium
from patrick.wealth.rates_curve import Curve, fit_par, fit_zero

# BCE, courbe AAA de la zone euro, 23/12/2026 : paramètres et taux zéro-coupon publiés (en %)
ECB = Curve((0.016452173531, 0.010008871432, 0.019676518309, 0.065019762734), 0.9616486052, 15.8019938344)
DAY = "2026-12-25"
MAT = "2036-12-25"


def flat(y):
    return Curve((np.log1p(y), 0.0, 0.0, 0.0), 1.0)


def test_the_curve_reads_the_parameters_published_by_the_ecb():
    assert ECB.zero([2, 10, 30]) * 100 == pytest.approx([3.026664969, 3.2953301081, 3.6782080684], abs=1e-6)


def test_the_short_and_long_ends_are_the_parameters():
    c = Curve((0.03, -0.02, 0.01, 0.0), 2.0)
    assert c.zero(1e-6) == pytest.approx(0.01, abs=1e-6) and c.zero(1e5) == pytest.approx(0.03, abs=1e-6)
    t = np.linspace(0.5, 20, 7)          # taux à terme = dérivée de t·z(t)
    e = 1e-5
    assert c.forward(t) == pytest.approx(((t + e) * c.zero(t + e) - (t - e) * c.zero(t - e)) / (2 * e), abs=1e-7)


def test_a_flat_curve_pays_its_own_par_rate():
    c = flat(0.03)
    assert c.par([1, 5, 30]) == pytest.approx([0.03] * 3) and c.par([10], 2) == pytest.approx([2 * (1.03 ** 0.5 - 1)])


def test_the_fit_finds_a_known_curve_from_zero_or_par_rates():
    t = np.array([0.25, 0.5, 1, 2, 3, 5, 7, 10, 20, 30])
    check = np.array([1.5, 4, 8, 15, 25])
    assert fit_zero(t, ECB.zero(t)).zero(check) == pytest.approx(ECB.zero(check), abs=2e-5)
    assert fit_par(t, ECB.par(t, 2)).zero(check) == pytest.approx(ECB.zero(check), abs=5e-5)
    simple = Curve((0.04, -0.02, 0.01, 0.0), 1.7)
    assert fit_zero(t, simple.zero(t), svensson=False).zero(check) == pytest.approx(simple.zero(check), abs=1e-6)
    with pytest.raises(ValueError):
        fit_zero([1, 2, 3], [0.01, 0.02, 0.03])


def _factor_world(phi, seed=0, months=400, sd=0.3):
    rng = np.random.default_rng(seed)
    mean, F = np.array([5.0, -2.0, 0.5]), np.zeros((months, 3))
    F[0] = mean
    for t in range(1, months):
        F[t] = mean + phi * (F[t - 1] - mean) + rng.normal(0, sd, 3)
    m = np.array([12, 24, 36, 60, 84, 120])
    return F, pd.DataFrame(F @ rates_forecast.loadings(m).T, columns=m, index=pd.date_range("1990-01-31", periods=months, freq="ME"))


def test_diebold_li_recovers_the_factors_and_wins_only_when_rates_revert():
    F, Y = _factor_world(0.85)
    assert rates_forecast.factors(Y).to_numpy() == pytest.approx(F, abs=1e-8)
    rmse = lambda e: float(np.sqrt((e ** 2).to_numpy().mean()))
    ours, naive = rates_forecast.backtest(Y, 12, 200)
    assert rmse(ours) < 0.85 * rmse(naive) and ours.index[0] == Y.index[212]
    ours, naive = rates_forecast.backtest(_factor_world(1.0, 3)[1], 12, 200)
    assert rmse(ours) > 0.98 * rmse(naive)


def test_a_forecast_ignores_the_future():
    _, Y = _factor_world(0.9, 1, 260)
    other = Y.copy()
    other.iloc[230:] += 9
    a, b = (rates_forecast.backtest(x, 6, 150)[0].iloc[:60] for x in (Y, other))
    assert np.allclose(a, b)


def test_excess_returns_and_forwards_by_hand():
    idx = pd.date_range("2000-01-31", periods=13, freq="ME")
    z = pd.DataFrame({1: 0.02, 2: 0.03, 3: 0.035}, index=idx)
    z.loc[idx[12], 1] = 0.01
    rx, f = rates_premium.excess_returns(z), rates_premium.forwards(z)
    assert f.iloc[0].tolist() == pytest.approx([0.02, 0.04, 0.045])
    assert rx.iloc[0].tolist() == pytest.approx([2 * 0.03 - 0.01 - 0.02, 3 * 0.035 - 2 * 0.03 - 0.02]) and rx.iloc[1:].isna().all().all()


def test_the_bond_premium_forecast_works_when_forwards_matter_and_only_then():
    rng = np.random.default_rng(5)
    n = 500
    idx = pd.date_range("1980-01-31", periods=n, freq="ME")
    short = np.full(n, 0.03)
    premium = np.zeros(n)
    for t in range(1, n):
        premium[t] = 0.9 * premium[t - 1] + rng.normal(0, 0.002)
    y2 = (short + short + 0.01 + premium) / 2                    # taux à terme = court + 1 % + prime : le rendement excédentaire est prévisible
    z = pd.DataFrame({1: short + rng.normal(0, 0.0005, n), 2: y2}, index=idx)
    got = rates_premium.cp_forecast(z, 150, (1, 2))
    assert rates_premium.oos_r2(got["actual"], got["cp"], got["mean"]) > 0.8
    scores = []
    for _ in range(20):                                          # marche aléatoire, courbe plate : rien à prévoir (une seule histoire peut tromper)
        walk = 0.05 + np.cumsum(rng.normal(0, 0.002, 360))
        z = pd.DataFrame({k: walk + rng.normal(0, 0.00002, 360) for k in (1, 2, 3)}, index=idx[:360])
        got = rates_premium.cp_forecast(z, 150, (1, 3))
        scores.append(rates_premium.oos_r2(got["actual"], got["cp"], 0 * got["mean"]))          # vraie espérance : zéro
    assert np.median(scores) < 0


def test_the_term_premium_of_a_frozen_curve_is_the_slope():
    m = np.arange(1, 11)
    row = rates_forecast.loadings(m * 12) @ np.array([0.05, -0.02, 0.0])
    z = pd.DataFrame(np.tile(row, (60, 1)), columns=m, index=pd.date_range("2000-01-31", periods=60, freq="ME"))
    assert rates_premium.term_premium(z).to_numpy() == pytest.approx(row[-1] - row[0], abs=1e-9)


def test_the_price_on_a_flat_curve_is_the_price_at_that_yield():
    for day in (DAY, "2027-03-10"):
        t, cf = rates_bond.cash_flows(0.03, MAT, day)
        assert rates_bond.present_value(t, cf, flat(0.035)) == pytest.approx(bonds.dirty_price(0.03, MAT, day, 0.035))
    # à la main : 1,035⁻¹⁰ = 0,708919 ; 0,03 × (1 - 0,708919) / 0,035 + 0,708919 = 0,958417
    assert rates_bond.present_value(*rates_bond.cash_flows(0.03, MAT, DAY), flat(0.035)) == pytest.approx(0.958417, abs=1e-6)


def test_carry_and_roll_by_hand():
    par = rates_bond.carry_roll(0.03, MAT, DAY, 1.0, flat(0.03))
    assert par["total"] == pytest.approx(0.03) and par["roll"] == pytest.approx(0, abs=1e-12) and par["excess"] == pytest.approx(0, abs=1e-12)
    zero = rates_bond.carry_roll(0.0, MAT, DAY, float(ECB.discount(10)), ECB)          # zéro-coupon : P(9)/P(10) - 1
    assert zero["total"] == pytest.approx(float(ECB.discount(9) / ECB.discount(10)) - 1, abs=1e-9) and zero["roll"] > 0
    with pytest.raises(bonds.BondError):
        rates_bond.carry_roll(0.03, "2027-06-25", DAY, 1.0, ECB)


def test_key_rates_add_up_to_the_duration_and_sit_where_the_money_is():
    clean = bonds.clean_price(0.03, MAT, DAY, 0.035)
    k = rates_bond.key_rate_durations(0.03, MAT, DAY, clean, flat(0.035))
    assert sum(k.values()) == pytest.approx(bonds.risk_measures(0.03, MAT, DAY, 0.035)["macaulay"], rel=1e-6)
    zero = rates_bond.key_rate_durations(0.0, MAT, DAY, float(ECB.discount(10)), ECB)
    assert zero[10.0] == pytest.approx(10, rel=1e-6) and sum(abs(v) for a, v in zero.items() if a != 10.0) < 1e-9
    mix = rates_bond.portfolio_key_rates([(1.0, k), (3.0, zero)])
    assert mix[10.0] == pytest.approx((k[10.0] + 30) / 4)


def test_implied_default_matches_the_credit_triangle():
    curve = flat(0.03)
    t, cf = rates_bond.cash_flows(0.05, "2031-12-25", DAY)
    clean = rates_bond.present_value(t, cf, curve, 0.02)
    assert rates_bond.implied_spread(0.05, "2031-12-25", DAY, clean, curve) == pytest.approx(0.02)
    assert rates_bond.default_intensity(0.05, "2031-12-25", DAY, clean, curve, 0.0) == pytest.approx(0.02)      # sans recouvrement : h = écart
    table = rates_bond.default_table(0.05, "2031-12-25", DAY, clean, curve)
    assert table["intensity"].is_monotonic_increasing and table.loc[0.4, "intensity"] == pytest.approx(0.02 / 0.6, rel=0.06)
    assert rates_bond.default_intensity(0.05, "2031-12-25", DAY, 1.2, curve) == 0.0
    with pytest.raises(bonds.BondError):
        rates_bond.default_intensity(0.05, "2031-12-25", DAY, 0.35, curve, 0.4)
