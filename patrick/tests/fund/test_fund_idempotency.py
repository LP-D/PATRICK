"""CO4 : le même envoi répété n'écrit qu'un ordre."""
from __future__ import annotations

import datetime as dt
import sqlite3
import threading

import fund_support as fs
import pandas as pd
import pytest

from patrick.fund import limit_orders, service, store


@pytest.fixture(autouse=True)
def _quotes(monkeypatch):
    fs.install(monkeypatch)


@pytest.fixture
def sid(conn):
    return store.create_strategy(conn, "A", "CTO", 100_000, "2026-01-05")


def _req(sid, **kw):
    return {"strategy_id": sid, "instrument_kind": "equity", "symbol": "MC.PA", "side": "long", "quantity": 3, "date": "2026-01-07",
            "request_id": "envoi-0001", **kw}


def test_same_request_twice_writes_one_line_and_returns_the_first_answer(conn, sid):
    first = service.place_order(conn, _req(sid), today=fs.TODAY)
    second = service.place_order(conn, _req(sid), today=fs.TODAY)
    assert second["order_id"] == first["order_id"] and second["repeated"] is True and "repeated" not in first
    assert len(store.list_orders(conn, sid)) == 1


def test_an_increase_is_protected_too(conn, sid):
    pos = service.place_order(conn, _req(sid), today=fs.TODAY)["preview"]["position_id"]
    more = {"strategy_id": sid, "action": "increase", "position_id": pos, "quantity": 2, "date": "2026-01-08", "request_id": "envoi-0002"}
    for _ in range(3):
        service.place_order(conn, more, today=fs.TODAY)
    assert [o["quantity"] for o in store.list_orders(conn, sid)] == [3, 2]


def test_same_key_with_other_content_is_refused(conn, sid):
    service.place_order(conn, _req(sid), today=fs.TODAY)
    with pytest.raises(store.FundError, match="autre contenu"):
        service.place_order(conn, _req(sid, quantity=4), today=fs.TODAY)
    assert len(store.list_orders(conn, sid)) == 1


def test_without_a_key_nothing_changes(conn, sid):
    for _ in range(2):
        service.place_order(conn, _req(sid, request_id=None), today=fs.TODAY)
    assert len(store.list_orders(conn, sid)) == 2


def test_a_refused_order_leaves_no_key(conn, sid):
    with pytest.raises(service.FundRuleError):
        service.place_order(conn, _req(sid, quantity=100_000), today=fs.TODAY)
    assert conn.execute("SELECT COUNT(*) FROM fund_request").fetchone()[0] == 0


def test_bad_key_is_refused(conn, sid):
    with pytest.raises(store.FundError, match="identifiant d'envoi"):
        service.place_order(conn, _req(sid, request_id="x"), today=fs.TODAY)


def test_two_connections_at_once_write_one_line(conn, sid, monkeypatch):
    """Deux processus : le verrou en mémoire ne les sépare pas, la clé primaire si."""
    import contextlib
    monkeypatch.setattr(service, "_WRITE_LOCK", contextlib.nullcontext())
    gate, out, real = threading.Barrier(2, timeout=20), [], service._evaluate

    def together(*a, **k):
        done = real(*a, **k)
        gate.wait()                       # les deux ont vérifié l'absence de la clé avant que l'un n'écrive
        return done
    monkeypatch.setattr(service, "_evaluate", together)

    path = conn.execute("PRAGMA database_list").fetchone()[2]

    def send():
        c = sqlite3.connect(path, timeout=30)
        try:
            out.append(service.place_order(c, _req(sid), today=fs.TODAY)["order_id"])
        finally:
            c.close()
    threads = [threading.Thread(target=send) for _ in range(2)]
    [t.start() for t in threads]
    [t.join(30) for t in threads]
    assert len(out) == 2 and out[0] == out[1]
    assert len(store.list_orders(conn, sid)) == 1


def test_limit_order_once_and_both_fills_kept(conn, sid):
    req = _req(sid, quantity=8)
    a = limit_orders.create(conn, req, 1e6, today=dt.date(2026, 1, 7))
    b = limit_orders.create(conn, req, 1e6, today=dt.date(2026, 1, 7))
    assert a["limit_id"] == b["limit_id"] and len(limit_orders.list_for(conn, sid)) == 1
    assert "request_id" not in a["request"]
    bars = pd.DataFrame({"open": 700.0, "high": 701.0, "low": 699.0, "close": 700.0, "volume": 50.0},
                        index=pd.to_datetime(["2026-01-08", "2026-01-09"]))
    limit_orders.resolve(conn, sid, today=dt.date(2026, 1, 12), bars_loader=lambda s: bars)
    assert [o["quantity"] for o in store.list_orders(conn, sid)] == [5, 3]          # deux tranches, deux ordres
