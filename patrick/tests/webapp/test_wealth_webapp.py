"""Roadmap bloc 4 -- /patrimoine, /patrimoine/comptes/{id}, /mouvements and
/api/wealth/* end to end through FastAPI, on an isolated database, with a
dict price provider (no network)."""
from __future__ import annotations

import re

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from patrick.config import defaults as D
from patrick.wealth import performance, symbols
from patrick.webapp.app import app
from patrick.webapp.routes import wealth as wealth_routes

DAYS = pd.bdate_range("2024-01-01", periods=200)


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "patrick.db"))
    rng = np.random.default_rng(0)
    prices = {
        "MC.PA": pd.Series(700 * np.cumprod(1 + rng.normal(0, 0.01, len(DAYS))), index=DAYS),
        "^STOXX50E": pd.Series(4500 * np.cumprod(1 + rng.normal(0, 0.008, len(DAYS))), index=DAYS),
    }
    monkeypatch.setattr(wealth_routes, "price_provider", lambda: performance.dict_price_provider(prices))
    monkeypatch.setattr(wealth_routes, "symbol_resolver", lambda ccy: symbols.make_resolver(ccy, search=None))
    return TestClient(app)


def _account(client, **kw):
    body = {"name": "PEA test", "kind": "PEA", "mode": "real", "opened_on": "2024-01-01", **kw}
    resp = client.post("/api/wealth/accounts", json=body)
    assert resp.status_code == 200, resp.text
    return resp.json()["account_id"]


def test_account_lifecycle_and_pages(client):
    acc = _account(client)
    for mv in ({"kind": "deposit", "ts": "2024-01-02", "amount": "10000"},
               {"kind": "buy", "ts": "2024-01-03", "symbol": "MC.PA", "quantity": "5", "price": "700", "fees": "2"}):
        assert client.post(f"/api/wealth/accounts/{acc}/movements", json=mv).status_code == 200

    page = client.get("/patrimoine")
    assert page.status_code == 200 and "PEA test" in page.text and "MC.PA" in page.text
    detail = client.get(f"/patrimoine/comptes/{acc}")
    assert detail.status_code == 200
    assert "Performance (TWR)" in detail.text and "vs Indice · Euro Stoxx 50" in detail.text
    assert 'id="wealth-chart-data"' in detail.text
    assert client.get("/mouvements").status_code == 200


def test_latent_pnl_is_shown_in_percent_next_to_euros(client):
    acc = _account(client)
    for mv in ({"kind": "deposit", "ts": "2024-01-02", "amount": "10000"},
               {"kind": "buy", "ts": "2024-01-03", "symbol": "MC.PA", "quantity": "5", "price": "700"}):
        assert client.post(f"/api/wealth/accounts/{acc}/movements", json=mv).status_code == 200
    cell = re.compile(r'<span class="(?:pos|neg)">[^<]*€[^<]* · [+-]?[\d\s  .,]+ %</span>')
    for url in ("/patrimoine", f"/patrimoine/comptes/{acc}"):
        assert cell.search(client.get(url).text), url


def test_invalid_input_is_a_400_with_the_reason(client):
    acc = _account(client)
    resp = client.post(f"/api/wealth/accounts/{acc}/movements",
                       json={"kind": "buy", "ts": "2024-01-03", "symbol": "MC.PA", "quantity": "0", "price": "1"})
    assert resp.status_code == 400 and "quantité" in resp.json()["detail"]
    assert client.post("/api/wealth/accounts", json={"name": "", "kind": "PEA"}).status_code == 400
    assert client.post("/api/wealth/accounts", content=b"not json").status_code == 400
    assert client.get("/patrimoine/comptes/acc_missing").status_code == 404


