"""Ticket (vague 4) : taille déduite d'une perte acceptée (IM3), répartition avant et après (AF1), ordre recopié (IM2)."""
from __future__ import annotations

import fund_support as fs
import pytest
from fastapi.testclient import TestClient

from patrick.fund import engine, prices, service, store
from patrick.webapp.app import app


@pytest.fixture(autouse=True)
def _quotes(monkeypatch):
    fs.install(monkeypatch)


@pytest.fixture
def sid(conn):
    return store.create_strategy(conn, "Essai", "CTO", 100_000, "2026-01-05")


def _req(sid, **kw):
    return {"strategy_id": sid, "instrument_kind": "equity", "symbol": "MC.PA", "side": "long", "date": "2026-01-07", **kw}


def _loss(preview, level, mult=1.0):
    p = preview
    return p["quantity"] * abs(p["price"] - level) * mult * p["fx_rate"] + 2 * p["fees"]["total"]


@pytest.mark.parametrize(("kw", "level", "mult", "step"), [
    ({"loss_stop": 700}, 700, 1, 1),
    ({"symbol": "AAPL", "loss_stop": 200}, 200, 1, 1),                                                          # devise : converti en euros
    ({"instrument_kind": "cfd", "symbol": "^GSPC", "spec": {"stop": 5900, "leverage": 5}}, 5900, 1, None),
    ({"instrument_kind": "cfd", "symbol": "^GSPC", "side": "short", "spec": {"stop": 6900, "leverage": 5}}, 6900, 1, None),
    ({"instrument_kind": "future", "symbol": None, "spec": {"root": "ES", "year": 2026, "month": 12, "stop": 6400}}, 6400, 50, 1),
])
def test_size_from_an_accepted_loss_is_the_largest_that_fits(conn, sid, kw, level, mult, step):
    budget = 9000
    q = service.quote(conn, _req(sid, max_loss=budget, position_id="pos_0123456789", **kw), today=fs.TODAY)
    p = q["preview"]
    assert p is not None, q["blocking"]
    assert p["planned_loss"] == pytest.approx(_loss(p, level, mult)) and p["planned_loss"] <= budget + 1e-6
    bigger = p["quantity"] + (step or p["quantity"] * 0.002)
    q2 = service.quote(conn, _req(sid, quantity=bigger, position_id="pos_0123456789", **kw), today=fs.TODAY)
    assert _loss(q2["preview"], level, mult) > budget


@pytest.mark.parametrize("rate", [0.0, 0.0072, 0.00732, 0.02])
def test_size_from_a_loss_never_stops_one_unit_short(rate):
    """Les frais dépendent d'un tirage propre au fonds. Le saut vers le bas retirait ceux de la taille refusée, plus élevés : 2 fonds sur 150
    recevaient 112 titres quand 113 tenaient dans la perte acceptée."""
    def fees(q):
        return round(q * 778.5 * rate / 10, 2)

    def loss(q):
        return q * 78.5 + 2 * fees(q)

    for budget in range(500, 12_000, 7):
        n = service._size_from_loss(budget, 78.5, fees, True)
        assert (n == 0 or loss(n) <= budget + 1e-9) and loss(n + 1) > budget, budget


def test_a_typed_quantity_wins_and_its_loss_is_shown(conn, sid):
    p = service.quote(conn, _req(sid, quantity=3, max_loss=9000, loss_stop=700), today=fs.TODAY)["preview"]
    assert p["quantity"] == 3 and p["planned_loss"] == pytest.approx(_loss(p, 700))
    assert service.quote(conn, _req(sid, quantity=3), today=fs.TODAY)["preview"]["planned_loss"] is None


def test_an_impossible_loss_is_refused_with_its_reason(conn, sid):
    assert "cours de sortie" in service.quote(conn, _req(sid, max_loss=500), today=fs.TODAY)["blocking"][0]
    assert "stop sous le prix" in service.quote(conn, _req(sid, max_loss=500, loss_stop=5000), today=fs.TODAY)["blocking"][0]
    assert "une seule unité perdrait" in service.quote(conn, _req(sid, max_loss=5, loss_stop=700), today=fs.TODAY)["blocking"][0]


