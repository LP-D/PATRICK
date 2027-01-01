"""Lot L, saisie et affichages : doublons (AM33), valeurs proposées (AM32), âge du taux de change (CO33), rendement sous un an (AM34),
raison d'un taux interne introuvable (CO34). Comptes et cours inventés."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.wealth import entry, ledger, performance
from patrick.wealth import prices as wealth_prices


def _mv(i=None, **kw):
    out = ledger.normalize_movement(kw)
    out["movement_id"] = i
    return out


BUY = {"kind": "buy", "symbol": "FIC.PA", "quantity": 3, "price": 50}


# ---- AM33
def test_the_same_movement_typed_twice_is_reported_with_its_distance_in_days():
    held = [_mv(1, ts="2025-03-03", **BUY), _mv(2, ts="2025-01-03", **BUY)]
    found = entry.find_duplicates(held, _mv(ts="2025-03-03", **BUY))
    assert [(d["movement_id"], d["days"]) for d in found] == [(1, 0)]
    near = entry.find_duplicates(held, _mv(ts="2025-03-07", **BUY))
    assert [(d["movement_id"], d["days"]) for d in near] == [(1, 4)]


def test_another_quantity_amount_or_a_monthly_payment_is_not_a_duplicate():
    held = [_mv(1, ts="2025-03-03", **BUY), _mv(2, ts="2025-03-01", kind="deposit", amount=200)]
    assert entry.find_duplicates(held, _mv(ts="2025-03-03", **{**BUY, "quantity": 4})) == []
    assert entry.find_duplicates(held, _mv(ts="2025-04-01", kind="deposit", amount=200)) == []
    assert entry.find_duplicates(held, _mv(ts="2025-03-02", kind="deposit", amount=201)) == []


def test_identical_rows_already_in_the_ledger_are_flagged_after_the_first():
    held = [_mv(1, ts="2025-03-03", **BUY), _mv(2, ts="2025-03-03", **BUY), _mv(3, ts="2025-03-04", **BUY)]
    assert entry.duplicate_ids(held) == {2}


# ---- AM32
def test_the_last_trade_of_each_symbol_is_offered_for_a_new_entry():
    held = [_mv(1, ts="2025-01-03", **BUY), _mv(2, ts="2025-02-03", **{**BUY, "price": 55, "fees": 1.5}),
            _mv(3, ts="2025-02-10", kind="sell", symbol="FIC.PA", quantity=1, price=60),
            _mv(4, ts="2025-02-11", kind="deposit", amount=10)]
    last = entry.last_trades(held)
    assert last["FIC.PA|buy"] == {"ts": "2025-02-03", "quantity": 3.0, "price": 55.0, "fees": 1.5, "rate": None, "maturity": None}
    assert last["FIC.PA|sell"]["ts"] == "2025-02-10"
    assert set(last) == {"FIC.PA|buy", "FIC.PA|sell"}


# ---- CO33
def _provider(monkeypatch, series):
    monkeypatch.setattr(wealth_prices, "fetch_latest", lambda symbol, **kw: series.get(symbol))

    class NoLake:
        def exists(self, key):
            return False
    return wealth_prices.make_provider(NoLake())


def test_a_foreign_quote_says_how_old_its_exchange_rate_is(monkeypatch):
    days = pd.bdate_range("2025-03-03", periods=5)                      # lundi -> vendredi
    get = _provider(monkeypatch, {"FIC": pd.Series(110.0, index=days), "EURUSD=X": pd.Series(1.1, index=days[:2])})
    s = get("FIC")
    assert s.iloc[-1] == pytest.approx(100.0)
    assert s.attrs["fx"] == {"pair": "EURUSD=X", "rate_date": "2025-03-04", "quote_date": "2025-03-07", "age_days": 3,
                             "dropped": 0, "first_rate": "2025-03-03"}
    row = performance.holdings_table([_mv(1, ts="2025-03-03", kind="buy", symbol="FIC", quantity=1, price=90)], get,
                                     as_of="2025-03-07")["rows"][0]
    assert row["fx_age_days"] == 3 and row["fx_rate_date"] == "2025-03-04"


def test_a_rate_of_the_same_day_and_a_euro_quote_have_no_age_to_report(monkeypatch):
    days = pd.bdate_range("2025-03-03", periods=5)
    get = _provider(monkeypatch, {"FIC": pd.Series(110.0, index=days), "FIC.PA": pd.Series(10.0, index=days),
                                  "EURUSD=X": pd.Series(1.1, index=days)})
    assert get("FIC").attrs["fx"]["age_days"] == 0
    assert "fx" not in get("FIC.PA").attrs


def test_a_quote_older_than_every_known_rate_is_flagged_as_using_a_later_rate(monkeypatch):
    days = pd.bdate_range("2025-03-03", periods=5)
    get = _provider(monkeypatch, {"FIC": pd.Series(110.0, index=days[:2]), "EURUSD=X": pd.Series(1.1, index=days[3:])})
    assert get("FIC").attrs["fx"]["age_days"] == -2


def test_quotes_before_the_first_known_rate_are_left_out_not_converted_at_a_later_one(monkeypatch):
    """RP1 : 110 $ le lundi ne valent pas 100 € parce que le premier taux connu, celui du mercredi, vaut 1,10."""
    days = pd.bdate_range("2025-03-03", periods=5)
    get = _provider(monkeypatch, {"FIC": pd.Series(110.0, index=days), "EURUSD=X": pd.Series(1.1, index=days[2:])})
    s = get("FIC")
    assert list(s.index) == list(days[2:]) and s.tolist() == pytest.approx([100.0] * 3)
    assert s.attrs["fx"]["age_days"] == 0 and s.attrs["fx"]["dropped"] == 2 and s.attrs["fx"]["first_rate"] == "2025-03-05"


def test_when_no_quote_has_a_rate_only_the_last_one_is_kept_and_flagged(monkeypatch):
    days = pd.bdate_range("2025-03-03", periods=5)
    get = _provider(monkeypatch, {"FIC": pd.Series(110.0, index=days[:3]), "EURUSD=X": pd.Series(1.1, index=days[3:])})
    s = get("FIC")
    assert list(s.index) == [days[2]] and s.attrs["fx"]["age_days"] == -1


# ---- AM34
def _account(n_days):
    days = pd.bdate_range("2023-01-02", periods=n_days)
    prices = performance.dict_price_provider({"FIC.PA": pd.Series(np.linspace(100, 110, n_days), index=days)})
    mvs = [_mv(1, ts="2023-01-02", kind="deposit", amount=1000),
           _mv(2, ts="2023-01-02", kind="buy", symbol="FIC.PA", quantity=10, price=100)]
    return performance.performance_summary(mvs, prices, end=days[-1])


def test_under_one_year_the_return_is_not_annualised():
    p = _account(60)
    assert p["twr"] == pytest.approx(0.10) and p["twr_annualized"] is None
    assert p["xirr"] is not None and p["xirr"] > 0.4                      # le taux annuel existe mais extrapole
    assert p["annualizable"] is False and p["xirr_period"] == pytest.approx(0.10, abs=1e-6)


def test_after_one_year_both_annual_rates_are_shown():
    p = _account(540)
    assert p["annualizable"] is True and p["twr_annualized"] == pytest.approx(1.10 ** (252 / 539) - 1)


# ---- CO34
@pytest.mark.parametrize(("flows", "reason"), [
    ([("2024-01-01", -100)], "too_few"),
    ([("2024-01-01", -100), ("2025-01-01", 0)], "no_inflow"),
    ([("2024-01-01", 100), ("2025-01-01", 50)], "no_outflow"),
    ([("2024-01-01", -100), ("2024-01-01", 120)], "same_day"),
    ([("2024-01-01", -100), ("2024-01-02", 120)], "too_high"),
    ([("2024-01-01", -100), ("2024-01-10", 1)], "too_low"),
    ([("2024-01-01", -100), ("2025-01-01", 110)], None),
])
def test_a_missing_internal_rate_gives_its_reason(flows, reason):
    assert performance.xirr_reason(flows) == reason
    assert (performance.xirr(flows) is None) == (reason is not None)


def test_the_summary_carries_the_reason():
    p = performance.performance_summary([_mv(1, ts="2024-01-02", kind="dividend", amount=5)], lambda s: None, end="2024-02-01")
    assert p["xirr"] is None and p["xirr_reason"] == "too_few"
