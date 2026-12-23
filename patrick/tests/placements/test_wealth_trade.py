"""Acheter / vendre depuis une position (`patrick/wealth/trade.py`, `/api/wealth/accounts/{id}/trade`, boutons des deux pages)."""
from __future__ import annotations

import json
import re
from datetime import timedelta

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from patrick.core.clock import utc_today
from patrick.wealth import bonds, ledger, performance, trade
from patrick.webapp.app import app
from patrick.webapp.i18n.server import translate
from patrick.webapp.routes import wealth as wealth_routes


def _mv(**kw):
    return ledger.normalize_movement({"ts": "2024-01-03", **kw})


BASE = [_mv(kind="deposit", ts="2024-01-02", amount=10_000), _mv(kind="buy", symbol="MC.PA", quantity=3.123456789, price=700)]
BOND = [_mv(kind="buy", symbol="FR0000000001", quantity=1000, price=0.9, rate=0.03, maturity="2032-11-25")]


def _raw(**kw):
    return {"side": "buy", "mode": "quantity", "symbol": "MC.PA", "ts": "2024-02-01", "quantity": "3", "total": "2100", "fees": "", **kw}


@pytest.mark.parametrize("side, net", [("buy", 1001.99), ("sell", 998.01)])
def test_quantity_mode_keeps_the_typed_total_to_the_cent(side, net):
    out = trade.build_trade(BASE, _raw(side=side, quantity="3", total="1000", fees="1,99"))
    assert out["unit_price"] == pytest.approx(1000 / 3)
    assert out["net"] == pytest.approx(net)
    assert out["movement"]["amount"] == pytest.approx(-net if side == "buy" else net, abs=1e-6)
    assert out["movement"]["fees"] == 1.99


def test_amount_mode_derives_the_quantity_fees_apart():
    out = trade.build_trade(BASE, _raw(mode="amount", quantity="", total="500", price="800", fees="1"))
    assert out["quantity"] == pytest.approx(0.625)
    assert out["movement"]["amount"] == pytest.approx(-501)
    assert out["held_after"] == pytest.approx(3.748456789)


def test_selling_everything_closes_a_fractional_position():
    out = trade.build_trade(BASE, _raw(side="sell", quantity="3.123456789", total="2300"))
    assert "MC.PA" not in ledger.replay([*BASE, out["movement"]]).positions


@pytest.mark.parametrize("change, message", [
    ({"side": "sell", "quantity": "4"}, "détenus à cette date"),
    ({"side": "sell", "quantity": "1", "ts": "2024-01-02"}, "détenus à cette date"),
    ({"side": "sell", "quantity": "1", "total": "5", "fees": "6"}, "frais supérieurs"),
    ({"total": ""}, "montant hors frais manquant"),
    ({"total": "0"}, "strictement positive"),
    ({"quantity": "abc"}, "quantité invalide"),
    ({"mode": "amount", "price": ""}, "prix unitaire manquant"),
    ({"fees": "-1"}, "frais négatifs"),
    ({"symbol": "AI.PA"}, "pas en position"),
    ({"ts": ""}, "date manquante"),
    ({"ts": (utc_today() + timedelta(days=5)).isoformat()}, "futur"),
])
def test_refusals_say_why_in_both_languages(change, message):
    with pytest.raises(ledger.LedgerError, match=message) as exc:
        trade.build_trade(BASE, _raw(**change))
    assert translate(str(exc.value), "en") != str(exc.value)


def test_a_backdated_sale_cannot_break_a_later_one():
    later = [*BASE, _mv(kind="sell", ts="2024-03-01", symbol="MC.PA", quantity=3, price=700)]
    with pytest.raises(ledger.LedgerError, match="détenus"):
        trade.build_trade(later, _raw(side="sell", quantity="1", total="700"))


def test_bond_total_includes_the_accrued_coupon_in_both_modes():
    accrued = bonds.accrued_interest(1.0, 0.03, "2032-11-25", "2024-02-01")
    assert accrued > 0
    total = 500 * (0.9 + accrued)
    by_qty = trade.build_trade(BOND, _raw(symbol="FR0000000001", quantity="500", total=str(total), fees="2"))
    by_amount = trade.build_trade(BOND, _raw(symbol="FR0000000001", mode="amount", price="90", total=str(total), fees="2"))
    for out in (by_qty, by_amount):
        assert out["quantity"] == pytest.approx(500)
        assert out["movement"]["price"] == pytest.approx(0.9)
        assert out["movement"]["amount"] == pytest.approx(-(total + 2), abs=1e-6)
        assert out["movement"]["maturity"] == "2032-11-25"