def test_csv_import_previews_before_writing(client):
    acc = _account(client)
    csv_text = "date;type;montant\n02/01/2024;versement;1000\n03/01/2024;inconnu;\n"
    preview = client.post(f"/api/wealth/accounts/{acc}/import", json={"csv": csv_text})
    assert preview.status_code == 200
    assert preview.json()["written"] == 0 and len(preview.json()["rows"]) == 1 and len(preview.json()["errors"]) == 1
    assert "data-movement-id" not in client.get("/mouvements").text
    commit = client.post(f"/api/wealth/accounts/{acc}/import", json={"csv": csv_text, "commit": True})
    assert commit.json()["written"] == 1
    again = client.post(f"/api/wealth/accounts/{acc}/import", json={"csv": csv_text, "commit": True})
    assert again.json()["written"] == 0 and again.json()["rows"][0]["status"] == "doublon"


def test_csv_import_maps_the_account_column_onto_accounts(client):
    """Trade Republic mixes its securities account (DEFAULT) and its PEA in
    one export: each source goes to the chosen account, or is skipped."""
    cto = _account(client, name="CTO", kind="CTO")
    pea = _account(client, name="PEA")
    csv_text = ("date,account_type,type,symbol,shares,price,amount,fee\n"
                "2024-01-02,DEFAULT,TRANSFER_INSTANT_INBOUND,,,,500,\n"
                "2024-01-03,DEFAULT,TRANSFER_OUT,,,,-100,\n"
                "2024-01-03,PEA,TRANSFER_IN,,,,100,\n"
                "2024-01-04,PEA,BUY,MC.PA,0.1,700,-70,-1\n")
    url = f"/api/wealth/accounts/{cto}/import"
    preview = client.post(url, json={"csv": csv_text}).json()
    assert preview["sources"] == {"DEFAULT": 2, "PEA": 2}
    assert preview["mapping"] == {"DEFAULT": cto, "PEA": ""}      # a PEA held elsewhere is never guessed
    assert [r["status"] for r in preview["rows"]] == ["", "", "ignoré", "ignoré"]
    merged = client.post(url, json={"csv": csv_text, "accounts": {"PEA": cto}}).json()
    assert [r["status"] for r in merged["rows"]] == ["", "virement interne", "virement interne", ""]
    assert {a["account_id"] for a in preview["accounts"]} == {cto, pea}

    done = client.post(url, json={"csv": csv_text, "commit": True, "accounts": {"PEA": pea}}).json()
    assert done["written"] == 4
    assert {r["target"] for r in done["rows"] if r["source"] == "PEA"} == {pea}
    assert client.post(url, json={"csv": csv_text, "accounts": {"PEA": "acc_missing"}}).status_code == 400
    skipped = client.post(url, json={"csv": csv_text, "accounts": {"PEA": ""}}).json()
    assert [r["status"] for r in skipped["rows"] if r["source"] == "PEA"] == ["ignoré", "ignoré"]


def test_drag_and_drop_transfer_rules_through_the_api(client):
    real = _account(client, name="Réel")
    fictive = _account(client, name="Bac à sable", mode="fictive", kind="CTO")
    mid = client.post(f"/api/wealth/accounts/{real}/movements",
                      json={"kind": "deposit", "ts": "2024-01-02", "amount": "500"}).json()["movement_id"]
    assert client.post(f"/api/wealth/movements/{mid}/transfer", json={"account_id": fictive}).json()["action"] == "copied"
    page = client.get(f"/patrimoine/comptes/{fictive}").text
    assert "500,00" in page
    copied = [m for m in client.get("/mouvements").text.split('data-movement-id="')[1:]]
    assert len(copied) == 2
    fictive_mid = mid + 1
    resp = client.post(f"/api/wealth/movements/{fictive_mid}/transfer", json={"account_id": real})
    assert resp.status_code == 400 and "fictif" in resp.json()["detail"]


def test_clone_as_fictive_and_delete(client):
    real = _account(client)
    clone = client.post(f"/api/wealth/accounts/{real}/clone", json={}).json()["account_id"]
    assert "(fictif)" in client.get(f"/patrimoine/comptes/{clone}").text
    assert client.delete(f"/api/wealth/accounts/{clone}").status_code == 200
    assert client.get(f"/patrimoine/comptes/{clone}").status_code == 404


