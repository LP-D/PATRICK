"""Habitudes d'investissement (`wealth/behaviour.py`) : comptes, titres et cours inventés, chaque chiffre se refait à la main."""
from __future__ import annotations

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from patrick.wealth import behaviour, ledger

DAYS = pd.date_range("2022-01-03", "2025-12-31")
TODAY = "2025-12-31"


def _mvs(*rows) -> list[dict]:
    out = []
    for i, kw in enumerate(rows):
        out.append({**ledger.normalize_movement(kw), "movement_id": i})
    return out


def _flat(**levels):
    """Cours constant, sauf un saut au 1er janvier 2024 : `A=(100, 150)`."""
    table = {s: pd.Series([a if d < pd.Timestamp("2024-01-01") else b for d in DAYS], index=DAYS, dtype=float) for s, (a, b) in levels.items()}
    return table.get


def _buy(symbol, ts="2023-01-02", quantity=10, price=100, **kw):
    return {"ts": ts, "kind": "buy", "symbol": symbol, "quantity": quantity, "price": price, **kw}


def _sell(symbol, ts, price, quantity=10, **kw):
    return {"ts": ts, "kind": "sell", "symbol": symbol, "quantity": quantity, "price": price, **kw}


def test_shares_of_gains_and_losses_follow_odean():
    """Un jour de vente, quatre titres : un gagnant vendu sur trois, l'unique perdant gardé."""
    prices = _flat(A=(100, 150), B=(100, 120), C=(100, 110), D=(100, 70))
    out = behaviour.habits([({}, _mvs(_buy("A"), _buy("B"), _buy("C"), _buy("D"), _sell("A", "2024-06-03", 150)))], prices, TODAY)["disposition"]
    assert (out["gains_share"], out["losses_share"]) == (pytest.approx(1 / 3), 0.0)
    assert out["gap"] == pytest.approx(1 / 3) and out["ci95"] is None and (out["n_days"], out["n_gains"], out["n_losses"]) == (1, 1, 0)


def test_an_investor_who_always_sells_winners_shows_a_gap_above_zero_and_a_balanced_one_does_not():
    always = behaviour.disposition([(1, 2, 0, 3)] * 12)
    assert always["ci95"][0] > 0 and always["gap"] == pytest.approx(1 / 3)
    even = behaviour.disposition([(1, 2, 0, 3), (0, 3, 1, 2)] * 10)
    assert even["gap"] == pytest.approx(0) and even["ci95"][0] < 0 < even["ci95"][1]
    assert behaviour.disposition([])["gap"] is None


def test_what_followed_each_order_one_year_later():
    prices = _flat(A=(100, 150), B=(100, 80))
    mvs = _mvs(_buy("A"), _buy("B"), _sell("A", "2023-06-01", 101), _sell("B", "2023-06-01", 99), _buy("A", "2025-06-02", price=150))
    seen = behaviour.habits([({}, mvs)], prices, TODAY)["aftermath"]
    assert seen["winners"] == {"n": 1, "mean": pytest.approx(0.5)} and seen["losers"] == {"n": 1, "mean": pytest.approx(-0.2)}
    assert seen["bought"]["n"] == 2 and seen["ci95"] is None                       # achats du 02/01/2023, le jour du saut non compris ; 2025 : pas d'an de recul


def test_the_bought_minus_sold_gap_resamples_months():
    trades = [{"month": f"2022-{m:02d}", "side": side, "won": True, "after": after} for m in range(1, 13) for side, after in (("buy", 0.02), ("sell", 0.10))]
    seen = behaviour.aftermath(trades)
    assert seen["gap"] == pytest.approx(-0.08) and seen["ci95"] == [pytest.approx(-0.08)] * 2


def test_holding_periods_match_the_oldest_lot_first_and_survive_a_split():
    mvs = _mvs(_buy("A", "2023-01-01"), _buy("A", "2023-07-01", price=300))
    split = {"ts": "2023-08-01", "kind": "split", "symbol": "A", "new_symbol": None, "ratio": 2.0, "cost_share": 0.0, "cash_per_share": 0.0, "movement_id": None}
    mvs += [split, *_mvs(_sell("A", "2024-01-01", 60, quantity=30))]
    assert behaviour._holding_periods(mvs) == [(True, 365.0, 1200.0), (False, 184.0, 600.0)]


def test_turnover_and_fees_are_per_year_of_the_average_value():
    prices = _flat(A=(100, 100), B=(100, 100))
    mvs = _mvs(_buy("A", "2024-01-01", fees=2), _sell("A", "2025-01-01", 100, quantity=5, fees=3), _buy("B", "2025-01-01", quantity=5))
    out = behaviour.habits([({}, mvs)], prices, TODAY)
    years = 730 / 365.25
    assert out["fees"] == 5 and out["turnover"] == pytest.approx(497 / 1000 / years, rel=0.01) and out["fees_rate"] == pytest.approx(5 / 1000 / years, rel=0.01)


def test_bonds_and_accounts_without_orders_are_left_out():
    bond = _buy("OAT", quantity=1000, price=0.9, rate=0.02, maturity="2030-01-01")
    assert behaviour.habits([({}, _mvs(bond)), ({}, [])], _flat(), TODAY) is None
    with_bond = behaviour.habits([({}, _mvs(bond, _buy("A"), _sell("A", "2023-06-01", 110)))], _flat(A=(100, 100)), TODAY)
    assert with_bond["disposition"]["n_gains"] == 1 and with_bond["disposition"]["gains_share"] == 1.0


def test_the_page_block(monkeypatch):
    from patrick.tracking import db
    from patrick.webapp.app import app
    from patrick.webapp.routes import wealth as routes
    monkeypatch.setattr(routes, "price_provider", lambda: _flat(A=(100, 150)))
    conn = db.connect()
    account = ledger.create_account(conn, "Compte test", "CTO")
    for raw in (_buy("A"), _sell("A", "2024-06-03", 150, quantity=4)):
        ledger.add_movement(conn, account, raw)
    conn.close()
    client = TestClient(app)
    html = client.get("/fragments/wealth-habits", params={"account": account}).text
    assert "Habitudes d'investissement" in html.replace("&#39;", "'") and "il en faut 10" in html
    assert "Habitudes" in client.get("/fragments/wealth-habits").text
    assert client.get("/fragments/wealth-habits", params={"account": "inconnu"}).status_code == 404
    assert "/fragments/wealth-habits?account=" in client.get(f"/patrimoine/comptes/{account}").text
