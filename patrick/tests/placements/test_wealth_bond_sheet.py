"""RP19 à RP22 : courbe de la BCE gardée sur le disque, obligations détenues face à elle. Titres fictifs."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from patrick.tracking import db as trackdb
from patrick.wealth import bond_sheet, bonds, ecb_curve, ledger
from patrick.webapp.app import app
from patrick.webapp.routes import wealth as wealth_routes

DAY = "2026-12-29"
VALUES = {"BETA0": 1.6452173531, "BETA1": 1.0008871432, "BETA2": 1.9676518309, "BETA3": 6.5019762734, "TAU1": 0.9616486052, "TAU2": 15.8019938344}


def _csv(values=VALUES, day=DAY):
    return "KEY,DATA_TYPE_FM,TIME_PERIOD,OBS_VALUE\n" + "".join(f"YC.{k},{k},{day},{v}\n" for k, v in values.items())


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "p.db"))
    monkeypatch.setenv("PATRICK_CACHE_ROOT", str(tmp_path / "cache"))
    monkeypatch.setattr(ecb_curve, "_last_failure", 0.0)


def test_the_curve_is_read_once_kept_on_disk_and_survives_an_outage(monkeypatch):
    calls = []
    monkeypatch.setattr(ecb_curve, "_fetch", lambda: (calls.append(1), _csv())[1])
    day, curve = ecb_curve.latest(now=1e6)
    assert day == DAY and float(curve.zero(10)) == pytest.approx(0.032953301, abs=1e-8)
    assert ecb_curve.latest(now=1e6 + 3600)[0] == DAY and len(calls) == 1

    def down():
        calls.append(1)
        raise OSError("réseau absent")
    monkeypatch.setattr(ecb_curve, "_fetch", down)
    late = 1e6 + 10 * 86400
    assert ecb_curve.latest(now=late)[0] == DAY and ecb_curve.latest(now=late + 60)[0] == DAY and len(calls) == 2      # une seule demande après l'échec


def test_an_incomplete_answer_never_makes_a_curve(monkeypatch):
    monkeypatch.setattr(ecb_curve, "_fetch", lambda: _csv({k: v for k, v in VALUES.items() if k != "TAU2"}))
    assert ecb_curve.latest(now=1e6) is None
    with pytest.raises(ValueError):
        ecb_curve.parse(_csv() + "YC.B,BETA0,2026-12-28,1.0\n")


def _row(symbol="FR0000000001", rate=0.03, maturity="2036-12-29", price=0.95, quantity=1000.0, source="cotation"):
    return {"symbol": symbol, "is_bond": True, "rate": rate, "maturity": maturity, "price": price, "quantity": quantity, "price_source": source}


def test_a_bond_priced_on_the_curve_has_no_gap_and_its_keys_add_up():
    _, curve = ecb_curve.parse(_csv())
    fair = bond_sheet._one({**_row(), "quantity": 1000.0}, curve, DAY)["curve_ytm"]
    price = bonds.clean_price(0.03, "2036-12-29", DAY, fair)
    out = bond_sheet.sheet([_row(price=price, quantity=600.0), _row(price=price, quantity=400.0), {"symbol": "MC.PA", "is_bond": False}], curve, DAY)
    b = out["rows"][0]
    assert len(out["rows"]) == 1 and b["quantity"] == 1000 and b["gap"] == pytest.approx(0, abs=1e-9)
    dear = bond_sheet.sheet([_row(price=price + 0.05)], curve, DAY)["rows"][0]
    assert dear["gap"] < 0 and dear["default"] is None                     # jamais « 0 % de défaut » affiché
    cheap = bond_sheet.sheet([_row(price=price)], curve, DAY, {"FR0000000001": price - 0.05})["rows"][0]
    assert cheap["source"] == "typed" and cheap["gap"] > 0.005 and cheap["default"][0]["to_maturity"] < cheap["default"][-1]["to_maturity"]


def test_unusable_bonds_are_named_and_unquoted_prices_flagged():
    _, curve = ecb_curve.parse(_csv())
    out = bond_sheet.sheet([_row("A", rate=None), _row("B", maturity="2026-01-01"), _row("C", source="rendement constant"), _row("D", maturity="2027-06-29")], curve, DAY)
    assert sorted(out["skipped"]) == ["A", "B"] and out["stale"] == ["C"]
    short = next(b for b in out["rows"] if b["symbol"] == "D")
    assert short["year"] is None and out["value"] == pytest.approx(sum(b["value"] for b in out["rows"]))


@pytest.mark.parametrize("lang", ["fr", "en"])
def test_the_fragment_states_its_limits_and_recomputes_with_a_typed_price(monkeypatch, lang):
    monkeypatch.setattr(ecb_curve, "_fetch", _csv)
    monkeypatch.setattr(wealth_routes, "_page_prices", lambda fresh: lambda s: None)
    conn = trackdb.connect()
    acc = ledger.create_account(conn, name="Essai", kind="CTO", mode="real")
    acc = acc["account_id"] if isinstance(acc, dict) else acc
    ledger.add_movement(conn, acc, {"kind": "buy", "ts": "2026-06-01", "symbol": "FR0000000001", "quantity": 1000, "price": 0.9, "rate": 0.03, "maturity": "2036-11-25"})
    conn.close()
    client = TestClient(app, base_url="http://localhost")
    client.cookies.set("patrick_lang", lang)
    html = client.get(f"/fragments/wealth-bonds?account={acc}").text
    page = client.get(f"/patrimoine/comptes/{acc}?bond=FR0000000001&bond_price=88").text
    assert "FR0000000001" in html and DAY in html and ("7,6 points" in html or "7.6 points" in html) and 'name="bond_price"' in html
    assert "bond_price=88" in page and "/fragments/wealth-bonds?" in page
    typed = client.get(f"/fragments/wealth-bonds?account={acc}&bond=FR0000000001&bond_price=88").text
    assert ("prix saisi" in typed or "typed price" in typed) and typed != html
    monkeypatch.setattr(ecb_curve, "latest", lambda: None)
    assert client.get(f"/fragments/wealth-bonds?account={acc}").status_code == 200