def test_table_cells_render_html_not_escaped_markup(client):
    """Jinja escapes the literal parts of a `~` concatenation as soon as one
    operand is Markup: cells must be built with {% set %} blocks."""
    acc = _account(client)
    client.post(f"/api/wealth/accounts/{acc}/movements",
                json={"kind": "buy", "ts": "2024-01-03", "symbol": "MC.PA", "quantity": "1", "price": "700",
                      "note": "<b>x</b>"})
    for page in (client.get("/patrimoine").text, client.get(f"/patrimoine/comptes/{acc}").text):
        assert "&lt;span" not in page and "&lt;button" not in page
    detail = client.get(f"/patrimoine/comptes/{acc}").text
    assert '<span title="MC.PA">LVMH</span>' in detail
    assert "&lt;b&gt;x&lt;/b&gt;" in detail


def test_a_position_without_history_shows_its_proxy_estimate(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "patrick.db"))
    fchi = pd.Series(8000 * np.cumprod(1 + np.random.default_rng(4).normal(0, 0.01, 300)),
                     index=pd.bdate_range("2025-01-01", periods=300))
    monkeypatch.setattr(wealth_routes, "price_provider", lambda: performance.dict_price_provider({"^FCHI": fchi}))
    client = TestClient(app)
    acc = client.post("/api/wealth/accounts", json={"name": "PEA", "kind": "PEA"}).json()["account_id"]
    client.post(f"/api/wealth/accounts/{acc}/movements", json={"kind": "deposit", "ts": "2026-09-25", "amount": "1000"})
    client.post(f"/api/wealth/accounts/{acc}/movements",
                json={"kind": "buy", "ts": "2026-09-25", "symbol": "ALDAT.PA", "quantity": "100", "price": "9.5"})
    detail = client.get(f"/patrimoine/comptes/{acc}").text
    assert "ALDAT.PA via ^FCHI × 2.0 (a priori)" in detail
    assert "ALDAT.PA via ^FCHI" in client.get("/patrimoine").text


def test_add_movement_form_picks_the_asset_from_the_ticker_bank(client):
    """Dropdown, not a free field: ALDAT.PA under its company name, FRED
    series left out, the account's own symbols first (off-bank ones too),
    plus an explicit escape hatch for a symbol missing from the bank."""
    acc = _account(client)
    for mv in ({"kind": "deposit", "ts": "2024-01-02", "amount": "10000"},
               {"kind": "buy", "ts": "2024-01-03", "symbol": "CW8.PA", "quantity": "1", "price": "400"}):
        assert client.post(f"/api/wealth/accounts/{acc}/movements", json=mv).status_code == 200
    page = client.get(f"/patrimoine/comptes/{acc}").text
    form = page[page.index('class="form add-movement"'):page.index("</form>", page.index('class="form add-movement"'))]

    assert '<select name="symbol" data-symbol-select>' in form
    assert 'type="text" name="symbol"' in form and "disabled" in form  # the free field is off by default
    assert '<option value="ALDAT.PA" title="ALDAT.PA">D.A.T.E</option>' in form
    assert 'value="MC.PA"' in form and 'value="__other__"' in form
    assert 'value="DFF"' not in form and 'value="CPIAUCSL"' not in form  # FRED: nothing to hold
    held = form.index(f'label="{wealth_routes.HELD_GROUP}"')
    assert held < form.index('value="ALDAT.PA"')
    assert '<option value="CW8.PA" title="CW8.PA">Amundi MSCI World UCITS ETF — hors banque de tickers</option>' in form


def test_symbol_groups_keep_fred_out_and_held_symbols_first():
    groups = wealth_routes.symbol_groups(["MC.PA", "ZZZ.PA"])
    assert groups[0] == (wealth_routes.HELD_GROUP, [("MC.PA", "LVMH"), ("ZZZ.PA", "hors banque de tickers")])
    symbols = {sym for _, items in groups[1:] for sym, _ in items}
    assert {"ALDAT.PA", "^GSPC", "GC=F", "XLK"} <= symbols
    fred = {sym for sym, _, src in D.DEFAULT_TARGET_CHOICES if src == "fred"}
    assert "CPIAUCSL" in fred and not symbols & fred
    assert wealth_routes.symbol_groups([])[0][0] != wealth_routes.HELD_GROUP


