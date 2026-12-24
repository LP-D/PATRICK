"""IM30 : opérations sur titres. Coût total conservé, aucun gain sans espèces, valeur du compte continue le jour de l'opération."""
from __future__ import annotations

import pandas as pd
import pytest

from patrick.wealth import (
    corporate,
    gains,
    ledger,
    performance,
    schedule,
    service,
    share,
    trade,
)

DAYS = pd.bdate_range("2026-01-02", "2026-03-31")


def _flat(value: float) -> pd.Series:
    return pd.Series(value, index=DAYS)


@pytest.fixture
def acc(conn):
    account = ledger.create_account(conn, "CTO", "CTO")
    for mv in ({"ts": "2026-01-05", "kind": "deposit", "amount": 2_000},
               {"ts": "2026-01-06", "kind": "buy", "symbol": "OLD.PA", "quantity": 10, "price": 100}):
        ledger.add_movement(conn, account, mv)
    return account


def _do(conn, acc, **kw):
    return corporate.record(conn, acc, {"ts": "2026-02-10", "symbol": "OLD.PA", **kw})


def _state(conn, acc, as_of=None):
    return ledger.replay(ledger.list_movements(conn, acc), as_of=as_of)


def test_a_new_symbol_keeps_quantity_cost_and_past_result(conn, acc):
    ledger.add_movement(conn, acc, {"ts": "2026-02-02", "kind": "sell", "symbol": "OLD.PA", "quantity": 2, "price": 110})
    _do(conn, acc, kind="rename", new_symbol="new.pa", ratio=5, cash_per_share=9)             # ratio et espèces sans objet : ignorés
    st = _state(conn, acc)
    assert list(st.positions) == ["NEW.PA"] and st.positions["NEW.PA"].quantity == 8 and st.positions["NEW.PA"].cost == 800
    assert st.positions["NEW.PA"].realized == 20 and st.cash == 1_220 and st.warnings == []
    assert list(_state(conn, acc, "2026-02-09").positions) == ["OLD.PA"]


def test_a_merger_carries_the_cost_and_realizes_only_the_cash(conn, acc):
    ledger.add_movement(conn, acc, {"ts": "2026-01-07", "kind": "buy", "symbol": "NEW.PA", "quantity": 1, "price": 60})
    _do(conn, acc, kind="merger", new_symbol="NEW.PA", ratio="1,5", cash_per_share=3)
    st = _state(conn, acc)
    pos = st.positions["NEW.PA"]
    assert (pos.quantity, pos.cost, pos.realized, st.cash) == (16, 1_060, 30, 970)
    assert st.deposits == 2_000                                                                 # la soulte n'est pas un versement


def test_a_spinoff_splits_the_cost_and_a_split_leaves_it(conn, acc):
    _do(conn, acc, kind="spinoff", new_symbol="SPUN.PA", ratio=0.5, cost_share=0.2)
    _do(conn, acc, kind="split", ratio=4, ts="2026-02-20")
    st = _state(conn, acc)
    old, new = st.positions["OLD.PA"], st.positions["SPUN.PA"]
    assert (old.quantity, old.cost, new.quantity, new.cost) == (40, 800, 5, 200)
    assert old.realized == new.realized == 0 and st.cash == 1_000


def test_value_is_continuous_whatever_the_operation(conn, acc):
    """Yahoo donne un historique déjà divisé : 25 € partout pour un titre coté 100 € avant une division par quatre."""
    _do(conn, acc, kind="split", ratio=4)
    history = ledger.list_movements(conn, acc)
    for quotes in (_flat(25.0), _flat(25.0).drop(pd.Timestamp("2026-02-10")),                   # avec, ou sans cotation le jour même
                   _flat(100.0)[:"2026-02-09"]):                                                # source pas encore passée après la division
        val = performance.valuation_series(history, performance.dict_price_provider({"OLD.PA": quotes}), end="2026-02-20")
        assert val["value"].tolist() == pytest.approx([2_000] * len(val))
    held = performance.holdings_table(history, performance.dict_price_provider({"OLD.PA": _flat(25.0)}), as_of="2026-01-20")
    assert held["rows"][0]["value"] == pytest.approx(1_000) and held["rows"][0]["quantity"] == 10


def test_merger_value_and_unquoted_new_symbol(conn, acc):
    _do(conn, acc, kind="merger", new_symbol="NEW.PA", ratio=2)
    history = ledger.list_movements(conn, acc)
    for book in ({"OLD.PA": _flat(100.0), "NEW.PA": _flat(50.0)}, {"OLD.PA": _flat(100.0)}, {}):
        val = performance.valuation_series(history, performance.dict_price_provider(book), end="2026-02-20")
        assert val["value"].tolist() == pytest.approx([2_000] * len(val)), book.keys()


