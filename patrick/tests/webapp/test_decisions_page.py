"""Page `/decisions` et API `/api/decisions` : écriture figée, erreurs codées, bilan ; aucun réseau."""
from __future__ import annotations

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from patrick.webapp.app import app
from patrick.webapp.routes import decisions as routes

BODY = {"target": "AAPL", "horizon": 5, "side": "up", "confidence": 0.6, "reason": "<script>x</script>"}


@pytest.fixture
def client(monkeypatch):
    series = pd.Series([100.0, 101.0], index=pd.to_datetime(["2020-01-02", "2020-01-03"]))
    monkeypatch.setattr(routes.wealth_prices, "fetch_latest", lambda s: series if s == "AAPL" else None)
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


def test_a_refused_decision_says_which_field(client):
    for change, code in (({"confidence": 0.2}, "confidence"), ({"reason": " "}, "reason"), ({"horizon": 0}, "horizon")):
        answer = client.post("/api/decisions", json={**BODY, **change})
        assert (answer.status_code, answer.json()["detail"]) == (422, code)


def test_the_signal_of_the_moment_is_none_without_a_champion(client):
    assert client.get("/api/decisions/signal", params={"target": "AAPL", "horizon": 5}).json() == {"signal": None}
