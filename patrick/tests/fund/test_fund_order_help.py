"""AM1 (règle qui bloque, quantité qui passerait) et AM3 (effet d'une suppression)."""
from __future__ import annotations

import fund_support as fs
import pytest

from patrick.fund import service, store


@pytest.fixture(autouse=True)
def _quotes(monkeypatch):
    fs.install(monkeypatch)


@pytest.fixture
def sid(conn):
    return store.create_strategy(conn, "A", "CTO", 100_000, "2026-01-05")


def _req(sid, **kw):
    return {"strategy_id": sid, "instrument_kind": "equity", "symbol": "MC.PA", "side": "long", "quantity": 3, "date": "2026-01-07", **kw}


def _edge(conn, req, step=1.0):
    """La quantité proposée passe, la suivante non."""
    q = service.quote(conn, req, today=fs.TODAY)
    best = q["max_quantity"]
    if best:
        assert service.quote(conn, {**req, "quantity": best, "fee_seed": q["preview"]["fees"]["seed"]}, today=fs.TODAY)["ok"]
    assert not service.quote(conn, {**req, "quantity": best + step, "fee_seed": q["preview"]["fees"]["seed"]}, today=fs.TODAY)["ok"]
    return q


@pytest.mark.parametrize("asked", [130, 1_000, 5_000_000])
def test_too_large_an_order_names_the_rule_and_the_quantity_that_fits(conn, sid, asked):
    q = _edge(conn, _req(sid, quantity=asked, position_id="pos_0123456789"))
    assert q["details"][0]["rule"] == "funds" and q["details"][0]["message"] == q["blocking"][0]
    assert 110 <= q["max_quantity"] < 130


def test_a_later_order_limits_an_earlier_one(conn, sid):
    service.place_order(conn, _req(sid, quantity=60, date="2026-01-12"), today=fs.TODAY)
    q = _edge(conn, _req(sid, quantity=100, date="2026-01-07", position_id="pos_0123456789"))
    assert 60 < q["max_quantity"] < 70


def test_selling_too_much_offers_what_is_held(conn, sid):
    pos = service.place_order(conn, _req(sid, quantity=7), today=fs.TODAY)["preview"]["position_id"]
    q = service.quote(conn, {"strategy_id": sid, "action": "reduce", "position_id": pos, "quantity": 50, "date": "2026-01-08"}, today=fs.TODAY)
    assert q["details"][0]["rule"] == "oversell" and q["max_quantity"] == 7


def test_cfd_size_is_not_whole(conn, sid):
    q = service.quote(conn, _req(sid, instrument_kind="cfd", symbol="^GSPC", quantity=500, spec={"leverage": 5}), today=fs.TODAY)
    assert q["max_quantity"] and q["max_quantity"] % 1 and 50 < q["max_quantity"] < 100


def test_a_rule_that_size_cannot_fix_offers_no_quantity(conn, sid):
    q = service.quote(conn, _req(sid, side="short", quantity=10_000), today=fs.TODAY)
    assert "short_cash" in [d["rule"] for d in q["details"]] and q["max_quantity"] is None


def test_an_accepted_order_costs_no_extra_replay(conn, sid, monkeypatch):
    calls, real = [], service.engine.simulate
    monkeypatch.setattr(service.engine, "simulate", lambda *a, **k: calls.append(1) or real(*a, **k))
    assert service.quote(conn, _req(sid), today=fs.TODAY)["max_quantity"] is None
    assert len(calls) == 1


def test_deletion_effect_is_what_the_deletion_then_does(conn, sid):
    pos = service.place_order(conn, _req(sid, quantity=20), today=fs.TODAY)["preview"]["position_id"]
    service.place_order(conn, _req(sid, symbol="TTE.PA", quantity=10), today=fs.TODAY)
    effect = service.deletion_effect(conn, pos, today=fs.TODAY)
    strategy = store.get_strategy(conn, sid)
    assert effect["nav_before"] == service.strategy_snapshot(conn, strategy, fs.TODAY)["kpis"]["nav"]
    assert effect["n_orders"] == 1 and effect["new_problems"] == [] and len(store.list_orders(conn, sid)) == 2     # rien n'est écrit
    store.delete_position(conn, pos)
    assert effect["nav_after"] == service.strategy_snapshot(conn, strategy, fs.TODAY)["kpis"]["nav"] != effect["nav_before"]


def test_deleting_a_gain_that_paid_a_later_order_is_said(conn):
    sid = store.create_strategy(conn, "B", "CTO", 10_000, "2026-01-05")
    pos = service.place_order(conn, _req(sid, quantity=10, price=100, date="2026-01-06"), today=fs.TODAY)["preview"]["position_id"]
    service.place_order(conn, {"strategy_id": sid, "action": "close", "position_id": pos, "price": 900, "date": "2026-01-07"}, today=fs.TODAY)
    service.place_order(conn, _req(sid, quantity=18, date="2026-01-08"), today=fs.TODAY)
    problems = service.deletion_effect(conn, pos, today=fs.TODAY)["new_problems"]
    assert len(problems) == 1 and "insuffisantes le 2026-01-08" in problems[0]
    with pytest.raises(store.FundError, match="introuvable"):
        service.deletion_effect(conn, "pos_ffffffffff", today=fs.TODAY)
