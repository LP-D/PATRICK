"""AL9 et AL11 à AL18 : règles dans le temps, versements, enveloppes, retraits. Réponses calculées à la main, données inventées."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.placements import asset_location as loc
from patrick.placements import exposure_rules as ex
from patrick.placements import horizon_rules as hz
from patrick.placements import online_weights as ow
from patrick.placements import oos_judge as J
from patrick.placements import rebalance_rules as rb

T = pd.Series({"a": 0.5, "b": 0.5})


def _panel(a, b, start="2000-01-31"):
    return pd.DataFrame({"a": a, "b": b, "cash": 0.0}, index=pd.date_range(start, periods=len(a), freq="ME"))


def test_the_band_only_trades_beyond_its_width():
    rule = rb.band_rule(T, 0.05)
    assert rule(0, T) is T and rule(1, pd.Series({"a": 0.549, "b": 0.451})) is None and rule(1, pd.Series({"a": 0.56, "b": 0.44})) is T
    small = rb.band_rule(pd.Series({"a": 0.9, "b": 0.1}), 0.05, 0.25)          # 25 % de 10 % : 2,5 points
    assert small(1, pd.Series({"a": 0.87, "b": 0.13})) is not None
    quarterly = rb.band_rule(T, 0.05, check=3)
    assert quarterly(2, pd.Series({"a": 0.7, "b": 0.3})) is None and quarterly(3, pd.Series({"a": 0.7, "b": 0.3})) is T


def test_the_calendar_and_the_gap_to_target():
    R = _panel([0.1] * 24, [0.0] * 24)
    yearly, never = (J.simulate(R, rb.calendar_rule(T, k), "cash") for k in (12, 0))
    assert yearly.trades == 1 and never.trades == 0 and never.costs < yearly.costs
    assert rb.tracking_gap(R, rb.calendar_rule(T, 1), T, "cash") == pytest.approx(1.1 / 2.1 - 0.5)
    assert rb.tracking_gap(R, rb.calendar_rule(T, 0), T, "cash") > rb.tracking_gap(R, rb.calendar_rule(T, 12), T, "cash")


def test_a_contribution_fills_the_lowest_lines_first():
    w = np.array([0.5, 0.3, 0.2])
    assert rb.contribution_split(np.array([500, 300, 200]), w, 100) == pytest.approx([50, 30, 20])
    assert rb.contribution_split(np.array([600, 200, 200]), w, 50) == pytest.approx([0, 50, 0])
    got = rb.contribution_split(np.array([600, 200, 200]), w, 150)             # b et c remontées au même niveau : 550 / 0,5
    assert got == pytest.approx([0, 130, 20]) and rb.contribution_split(np.zeros(3), w, 10) == pytest.approx(w * 10)
    assert rb.contribution_split(np.array([600, 200, 200]), w, 200) == pytest.approx([0, 160, 40])            # assez pour la cible exacte
    rng = np.random.default_rng(0)
    for _ in range(100):
        h, w, amount = rng.random(5) * 100, rng.dirichlet(np.ones(5)), rng.random() * 200
        add = rb.contribution_split(h, w, amount)
        level = (h + add) / w
        assert add.sum() == pytest.approx(amount) and (add >= 0).all()
        assert level[add > 1e-9] == pytest.approx(level.min())
    with pytest.raises(ValueError):
        rb.contribution_split(np.ones(2), np.array([0.5, 0.5]), -1)


def test_saving_by_contributions_never_sells_and_stays_closer_than_pro_rata():
    rng = np.random.default_rng(1)
    R = _panel(rng.normal(0.01, 0.05, 240), rng.normal(0.002, 0.01, 240)).drop(columns="cash")
    got = {m: rb.save_monthly(R, T, 100, mode=m) for m in ("contributions", "pro_rata", "yearly")}
    assert got["contributions"].gap < got["pro_rata"].gap and got["contributions"].costs == pytest.approx(got["pro_rata"].costs)
    assert got["yearly"].costs > got["contributions"].costs
    flat = rb.save_monthly(_panel([0.0] * 12, [0.0] * 12).drop(columns="cash"), T, 100, cost=0.0)
    assert flat.final == pytest.approx(1200) and flat.taxes == 0 and flat.irr == pytest.approx(0, abs=1e-6)
    up = rb.save_monthly(_panel([0.0] * 11 + [1.0], [0.0] * 11 + [1.0]).drop(columns="cash"), T, 100, cost=0.0, tax=0.0, exit_tax=0.186)
    assert up.final == pytest.approx(2400 - 0.186 * 1200)


def test_managed_volatility_uses_last_month_only():
    days = pd.bdate_range("2000-01-03", "2009-12-31")
    rng = np.random.default_rng(2)
    calm = pd.Series(rng.normal(0, 0.005, len(days)), index=days)
    months = pd.date_range("2000-01-31", "2009-12-31", freq="ME")
    base = ex.managed_exposure(calm, months)
    wild = calm.copy()
    wild["2008-10"] *= 6
    shock = ex.managed_exposure(wild, months)
    assert np.allclose(base[:"2008-10"].dropna(), shock[:"2008-10"].dropna()) and shock["2008-11-30"] < 0.1 * base["2008-11-30"]
    assert base.dropna().between(0, 1).all() and base.isna().sum() == 60


def test_the_cushion_keeps_its_floor_unless_the_fall_exceeds_one_over_m():
    idx = pd.date_range("2000-01-31", periods=60, freq="ME")
    fall, safe = pd.Series(-0.20, index=idx), pd.Series(0.002, index=idx)
    got = ex.cushion_path(fall, safe, 0.8, 4)
    assert (got["value"] >= got["floor"]).all() and got["share"].iloc[0] == pytest.approx(0.8) and got["share"].iloc[-1] < 0.01
    crash = fall.copy() * 0
    crash.iloc[0] = -0.5
    assert ex.cushion_path(crash, safe, 0.8, 4)["value"].iloc[0] < 0.8
    up_down = pd.Series([0.1] * 30 + [-0.15] * 30, index=idx)
    ratchet = ex.cushion_path(up_down, safe, 0.8, 4, ratchet=True)["value"]
    assert (ratchet / ratchet.cummax()).min() >= 0.8 - 1e-9 > (ex.cushion_path(up_down, safe, 0.8, 4)["value"].pipe(lambda v: v / v.cummax())).min()


def test_kelly_by_hand():
    x = np.tile([0.03, -0.01], 50)                                            # moyenne 0,01 ; variance 0,0004 × 100/99
    full = 0.01 / x.var(ddof=1)
    assert ex.kelly_share(x, cap=None) == pytest.approx(full) and ex.kelly_share(x) == 1
    t = 0.01 / (x.std(ddof=1) / 10)
    assert ex.kelly_share(x, 0.95, None) == pytest.approx(full * (1 - 1.644854 / t), rel=1e-6)
    assert ex.kelly_share(-x) == 0


def test_the_prudent_kelly_grows_faster_when_the_mean_is_barely_known():
    rng = np.random.default_rng(3)
    mu, sd = 0.004, 0.045
    grow = lambda f: f * mu - f * f * sd * sd / 2
    shares = np.array([[ex.kelly_share(x, c, None) for c in (0.5, 0.75)] for x in rng.normal(mu, sd, (400, 60))])
    assert grow(shares[:, 1]).mean() > grow(shares[:, 0]).mean()


def test_online_rules_start_equal_follow_the_winner_and_keep_their_guarantee():
    rng = np.random.default_rng(4)
    R = pd.DataFrame(rng.normal([0.012, 0.0, 0.004], 0.04, (400, 3)), columns=list("abc"))
    for W in (ow.universal_weights(R), ow.gradient_weights(R)):
        assert W.iloc[0].to_numpy() == pytest.approx([1 / 3] * 3, abs=0.02) and W.sum(axis=1).to_numpy() == pytest.approx(1) and W["a"].iloc[-1] > 0.36
    best = max(float(np.log1p(R.to_numpy() @ w).sum()) for w in rng.dirichlet(np.ones(3), 3000))
    ours = float(np.log1p((R * ow.universal_weights(R)).sum(axis=1)).sum())
    assert ours >= best - 2 * np.log(401)                                      # borne de Cover : (n - 1) log(T + 1)
    cut = ow.gradient_weights(R.iloc[:100])
    assert np.allclose(cut, ow.gradient_weights(R).iloc[:100])


def test_net_factors_by_hand():
    share = loc.Asset(growth=0.06, pea=True)
    gain = 1.06 ** 10 - 1
    assert loc.net_factor(share, "pea", 10) == pytest.approx(1 + gain * (1 - 0.186))
    assert loc.net_factor(share, "cto", 10) == pytest.approx(1 + gain * (1 - 0.314))
    assert loc.net_factor(loc.Asset(0.0, 0.05), "cto", 1) == pytest.approx(1 + 0.05 * 0.686)
    euro = 0.03 * (1 - 0.172)
    grown = (1 + euro) ** 10 - 1
    assert loc.net_factor(loc.Asset(0.0, 0.03, euro=True), "av", 10) == pytest.approx(1 + grown * (1 - 0.075))


def test_location_respects_ceilings_and_eligibility_and_beats_the_opposite():
    assets = {"actions": loc.Asset(0.05, 0.02, pea=True), "obligations": loc.Asset(0.0, 0.03), "euro": loc.Asset(0.0, 0.025, euro=True)}
    target = {"actions": 200_000.0, "obligations": 50_000.0, "euro": 50_000.0}
    got = loc.locate(assets, target, 10, {"pea": 1e6, "cto": 1e6, "av": 100_000.0})
    p = got["placement"]
    assert p.loc["actions", "pea"] == pytest.approx(150_000) and p.loc["obligations", "pea"] == 0 and p.loc["euro", "av"] == pytest.approx(50_000)
    assert p.sum(axis=1).to_dict() == pytest.approx(target) and p["av"].sum() <= 100_000 + 1e-6 and got["net"] > got["net_worst"]
    assert loc.annual_gain(1.1 ** 2, 1.0, 2) == pytest.approx(0.1)
    with pytest.raises(ValueError):
        loc.locate(assets, target, 10, {"pea": 150_000.0, "cto": 1e6})


def test_glides_by_hand():
    one = np.ones(1)
    assert [float(hz.age_glide(0.75, 0.35)(y, 5, one)[0]) for y in range(5)] == pytest.approx([0.75, 0.65, 0.55, 0.45, 0.35])
    g = hz.guarded_glide(0.75, 0.35)
    assert [float(g(0, 5, np.array([r]))[0]) for r in (0.7, 1.0, 1.3)] == pytest.approx([0.95, 0.75, 0.55])
    final, share = hz.accumulate(np.full((1, 3), 0.1), np.zeros((1, 3)), hz.fixed_glide(1.0))
    assert final[0] == pytest.approx(1.1 + 1.21 + 1.331) and share[0] == 1


def test_withdrawals_by_hand():
    zero = np.zeros((1, 25))
    got = hz.withdraw(zero, zero, 0.04)
    assert not got["ruined"][0] and got["final"][0] == pytest.approx(0, abs=1e-12)
    assert hz.withdraw(zero, zero, 0.041)["ruined"][0]
    guard = hz.withdraw(zero, zero, 0.05, guard=True)["spending"][0]
    # 0,05 / capital dépasse 0,06 quand le capital passe sous 0,8333 : après 4 retraits (0,80), donc à la 5e année
    assert guard[:4] == pytest.approx([0.05] * 4) and guard[4] == pytest.approx(0.045)
    boom = hz.withdraw(np.full((1, 5), 0.5), np.full((1, 5), 0.5), 0.05, guard=True)["spending"][0]
    assert boom[1] == pytest.approx(0.055)
    price = np.full((1, 3), 0.10)                                             # année de perte : pas de revalorisation, soit -1/11 en réel
    froze = hz.withdraw(np.full((1, 3), -0.12), np.full((1, 3), -0.12), 0.05, guard=True, inflation=price)["spending"][0]
    assert froze[1] == pytest.approx(0.05 / 1.1)


def test_a_par_bond_earns_its_yield_when_rates_do_not_move():
    assert hz.bond_returns(np.array([0.04, 0.04])) == pytest.approx([0.04])
    # 4 % puis 5 % : 0,04 + 0,04 × 7,107822 + 0,644609 - 1
    assert hz.bond_returns(np.array([0.04, 0.05])) == pytest.approx([-0.0310782], abs=1e-6)
