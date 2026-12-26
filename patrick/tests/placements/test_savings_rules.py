"""AL11, AL12, AL13 et AL18 : rééquilibrage, versements, enveloppes, retraits. Réponses calculées à la main, données inventées."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.placements import asset_location as loc
from patrick.placements import oos_judge as J
from patrick.placements import rebalance_rules as rb
from patrick.placements import withdrawal_rules as wd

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


def test_withdrawals_by_hand():
    zero = np.zeros((1, 25))
    got = wd.withdraw(zero, zero, 0.04)
    assert not got["ruined"][0] and got["final"][0] == pytest.approx(0, abs=1e-12)
    assert wd.withdraw(zero, zero, 0.041)["ruined"][0]
    guard = wd.withdraw(zero, zero, 0.05, guard=True)["spending"][0]
    # 0,05 / capital dépasse 0,06 quand le capital passe sous 0,8333 : après 4 retraits (0,80), donc à la 5e année
    assert guard[:4] == pytest.approx([0.05] * 4) and guard[4] == pytest.approx(0.045)
    boom = wd.withdraw(np.full((1, 5), 0.5), np.full((1, 5), 0.5), 0.05, guard=True)["spending"][0]
    assert boom[1] == pytest.approx(0.055)
    price = np.full((1, 3), 0.10)                                             # année de perte : pas de revalorisation, soit -1/11 en réel
    froze = wd.withdraw(np.full((1, 3), -0.12), np.full((1, 3), -0.12), 0.05, guard=True, inflation=price)["spending"][0]
    assert froze[1] == pytest.approx(0.05 / 1.1)