def test_term_deposit_is_refused():
    dat = _mv(kind="term_deposit", amount=1000, rate=0.03, maturity="2030-01-01")
    with pytest.raises(ledger.LedgerError, match="dépôt à terme"):
        trade.build_trade([dat], _raw(symbol=dat["symbol"]))


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "patrick.db"))
    days = pd.bdate_range("2024-01-01", periods=60)
    monkeypatch.setattr(wealth_routes, "price_provider",
                        lambda: performance.dict_price_provider({"MC.PA": pd.Series(710.0, index=days)}))
    return TestClient(app)


def _account(client, name):
    acc = client.post("/api/wealth/accounts", json={"name": name, "kind": "CTO", "benchmark": ""}).json()["account_id"]
    for mv in ({"kind": "deposit", "ts": "2024-01-02", "amount": "10000"},
               {"kind": "buy", "ts": "2024-01-03", "symbol": "MC.PA", "quantity": "2.123456789", "price": "700"},
               {"kind": "term_deposit", "ts": "2024-01-03", "amount": "1000", "rate": "0.03", "maturity": "2035-01-01"}):
        assert client.post(f"/api/wealth/accounts/{acc}/movements", json=mv).status_code == 200
    return acc


def test_preview_writes_nothing_then_the_trade_is_recorded(client):
    acc = _account(client, "CTO")
    url = f"/api/wealth/accounts/{acc}/trade"
    before = client.get(f"/patrimoine/comptes/{acc}").text.count("/api/wealth/movements/")
    preview = client.post(url, json=_raw(preview=True)).json()
    assert preview["movement_id"] is None and preview["net"] == 2100
    assert client.get(f"/patrimoine/comptes/{acc}").text.count("/api/wealth/movements/") == before
    assert client.post(url, json=_raw()).json()["movement_id"]
    assert client.get(f"/patrimoine/comptes/{acc}").text.count("/api/wealth/movements/") == before + 1
    refused = client.post(url, json=_raw(side="sell", quantity="99"))
    assert refused.status_code == 400 and "détenus" in refused.json()["detail"]
    assert client.post("/api/wealth/accounts/acc_none/trade", json=_raw()).status_code == 400


def test_both_pages_offer_the_buttons_with_raw_quantities(client):
    hostile = "L'épargne <b>\"x\"</b>"
    first, second = _account(client, hostile), _account(client, "Second")
    for url, ids in ((f"/patrimoine/comptes/{first}", {first}), ("/patrimoine", {first, second})):
        page = client.get(url).text
        assert page.count('data-trade="buy"') == page.count('data-trade="sell"') == 1, url      # pas de bouton sur le dépôt à terme
        assert page.count('id="trade-dialog"') == 1
        accounts = json.loads(re.search(r"data-trade-accounts='([^']*)'", page).group(1))
        assert {a["id"] for a in accounts} == ids
        assert hostile in {a["name"] for a in accounts}
        assert all(a["quantity"] == 2.123456789 and a["price"] == 710 for a in accounts)
        assert "<b>\"x\"" not in page


def test_the_same_trade_twice_is_announced_not_refused(client):
    url = f"/api/wealth/accounts/{_account(client, 'CTO')}/trade"
    assert client.post(url, json=_raw(preview=True)).json()["duplicates"] == []
    assert client.post(url, json=_raw()).json()["duplicates"] == []
    found = client.post(url, json=_raw(preview=True)).json()["duplicates"]
    assert len(found) == 1 and found[0]["days"] == 0 and found[0]["quantity"] == pytest.approx(3)
    # l'autre mode de saisie, la même opération : le prix déduit et la quantité déduite sont arrondis avant d'être comparés
    assert len(client.post(url, json=_raw(preview=True, mode="amount", price="700")).json()["duplicates"]) == 1
    assert client.post(url, json=_raw(preview=True, total="2300")).json()["duplicates"] == []
    assert client.post(url, json=_raw()).json()["movement_id"]                       # informé, jamais bloqué
