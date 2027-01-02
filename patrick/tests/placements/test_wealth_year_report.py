"""RP23 : bilan d'une année par enveloppe. Comptes fictifs, chiffres vérifiables à la main."""
from __future__ import annotations

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from patrick.tracking import db as trackdb
from patrick.wealth import ledger, year_report
from patrick.webapp.app import app
from patrick.webapp.routes import wealth as wealth_routes

PRICES = pd.Series([100.0, 120.0, 90.0, 110.0], index=pd.to_datetime(["2025-01-02", "2025-12-31", "2026-06-01", "2026-12-31"]))


def _mv(i, **kw):
    return {**ledger.normalize_movement(kw), "movement_id": i}


CTO = [_mv(1, kind="deposit", ts="2025-01-02", amount=1000), _mv(2, kind="buy", ts="2025-01-02", symbol="XX.PA", quantity=10, price=100),
       _mv(3, kind="deposit", ts="2026-03-02", amount=500), _mv(4, kind="dividend", ts="2026-05-04", symbol="XX.PA", amount=20),
       _mv(5, kind="sell", ts="2026-06-01", symbol="XX.PA", quantity=4, price=110, fees=2), _mv(6, kind="withdrawal", ts="2026-07-01", amount=100)]
PEA = [_mv(7, kind="deposit", ts="2026-01-05", amount=300)]


def _accounts():
    return [({"name": "A", "kind": "CTO"}, CTO), ({"name": "B", "kind": "PEA"}, PEA)]


def _report(**kw):
    return year_report.report(_accounts(), lambda s: PRICES, today="2027-01-01", **kw)


def test_the_last_finished_year_adds_up_by_hand():
    r = _report()
    cto, pea = r["lines"]
    assert r["year"] == 2026 and not r["partial"] and r["years"] == [2027, 2026, 2025]
    # départ 10 × 120 ; fin : 500 + 20 + 438 - 100 d'espèces et 6 × 110
    assert (cto["start"], cto["deposits"], cto["withdrawals"], cto["end"]) == pytest.approx((1200, 500, 100, 858 + 660))
    assert cto["gain"] == pytest.approx(1518 - 1200 - 500 + 100) and (cto["income"], cto["realized"], cto["fees"]) == pytest.approx((20, 38, 2))
    assert cto["tax"]["amount"] == pytest.approx(0.314 * 58) and pea["tax"] == {"amount": 0.0, "why": "no_exit"}
    assert r["total"]["end"] == pytest.approx(1818) and r["total"]["gain"] == pytest.approx(cto["gain"] + pea["gain"])


def test_each_year_starts_where_the_previous_one_ended_and_old_rates_are_not_invented():
    old, now = _report(year=2025), _report(year=2027)
    assert old["lines"][0]["end"] == pytest.approx(_report()["lines"][0]["start"]) and old["lines"][0]["tax"] == {"amount": None, "why": "rate"}
    assert now["partial"] and now["total"]["start"] == pytest.approx(_report()["total"]["end"]) and now["total"]["gain"] == pytest.approx(0)
    assert _report(year=1999)["year"] == 2026 and year_report.report([], lambda s: None) is None


def test_the_page_prints_and_only_counts_real_accounts(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "p.db"))
    monkeypatch.setattr(wealth_routes, "_page_prices", lambda fresh: lambda s: None)
    client = TestClient(app, base_url="http://localhost")
    empty = client.get("/patrimoine/bilan")                                # base vide : la page dit pourquoi et mène à la saisie
    assert empty.status_code == 200 and '<a class="btn-secondary" href="/mouvements">' in empty.text
    conn = trackdb.connect()
    for name, mode, amount in (("Vrai", "real", 1234), ("Jeu", "fictive", 9999)):
        acc = ledger.create_account(conn, name=name, kind="CTO", mode=mode)
        ledger.add_movement(conn, acc["account_id"] if isinstance(acc, dict) else acc, {"kind": "deposit", "ts": "2026-02-02", "amount": amount})
    conn.close()
    html = client.get("/patrimoine/bilan?year=2026").text
    assert "window.print()" in html and "1 234,00" in html.replace("\u202f", " ").replace("\xa0", " ") and "9 999" not in html.replace("\u202f", " ").replace("\xa0", " ")
