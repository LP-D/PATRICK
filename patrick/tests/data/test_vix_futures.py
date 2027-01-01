"""Contrats à terme sur le VIX (`data/sources/vix_futures.py`) et leur lecture (`analysis/volatility.py`) ; aucun réseau."""
from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd
import pytest

from patrick.analysis import volatility
from patrick.data.sources import vix_futures as vf

HEADER = "Trade Date,Futures,Open,High,Low,Close,Settle,Change,Total Volume,EFP,Open Interest\n"
TODAY = dt.date(2026, 12, 27)


@pytest.mark.parametrize(("year", "month", "day"), [(2013, 2, "2013-02-13"), (2026, 12, "2026-12-16"), (2027, 1, "2027-01-20"), (2027, 2, "2027-02-17")])
def test_expiries_follow_the_exchange_calendar(year, month, day):
    assert vf.expiry_candidates(year, month)[0].isoformat() == day


def test_a_row_without_a_settlement_uses_the_close_and_an_empty_row_is_dropped():
    df = vf.parse(HEADER + "2013-01-02,G (Feb 2013),17,18,16,17.4,0,0,10,0,100\n2013-01-03,G (Feb 2013),17,18,16,17.2,17.1,0,11,0,90\n"
                  "2013-01-04,G (Feb 2013),0,0,0,0,0,0,0,0,80\n")
    assert df["settle"].tolist() == [17.4, 17.1] and df["open_interest"].tolist() == [100, 90]


def test_a_holiday_moves_the_expiry_to_the_day_before_and_a_dead_contract_is_asked_once(monkeypatch):
    asked = []

    def get(day):
        asked.append(day.isoformat())
        return HEADER + "2019-03-19,H (Mar 2019),14,15,13,14,14.5,0,1,0,1\n" if day.isoformat() == "2019-03-19" else None
    monkeypatch.setattr(vf, "_get", get)
    for _ in range(2):
        day, df = vf.contract(2019, 3, TODAY)
        assert (day.isoformat(), df["settle"].tolist()) == ("2019-03-19", [14.5])
    assert asked == ["2019-03-20", "2019-03-19"]


def test_an_outage_serves_the_last_copy(monkeypatch):
    text = HEADER + "2026-12-24,F (Jan 2027),18,19,17,18.5,18.6,0,1,0,1\n"
    monkeypatch.setattr(vf, "_get", lambda day: text)
    vf.contract(2027, 1, TODAY)

    def down(day):
        raise vf.requests.ConnectionError("coupé")
    monkeypatch.setattr(vf, "_get", down)
    monkeypatch.setattr(vf, "LIVE_FRESH_DAYS", -1)
    assert vf.contract(2027, 1, TODAY)[1]["settle"].tolist() == [18.6]
    assert vf.contract(2027, 2, TODAY) is None


def _panel(days, level) -> pd.DataFrame:
    rows = []
    for expiry in pd.to_datetime(["2026-01-21", "2026-02-18", "2026-03-18", "2026-04-15", "2026-05-19", "2026-06-17"]):
        rows += [{"date": d, "expiry": expiry, "settle": level(i, (expiry - d).days), "volume": 1.0, "open_interest": 5.0} for i, d in enumerate(days) if d <= expiry]
    return pd.DataFrame(rows)


def test_the_curve_view_measures_the_basis_and_the_monthly_roll():
    days = pd.bdate_range("2026-01-05", "2026-03-31")
    panel = _panel(days, lambda i, left: 16.0 * 1.05 ** (left / 30))                    # +5 % par mois d'échéance
    seen = volatility.futures_view(panel, pd.Series(16.0, index=days))

    assert seen["state"] == "contango" and seen["contango_share"] == 1.0
    assert seen["roll_month"] == pytest.approx(0.05)
    assert seen["basis"] == pytest.approx(1.05 ** (15 / 30) - 1)                          # échéance du 15 avril vue le 31 mars
    assert len(seen["month_ago"]) == 4 and seen["date"] == "2026-03-31"


def test_holding_a_constant_maturity_loses_the_roll_when_the_vix_does_not_move():
    """Courbe figée : chaque jour, un contrat perd ce que son échéance se rapproche. 5 % par mois d'échéance -> environ -5 % par mois de détention."""
    days = pd.bdate_range("2026-01-05", "2026-04-30")
    const = volatility.constant_maturity(_panel(days, lambda i, left: 16.0 * 1.05 ** (left / 30)))
    months = (days[-1] - days[0]).days / 30
    assert float((1 + const["ret"].dropna()).prod()) == pytest.approx(1.05 ** -months, rel=0.01)
    assert const["ret"].isna().sum() == 1 and const["level"].to_numpy() == pytest.approx(np.full(len(const), 16.8), rel=0.01)


def test_two_contracts_are_not_enough_when_one_is_about_to_expire():
    """DN11 : le contrôle comptait tous les contrats, puis le code lisait le deuxième à plus de 5 jours, absent ici."""
    days = pd.bdate_range("2026-03-02", "2026-03-16")
    panel = _panel(days, lambda i, left: 16.0 + left / 30)
    panel = panel[panel["expiry"].isin(pd.to_datetime(["2026-03-18", "2026-04-15"]))]
    vix = pd.Series(16.0, index=days)
    assert volatility.futures_view(panel, vix) is None                                     # 2 jours et 30 jours avant l'échéance
    assert volatility.futures_view(panel[panel["date"] <= "2026-03-10"], vix)["state"] == "contango"


def test_the_best_month_is_compounded_like_the_total():
    """DN12 : sur une seule fenêtre de 21 séances, le meilleur mois et le total sont le même nombre."""
    days = pd.bdate_range("2026-01-05", periods=volatility.MONTH + 1)
    seen = volatility.futures_view(_panel(days, lambda i, left: 16.0 * 1.03 ** i), pd.Series(16.0, index=days))
    assert seen["long_best_month"] == pytest.approx(seen["long_total"]) and seen["long_total"] == pytest.approx(1.03 ** 21 - 1, rel=0.02)


def test_implied_is_compared_with_what_happened_next():
    days = pd.bdate_range("2020-01-01", periods=600)
    rng = np.random.default_rng(0)
    sd = np.where(np.arange(600) < 300, 0.01, 0.03)
    closes = pd.Series(100 * np.exp(np.cumsum(rng.normal(0, 1, 600) * sd)), index=days)
    seen = volatility.implied_vs_realized(closes, pd.Series(25.0, index=days))
    assert seen["realized"][50] < 25 < seen["realized"][400] and seen["realized"][-1] is None
    assert 0.4 < seen["above"] < 0.6 and seen["n_independent"] == seen["n"] // 21
    assert volatility.implied_vs_realized(closes[:100], pd.Series(25.0, index=days)) is None