def test_yearly_gains_count_the_cash_and_nothing_else(conn, acc):
    prices = performance.dict_price_provider({"OLD.PA": _flat(100.0), "NEW.PA": _flat(97.0)})
    account = ledger.get_account(conn, acc)
    _do(conn, acc, kind="merger", new_symbol="NEW.PA", ratio=1, cash_per_share=3)
    row = gains.by_year([(account, ledger.list_movements(conn, acc))], prices, today="2026-03-02")[0]
    assert (row["realized"], row["latent"]) == (30, pytest.approx(-30))


def test_the_operation_comes_before_the_trades_of_the_same_day(conn, acc):
    ledger.add_movement(conn, acc, {"ts": "2026-02-10", "kind": "sell", "symbol": "NEW.PA", "quantity": 10, "price": 120})
    assert _state(conn, acc).warnings
    _do(conn, acc, kind="rename", new_symbol="NEW.PA")
    st = _state(conn, acc)
    assert st.warnings == [] and st.positions == {}


def test_preview_writes_nothing_and_says_what_changes(conn, acc):
    ledger.add_movement(conn, acc, {"ts": "2026-02-16", "kind": "sell", "symbol": "OLD.PA", "quantity": 1, "price": 100})
    out = _do(conn, acc, kind="merger", new_symbol="NEW.PA", ratio=2, cash_per_share=1, preview=True)
    assert corporate.list_actions(conn, acc) == [] and out["cash"] == 10
    assert out["before"][0]["quantity"] == 10 and out["after"] == [{"symbol": "NEW.PA", "quantity": 20, "cost": 1_000, "pru": 50}]
    assert len(out["warnings"]) == 1 and "OLD.PA" in out["warnings"][0]                          # la vente du 16 n'a plus d'objet


@pytest.mark.parametrize("bad", [{"kind": "x"}, {"kind": "rename"}, {"kind": "rename", "new_symbol": "OLD.PA"}, {"kind": "split", "ratio": 1},
                                 {"kind": "split", "ratio": 0}, {"kind": "split", "ratio": "nan"}, {"kind": "merger", "new_symbol": "N", "ratio": 1, "cash_per_share": -1},
                                 {"kind": "spinoff", "new_symbol": "N", "ratio": 1}, {"kind": "spinoff", "new_symbol": "N", "ratio": 1, "cost_share": 1.2},
                                 {"kind": "split", "ratio": 2, "symbol": "ABSENT"}, {"kind": "split", "ratio": 2, "ts": "2026-01-06"},
                                 {"kind": "split", "ratio": 2, "ts": "2099-01-01"}])
def test_impossible_operations_are_refused(conn, acc, bad):
    with pytest.raises(ledger.LedgerError):
        _do(conn, acc, **bad)


def test_once_only_then_deleted_and_typed_again(conn, acc):
    uid = _do(conn, acc, kind="split", ratio=2)["uid"]
    with pytest.raises(ledger.LedgerError, match="déjà"):
        _do(conn, acc, kind="split", ratio=3)
    corporate.delete(conn, uid)
    assert _state(conn, acc).positions["OLD.PA"].quantity == 10
    assert _do(conn, acc, kind="split", ratio=3)["uid"] == uid and _state(conn, acc).positions["OLD.PA"].quantity == 30
    assert conn.execute("SELECT COUNT(*) FROM wealth_deleted WHERE uid = ?", (uid,)).fetchone()[0] == 0


def test_a_fictive_copy_has_the_same_positions(conn, acc):
    _do(conn, acc, kind="split", ratio=2)
    twin = ledger.clone_as_fictive(conn, acc)
    assert _state(conn, twin).positions["OLD.PA"].quantity == 20 and len(corporate.list_actions(conn, twin)) == 1


def test_sellable_quantity_and_expected_dividend_follow_the_split(conn, acc):
    ledger.add_movement(conn, acc, {"ts": "2026-01-20", "kind": "dividend", "symbol": "OLD.PA", "amount": 10})
    _do(conn, acc, kind="split", ratio=2)
    ledger.add_movement(conn, acc, {"ts": "2026-02-20", "kind": "sell", "symbol": "OLD.PA", "quantity": 16, "price": 50})
    history = ledger.list_movements(conn, acc)
    assert trade.sellable(history, "OLD.PA", "2026-01-15") == 2                                  # il en faut 8 (soit 16 après) pour la vente de février
    events = schedule.upcoming([(ledger.get_account(conn, acc), history)], today="2026-03-02")
    assert [(e["kind"], e["amount"]) for e in events] == [("dividend", pytest.approx(2.0))]      # 4 titres sur 20, à dividende total égal