def test_allocation_before_is_what_the_fund_holds_without_the_order(conn, sid):
    service.place_order(conn, _req(sid, symbol="TTE.PA", quantity=100), today=fs.TODAY)
    service.place_order(conn, _req(sid, instrument_kind="cfd", symbol="^GSPC", quantity=2, spec={"leverage": 5}), today=fs.TODAY)
    strategy = store.get_strategy(conn, sid)
    orders = store.list_orders(conn, sid)
    alone = engine.simulate(strategy, orders, prices.build_market(conn, orders, "EUR", opened_on="2026-01-05")[0], end=fs.TODAY)
    a = service.quote(conn, _req(sid, quantity=20), today=fs.TODAY)["preview"]["allocation"]
    before, after = ({x["symbol"]: x["value"] for x in a[k]} for k in ("before", "after"))
    assert set(before) == {"TTE.PA", "^GSPC", None} and set(after) == {*before, "MC.PA"}
    assert before[None] == pytest.approx(alone.daily["buying_power"].iloc[-1])
    assert sum(before.values()) == pytest.approx(alone.daily["nav"].iloc[-1])
    assert after["TTE.PA"] == before["TTE.PA"] and after["^GSPC"] == before["^GSPC"]
    pos = service.place_order(conn, _req(sid, quantity=5), today=fs.TODAY)["preview"]["position_id"]
    q = service.quote(conn, {"strategy_id": sid, "action": "increase", "position_id": pos, "quantity": 1, "date": "2026-01-08"}, today=fs.TODAY)
    assert q["preview"]["allocation"] is None                                      # seulement pour une ouverture


def test_a_past_order_is_copied_without_date_price_or_fees(conn, sid):
    service.place_order(conn, _req(sid, quantity=4, price=650, fees_mode="manual", fees=3), today=fs.TODAY)
    service.place_order(conn, _req(sid, instrument_kind="cfd", symbol="^GSPC", quantity=1.5, side="short", spec={"leverage": 7, "stop": 9000}), today=fs.TODAY)
    fut = service.place_order(conn, _req(sid, instrument_kind="future", symbol=None, quantity=1, spec={"root": "ES", "year": 2026, "month": 12}), today=fs.TODAY)
    service.place_order(conn, {"strategy_id": sid, "action": "close", "position_id": fut["preview"]["position_id"], "date": "2026-01-08"}, today=fs.TODAY)
    ids = [o["order_id"] for o in store.list_orders(conn, sid)]
    share, cfd, future, closing = (service.order_template(conn, i) for i in sorted(ids))
    assert share == {"strategy_id": sid, "instrument_kind": "equity", "side": "long", "copied_from": "2026-01-07", "symbol": "MC.PA", "quantity": 4}
    assert (cfd["units"], cfd["leverage"], cfd["stop"], cfd["side"]) == (1.5, 7, 9000, "short")
    assert (future["root"], future["contract"], future["contracts"]) == ("ES", "2026-12", 1)
    assert closing is None and service.order_template(conn, 10_000) is None


def test_the_ticket_page_carries_the_copied_order(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "patrick.db"))
    fs.freeze_today(monkeypatch)
    client = TestClient(app)
    sid, other = fs.make_strategy(client), fs.make_strategy(client, "Autre")
    order_id = client.get(f"/api/fund/strategies/{sid}/detail").json()["orders"]
    assert order_id == []
    fs.place(client, sid)
    order_id = client.get(f"/api/fund/strategies/{sid}/detail").json()["orders"][0]["order_id"]
    html = client.get(f"/simulate?strategy={other}&copie={order_id}").text
    assert fs.json_script(html, "ticket-prefill")["quantity"] == 4
    assert f'<option value="{sid}" data-opened="2026-01-05" selected>' in html
    for url in ("/simulate", "/simulate?copie=999"):
        assert 'id="ticket-prefill"' not in client.get(url).text
