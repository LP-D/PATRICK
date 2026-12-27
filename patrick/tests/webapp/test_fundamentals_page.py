"""Page `/fondamentaux`, API `/api/fondamentaux/*` et bloc « Comptes publiés » d'une action ; aucun réseau."""
from __future__ import annotations

import time

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from test_sec_source import _company

from patrick.webapp.app import app
from patrick.webapp.routes import fundamentals as routes


@pytest.fixture
def client(monkeypatch):
    facts = {s: _company(fix=90) for s in ("AAPL", "MSFT")}
    monkeypatch.setattr(routes.sec_source, "company_facts", lambda s, refresh=True: facts.get(s))
    monkeypatch.setattr(routes.wealth_prices, "fetch_latest", lambda s, *a: pd.Series(1.0, index=pd.date_range("2010-01-01", "2026-12-31")))
    return TestClient(app)


def test_the_table_shows_what_was_known_that_day(client):
    assert 'id="fdm-root"' in client.get("/fondamentaux").text
    seen = client.get("/api/fondamentaux/table", params={"day": "2025-02-11"}).json()
    assert seen["n_loaded"] == 2 and seen["n_universe"] > 100 and [r["revenue"] for r in seen["rows"]] == [1200, 1200]
    assert client.get("/api/fondamentaux/table", params={"day": "2020-01-01"}).json()["rows"] == []
    assert client.get("/api/fondamentaux/table", params={"day": "hier"}).status_code == 422


def test_rules_are_checked(client):
    assert client.get("/api/fondamentaux/replay", params={"rule": ["roe:min:0.1", "growth:max:1"]}).json()["years"] == []
    for bad in ([], ["roe"], ["prix:min:1"], ["roe:entre:1"], ["roe:min:nan"]):
        assert client.get("/api/fondamentaux/replay", params={"rule": bad}).status_code == 400


def test_the_download_runs_in_the_background(client):
    job = client.post("/api/fondamentaux/refresh").json()
    for _ in range(100):
        state = client.get(f"/api/fondamentaux/refresh/{job['id']}").json()
        if state["status"] != "running":
            break
        time.sleep(0.05)
    assert state["status"] == "done" and client.get("/api/fondamentaux/refresh/inconnu").status_code == 404


def test_the_asset_sheet_block(client, monkeypatch):
    monkeypatch.setattr(routes, "utc_today", lambda: pd.Timestamp("2025-10-01").date())
    html = client.get("/fragments/company-accounts/AAPL").text
    assert "2025-03-31" in html and "2025-09-01" in html                         # comptes, puis exercice corrigé
    assert "indisponibles" in client.get("/fragments/company-accounts/NVDA").text
    assert client.get("/fragments/company-accounts/MC.PA").status_code == 404
    assert "/fragments/company-accounts/AAPL" in client.get("/targets/AAPL").text and "company-accounts" not in client.get("/targets/MC.PA").text
