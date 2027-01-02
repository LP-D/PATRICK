"""Page `/fondamentaux`, API `/api/fondamentaux/*` et bloc « Comptes publiés » d'une action ; aucun réseau."""
from __future__ import annotations

import time

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from test_sec_source import _company

from patrick.data.sources import sec_source
from patrick.webapp import kept_prices
from patrick.webapp.app import app
from patrick.webapp.routes import fundamentals as routes


@pytest.fixture
def client(monkeypatch):
    facts = {s: _company(fix=90) for s in ("AAPL", "MSFT")}
    monkeypatch.setattr(routes.sec_source, "company_facts", lambda s, refresh=True: facts.get(s))
    monkeypatch.setattr(routes.wealth_prices, "fetch_latest", lambda s, *a: None)
    monkeypatch.setattr(routes, "download_one", lambda s, start: None)
    monkeypatch.setattr(kept_prices, "closes", lambda s: (pd.Series(1.0, index=pd.date_range("2010-01-01", "2026-12-31")), None))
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
    assert "pas encore téléchargés" in client.get("/fragments/company-accounts/NVDA").text
    assert client.get("/fragments/company-accounts/MC.PA").status_code == 404
    assert "/fragments/company-accounts/AAPL" in client.get("/targets/AAPL").text and "company-accounts" not in client.get("/targets/MC.PA").text


def test_showing_a_page_never_downloads(client, monkeypatch):
    """DN4 : le bloc téléchargeait chez la SEC pendant l'affichage ; le rejeu, les cours manquants."""
    def no_network(*args, **kwargs):
        raise AssertionError("aucun téléchargement pendant l'affichage")
    monkeypatch.setattr(sec_source, "_Session", type("Down", (), {"get": no_network}))
    monkeypatch.setattr(routes.wealth_prices, "fetch_latest", no_network)
    asked = []
    monkeypatch.setattr(routes.sec_source, "company_facts", lambda s, refresh=True: asked.append(refresh))
    assert client.get("/fragments/company-accounts/NVDA").status_code == 200
    assert client.get("/api/fondamentaux/replay", params={"rule": ["roe:min:0.1"]}).status_code == 200 and not any(asked)


def test_the_reason_of_a_missing_account_is_said(client, monkeypatch):
    """DN16 : comptes en euros, société inconnue de la SEC et comptes jamais téléchargés se ressemblaient."""
    empty = sec_source.parse({})
    empty.attrs["unread"] = ["EUR"]
    monkeypatch.setattr(routes.sec_source, "company_facts", lambda s, refresh=True: empty if s == "AAPL" else None)
    assert "Comptes publiés en EUR" in client.get("/fragments/company-accounts/AAPL").text
    table = client.get("/api/fondamentaux/table").json()
    assert table["unread"] == [{"symbol": "AAPL", "currencies": ["EUR"]}] and table["n_loaded"] == 0
    monkeypatch.setattr(routes.sec_source, "known_absent", lambda s: True)
    assert "indisponibles" in client.get("/fragments/company-accounts/NVDA").text


def test_nothing_is_read_again_while_the_files_do_not_change(client, monkeypatch):
    """DN10 : le tableau et chaque rejeu relisaient les 158 fichiers."""
    from patrick.storage.cache_manager import LocalCache
    reads = []
    monkeypatch.setattr(routes.sec_source, "company_facts", lambda s, refresh=True: reads.append(s))
    n = len(routes.universe())
    for bound in ("0.1", "0.2", "0.3"):
        client.get("/api/fondamentaux/replay", params={"rule": [f"roe:min:{bound}"]})
        client.get("/api/fondamentaux/table", params={"day": "2025-02-11"})
    assert len(reads) == 2 * n
    LocalCache().save_dataframe("sec_facts_AAPL", _company())
    client.get("/api/fondamentaux/table", params={"day": "2025-02-11"})
    assert len(reads) == 3 * n