def test_operations_are_apart_from_the_movements_of_the_page(conn, acc):
    _do(conn, acc, kind="split", ratio=2)
    detail = service.account_detail(conn, acc, performance.dict_price_provider({}))
    assert len(detail["movements"]) == 2 and len(detail["actions"]) == 1 and detail["holdings"]["rows"][0]["quantity"] == 20
    assert len(ledger.list_movements(conn, acc, actions=False)) == 2


def test_operations_travel_between_pcs_and_deletions_too(tmp_path):
    from patrick.tracking import db as trackdb

    paths = [str(tmp_path / f"{n}.db") for n in "ab"]
    conns = [trackdb.connect(p) for p in paths]
    account = ledger.create_account(conns[0], "CTO", "CTO")
    ledger.add_movement(conns[0], account, {"ts": "2026-01-06", "kind": "buy", "symbol": "OLD.PA", "quantity": 10, "price": 100})
    step = iter(range(100))

    def send(src, dst):
        out = tmp_path / f"f{next(step)}.db"
        share.export_wealth(paths[src], out)
        return share.merge_wealth(paths[dst], out, backup_dir=str(tmp_path / "bk"))

    send(0, 1)
    empty = share.fingerprint(paths[0])
    uid = _do(conns[0], account, kind="split", ratio=2)["uid"]
    assert share.fingerprint(paths[0]) != empty
    assert _do(conns[1], account, kind="split", ratio=2)["uid"] == uid                           # saisie des deux côtés : une seule opération
    send(0, 1), send(1, 0)
    assert [len(corporate.list_actions(c)) for c in conns] == [1, 1]
    corporate.delete(conns[1], uid)
    assert send(1, 0)["movements_deleted"] == 1 and corporate.list_actions(conns[0]) == []
    assert ledger.replay(ledger.list_movements(conns[0], account)).positions["OLD.PA"].quantity == 10
    # un PC pas encore à jour envoie un fichier sans la table
    old = tmp_path / "old.db"
    share.export_wealth(paths[1], old)
    import sqlite3
    raw = sqlite3.connect(old)
    raw.execute("DROP TABLE wealth_corporate_action")
    raw.commit()
    raw.close()
    _do(conns[0], account, kind="split", ratio=5)
    share.merge_wealth(paths[0], old, backup_dir=str(tmp_path / "bk"))
    assert len(corporate.list_actions(conns[0])) == 1
    share.adopt_wealth(paths[0], old, backup_dir=str(tmp_path / "bk"))
    ledger.delete_account(conns[1], account)
    for c in conns:
        c.close()


def test_the_account_page_offers_lists_and_deletes(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from patrick.webapp.app import app
    from patrick.webapp.routes import wealth as routes

    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "patrick.db"))
    monkeypatch.setattr(routes, "price_provider", lambda *a, **k: performance.dict_price_provider({}))
    client = TestClient(app)
    account = client.post("/api/wealth/accounts", json={"name": "Essai", "kind": "CTO", "benchmark": ""}).json()["account_id"]
    client.post(f"/api/wealth/accounts/{account}/movements", json={"kind": "buy", "ts": "2026-01-06", "symbol": "OLD.PA", "quantity": 10, "price": 100})
    url, page = f"/api/wealth/accounts/{account}/corporate-actions", f"/patrimoine/comptes/{account}"
    body = {"kind": "split", "ts": "2026-02-10", "symbol": "OLD.PA", "ratio": "2", "note": "<b>x</b>"}
    assert client.post(url, json={**body, "preview": True}).json()["after"][0]["quantity"] == 20
    assert "/api/wealth/corporate-actions/" not in client.get(page).text
    uid = client.post(url, json=body).json()["uid"]
    html = client.get(page).text
    assert f"/api/wealth/corporate-actions/{uid}" in html and "<b>x</b>" not in html and "Opérations sur titres" in html
    assert client.post(url, json=body).status_code == 400
    assert client.get("/mouvements").status_code == client.get("/patrimoine").status_code == 200
    assert "Corporate actions" in TestClient(app, cookies={"patrick_lang": "en"}).get(page).text
    assert client.delete(f"/api/wealth/corporate-actions/{uid}").status_code == 200
    assert client.delete(f"/api/wealth/corporate-actions/{uid}").status_code == 400


@pytest.mark.parametrize("day", [None, "", "NaT"])
def test_a_movement_or_an_action_without_a_date_is_refused(conn, day):
    """Une date absente s'écrivait « NaT » : la page du compte répondait ensuite 500."""
    account = ledger.create_account(conn, "CTO", "CTO")
    with pytest.raises(ledger.LedgerError, match="date"):
        ledger.add_movement(conn, account, {"ts": day, "kind": "deposit", "amount": 100})
    with pytest.raises(ledger.LedgerError, match="date"):
        corporate.record(conn, account, {"ts": day, "kind": "split", "symbol": "OLD.PA", "ratio": 2})
