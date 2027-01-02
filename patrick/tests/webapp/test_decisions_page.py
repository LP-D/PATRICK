"""Page `/decisions` et API `/api/decisions` : écriture figée, erreurs codées, bilan ; aucun réseau."""
from __future__ import annotations

import datetime as dt
import time

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from patrick.tracking import decisions
from patrick.webapp import kept_prices
from patrick.webapp.app import app
from patrick.webapp.routes import decisions as routes

BODY = {"target": "AAPL", "horizon": 5, "side": "up", "confidence": 0.6, "reason": "<script>x</script>"}


@pytest.fixture
def client(monkeypatch):
    series = pd.Series([100.0, 101.0], index=pd.to_datetime(["2020-01-02", "2020-01-03"]))

    def no_network(symbol):
        raise AssertionError("aucun téléchargement pendant l'affichage")
    monkeypatch.setattr(routes.wealth_prices, "fetch_latest", no_network)
    monkeypatch.setattr(kept_prices, "closes", lambda s: (series, dt.datetime.now(dt.UTC)) if s == "AAPL" else (None, None))
    return TestClient(app)


def test_the_page_is_a_tab_of_the_journal(client):
    html = client.get("/decisions").text
    assert 'id="dec-root"' in html and "/static/decisions.js" in html
    assert 'href="/journal"' in html and 'href="/decisions"' in client.get("/journal").text


def test_a_decision_is_written_once_and_waits_for_its_outcome(client):
    empty = client.get("/api/decisions").json()
    assert empty["rows"] == [] and empty["summary"]["user"]["rate"] is None and empty["chain"]["ok"] is True

    assert client.post("/api/decisions", json=BODY).json()["relation"] == "alone"
    assert client.post("/api/decisions", json={**BODY, "target": "INCONNU"}).status_code == 200
    board = client.get("/api/decisions").json()

    assert [r["target"] for r in board["rows"]] == ["INCONNU", "AAPL"] and board["no_price"] == ["INCONNU"]
    assert board["summary"]["pending"] == 2 and board["chain"]["n"] == 2
    assert client.put("/api/decisions", json=BODY).status_code == 405 and client.delete("/api/decisions").status_code == 405


def test_the_page_shows_the_last_copy_and_renews_it_behind(client, monkeypatch):
    """DN5 : la page téléchargeait les cours un par un avant de s'afficher."""
    old = pd.Series([1.0], index=pd.to_datetime(["2020-01-02"]))
    monkeypatch.setattr(kept_prices, "closes", lambda s: (old, dt.datetime(2020, 1, 3, tzinfo=dt.UTC)))
    client.post("/api/decisions", json=BODY)
    board = client.get("/api/decisions").json()
    assert board["stale"] == ["AAPL"] and board["no_price"] == []

    asked = []
    monkeypatch.setattr(routes.wealth_prices, "fetch_latest", asked.append)
    job = client.post("/api/decisions/prices").json()
    for _ in range(100):
        state = client.get(f"/api/decisions/prices/{job['id']}").json()
        if state["status"] != "running":
            break
        time.sleep(0.05)
    assert state["status"] == "done" and asked == ["AAPL"] and client.get("/api/decisions/prices/inconnu").status_code == 404


def test_a_copy_taken_during_the_session_never_gives_its_close(client, monkeypatch):
    """Copie prise à 15 h UTC le 11, relue des jours plus tard : la barre du 11 porte un cours de milieu de séance."""
    days = pd.bdate_range("2026-12-07", "2026-12-11")
    during = dt.datetime(2026, 12, 11, 15, tzinfo=dt.UTC)
    copy = pd.Series([100.0, 101.0, 102.0, 103.0, 55.0], index=days)
    monkeypatch.setattr(kept_prices, "closes", lambda s: (copy, during))
    conn = routes.trackdb.connect()
    decisions.record(conn, target="AAPL", horizon=3, side="up", confidence=0.6, reason="x", now=dt.datetime(2026, 12, 8, 15, tzinfo=dt.UTC))
    conn.close()
    (row,) = client.get("/api/decisions").json()["rows"]
    assert row["entry_day"] == "2026-12-08" and row["ret"] is None


def test_the_kept_copy_is_read_with_its_age(monkeypatch):
    from patrick.wealth import prices
    assert kept_prices.closes("AAPL") == (None, None) and not kept_prices.is_recent(None)
    monkeypatch.setattr(prices, "_download", lambda s: pd.Series([1.0], index=pd.to_datetime(["2020-01-02"])))
    prices.fetch_latest("AAPL")
    series, taken_at = kept_prices.closes("AAPL")
    assert series.tolist() == [1.0] and kept_prices.is_recent(taken_at)
    assert not kept_prices.is_recent(taken_at - dt.timedelta(hours=7))


def test_a_refused_decision_says_which_field(client):
    for change, code in (({"confidence": 0.2}, "confidence"), ({"reason": " "}, "reason"), ({"horizon": 0}, "horizon"), ({"target": "DGS10"}, "source")):
        answer = client.post("/api/decisions", json={**BODY, **change})
        assert (answer.status_code, answer.json()["detail"]) == (422, code)


def test_the_signal_of_the_moment_is_none_without_a_champion(client):
    assert client.get("/api/decisions/signal", params={"target": "AAPL", "horizon": 5}).json() == {"signal": None}