# ---------------------------------------------------------------- lot L (23/12)

def _post(client, acc, **mv):
    return client.post(f"/api/wealth/accounts/{acc}/movements", json=mv)


def test_a_duplicate_is_announced_but_never_blocked(client):
    acc = _account(client)
    mv = {"kind": "buy", "ts": "2024-02-01", "symbol": "MC.PA", "quantity": 2, "price": 700}
    check = f"/api/wealth/accounts/{acc}/movements/check"
    assert client.post(check, json=mv).json() == {"duplicates": []}
    assert _post(client, acc, **mv).status_code == 200
    found = client.post(check, json={**mv, "ts": "2024-02-03"}).json()["duplicates"]
    assert [(d["ts"], d["days"]) for d in found] == [("2024-02-01", 2)]
    assert client.post(check, json={"kind": "buy", "ts": "2024-02-01"}).status_code == 400      # saisie invalide : même message qu'à l'ajout
    assert _post(client, acc, **mv).status_code == 200
    html = client.get(f"/patrimoine/comptes/{acc}").text
    assert html.count("doublon possible") == 1
    assert '"MC.PA|buy"' in html and "wj_dup_confirm" in html
    assert "possible duplicate" in client.get(f"/patrimoine/comptes/{acc}", headers={"cookie": "patrick_lang=en"}).text


def test_a_young_account_shows_no_annual_rate_and_a_missing_rate_its_reason(client):
    acc = _account(client, name="Compte neuf")
    html = client.get(f"/patrimoine/comptes/{acc}").text
    assert "aucun versement ni retrait daté" in html


def test_under_one_year_the_page_shows_the_return_of_the_period_not_an_annual_rate(client, monkeypatch):
    monkeypatch.setattr(performance, "utc_today", lambda: DAYS[60])
    acc = _account(client)
    assert _post(client, acc, kind="deposit", ts="2024-01-02", amount=1000).status_code == 200
    assert _post(client, acc, kind="buy", ts="2024-01-02", symbol="MC.PA", quantity=1, price=700).status_code == 200
    html = client.get(f"/patrimoine/comptes/{acc}").text
    assert "Sur la période, pas par an" in html and '<div class="metric-label">TRI (XIRR)<' not in html


def test_import_preview_reconciles_the_statement_with_the_account(client):
    acc = _account(client)
    _post(client, acc, kind="deposit", ts="2024-01-10", amount=500)
    _post(client, acc, kind="fee", ts="2024-01-12", amount=3)
    csv = "date;type;montant\n10/01/2024;versement;500\n15/01/2024;versement;80\n"
    body = client.post(f"/api/wealth/accounts/{acc}/import", json={"csv": csv, "commit": False}).json()
    rec = body["reconciliation"][0]
    assert rec["matched"] == 1 and [m["amount"] for m in rec["missing"]] == [80]
    assert [m["kind"] for m in rec["extra"]] == ["fee"]                          # le 12/01, dans la période du relevé


def test_insight_blocks_are_on_both_pages_in_both_languages(client, monkeypatch):
    acc = _account(client, name="Compte inventé", kind="CTO")
    _post(client, acc, kind="deposit", ts="2024-01-02", amount=9000)
    _post(client, acc, kind="buy", ts="2024-01-03", symbol="FR0000000001", quantity=5000, price=0.9, rate=0.03, maturity="2045-05-25")
    for url in ("/patrimoine", f"/patrimoine/comptes/{acc}"):
        html = client.get(url).text
        assert "Plus-values par année" in html and "Échéancier des 12 prochains mois" in html and "Duration modifiée" in html
        assert "150,00" in html                                                  # le coupon annuel : 5 000 × 3 %
        english = client.get(url, headers={"cookie": "patrick_lang=en"}).text
        assert "Gains by year" in english and "Modified duration" in english and "pat_" not in re.sub(r"<script.*?</script>", "", english, flags=re.DOTALL)
    assert "Deux façons de mesurer le rendement" in html
