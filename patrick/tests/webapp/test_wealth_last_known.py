"""RA30 : les totaux s'affichent avec les derniers cours connus, sans attendre le réseau, puis la page demande les cours frais."""
from __future__ import annotations

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from patrick.storage.cache_manager import LocalCache
from patrick.wealth import prices, service
from patrick.webapp.app import app

DAYS = pd.bdate_range("2024-01-01", periods=30)


class NoLake:
    def exists(self, key):
        return False


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_CACHE_ROOT", str(tmp_path / "cache"))
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "patrick.db"))
    monkeypatch.setattr(prices, "DataStore", NoLake)
    calls = []

    def download(symbol):
        calls.append(symbol)
        return pd.Series(range(200, 230), index=DAYS, dtype=float)
    monkeypatch.setattr(prices, "_download", download)
    return calls


def _cached(symbol, value, age_days):
    from patrick.core.clock import utc_now
    cache, key = LocalCache(), f"wealth_close_{prices.clean_symbol(symbol)}_{prices.HISTORY_START}"
    cache.save_dataframe(key, pd.Series(value, index=DAYS, dtype=float).rename("c").to_frame())
    cache._write_meta(key, {"updated_at": (utc_now() - pd.Timedelta(days=age_days)).isoformat()})


def test_the_last_known_provider_reads_any_age_and_never_downloads(isolated):
    _cached("FIC.PA", 100.0, age_days=40)
    known = prices.make_provider().last_known()
    assert known("FIC.PA").iloc[-1] == 100.0 and isolated == []
    assert known.state == {"stale": True, "failed": False, "oldest": DAYS[-1].date().isoformat()}
    assert prices.make_provider()("FIC.PA").iloc[-1] == 229.0 and isolated == ["FIC.PA"]


def test_recent_prices_leave_nothing_to_refresh(isolated):
    _cached("FIC.PA", 100.0, age_days=0)
    known = prices.make_provider().last_known()
    known("FIC.PA")
    known("DAT:2026-01-01:0.02")
    known("FR0000000001")                                    # un ISIN n'est jamais demandé au réseau : rien à actualiser
    assert known.state["stale"] is False


def test_the_page_shows_the_known_prices_then_the_fresh_ones(isolated):
    client = TestClient(app)
    acc = client.post("/api/wealth/accounts", json={"name": "Compte inventé", "kind": "CTO", "mode": "real"}).json()["account_id"]
    for m in ({"kind": "deposit", "ts": "2024-01-02", "amount": 1000}, {"kind": "buy", "ts": "2024-01-03", "symbol": "FIC.PA", "quantity": 1, "price": 90}):
        assert client.post(f"/api/wealth/accounts/{acc}/movements", json=m).status_code == 200
    _cached("FIC.PA", 100.0, age_days=3)
    for url in ("/patrimoine", f"/patrimoine/comptes/{acc}"):
        _cached("FIC.PA", 100.0, age_days=3)
        isolated.clear()
        first = client.get(url).text
        assert isolated == [] and "data-wealth-refresh" in first and "1\u202f010,00" in first       # 910 de liquidités + 100
        fresh = client.get(url, params={"fresh": "1"}).text
        assert "FIC.PA" in isolated and "data-wealth-refresh" not in fresh and "1\u202f139,00" in fresh
        assert "data-wealth-refresh" not in client.get(url).text                                    # cours récents : rien à redemander


def test_the_stacked_history_adds_up_to_the_real_total():
    a = pd.Series([10.0, 11, 12], index=DAYS[:3])
    b = pd.Series([5.0, 6], index=DAYS[1:3])
    c = pd.Series([1.0, 1], index=DAYS[1:3])
    out = service.stacked_history([("PEA", a), ("CTO", b), ("PEA", c)])
    assert out["kinds"] == ["PEA", "CTO"] and out["dates"] == [d.date().isoformat() for d in DAYS[:3]]
    assert out["values"] == {"PEA": [10.0, 12.0, 13.0], "CTO": [0.0, 5.0, 6.0]}
    long = pd.Series(range(2000), index=pd.bdate_range("2015-01-01", periods=2000), dtype=float)
    thin = service.stacked_history([("PEA", long)], max_points=300)
    assert len(thin["dates"]) <= 301 and thin["values"]["PEA"][-1] == 1999 and thin["dates"][0] == "2015-01-01"
    assert service.stacked_history([]) is None and service.stacked_history([("PEA", a.iloc[:1])]) is None


def test_the_account_chart_separates_contributions_and_gains():
    val = pd.DataFrame({"value": [100.0, 110, 210], "flow": [100.0, 0, 100]}, index=DAYS[:3])
    payload = service.chart_payload({"performance": {"valuation": val}})
    assert [p["v"] for p in payload["net_invested"]] == [100, 100, 200] and [p["v"] for p in payload["gains"]] == [0, 10, 10]


def test_a_failed_download_keeps_the_known_price_and_says_so(isolated, monkeypatch):
    """Hors ligne, le dernier cours connu vaut mieux que le prix de la transaction, et la page dit qu'il n'est pas à jour."""
    monkeypatch.setattr(prices, "_download", lambda symbol: None)
    _cached("FIC.PA", 100.0, age_days=3)
    provider = prices.make_provider()
    assert provider("FIC.PA").iloc[-1] == 100.0 and provider.state["failed"] is True


def test_the_emergency_savings_card_starts_from_the_real_savings_accounts_only(isolated):
    """IM33 : livrets réels préremplis (ni compte fictif, ni autre enveloppe), le calcul reste dans la page."""
    client = TestClient(app)
    for name, kind, mode, amount in (("Livret inventé", "LIVRET", "real", 900), ("Autre inventé", "LIVRET", "fictive", 50), ("PEA inventé", "PEA", "real", 70)):
        acc = client.post("/api/wealth/accounts", json={"name": name, "kind": kind, "mode": mode}).json()["account_id"]
        assert client.post(f"/api/wealth/accounts/{acc}/movements", json={"kind": "deposit", "ts": "2024-01-02", "amount": amount}).status_code == 200
    html = client.get("/patrimoine").text
    assert 'name="available" min="0" step="any" value="900.0"' in html and 'id="wealth-precaution"' in html
