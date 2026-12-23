"""IM25 et IM26 dans l'interface : la file dit ce qu'un run attend, et /sante règle les heures par classe d'actifs."""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from patrick.system import class_budget
from patrick.tracking import db as trackdb
from patrick.tracking import jobs as jobs_db
from patrick.webapp.app import app
from patrick.webapp.i18n import core as i18n


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "p.db"))
    monkeypatch.setenv("PATRICK_SETTINGS_PATH", str(tmp_path / "settings.json"))
    monkeypatch.setenv("PATRICK_NO_AUTO_WORKER", "1")
    c = trackdb.connect(str(tmp_path / "p.db"))
    yield c
    c.close()


def _job(conn, symbol, name):
    return jobs_db.enqueue_job(conn, json.dumps({"name": name, "objective": {"target_symbol": symbol, "target_source": "yfinance"}}))


def test_a_queued_run_can_be_tied_to_another_and_freed(conn):
    client = TestClient(app)
    a, b = _job(conn, "XLV", "XLV_1"), _job(conn, "EURUSD=X", "EURUSD_1")
    queue = client.post(f"/api/queue/{b}/after", json={"parent": a}).json()["queue"]
    assert [q["after"] for q in queue] == [[], [{"id": a, "name": "XLV_1", "state": "waiting"}]]
    refused = client.post(f"/api/queue/{a}/after", json={"parent": b})
    assert refused.status_code == 409 and refused.json()["detail"] == i18n.STRINGS["qd_refused_cycle"]["fr"]
    assert client.post(f"/api/queue/{a}/after", json={"parent": "absent"}).status_code == 409
    assert client.post(f"/api/queue/{a}/after", json=["x"]).status_code == 400
    client.delete(f"/api/queue/{a}")
    assert client.get("/api/run-state").json()["queue"][0]["after"][0]["state"] == "removed"
    assert client.post(f"/api/queue/{b}/after", json={"parent": None}).json()["queue"][0]["after"] == []


def test_a_run_held_by_its_class_budget_says_so(conn):
    class_budget.set_budgets({"fx": 0})
    _job(conn, "EURUSD=X", "EURUSD_1")
    _job(conn, "XLV", "XLV_1")
    assert [q["over_budget"] for q in TestClient(app).get("/api/run-state").json()["queue"]] == ["fx", None]


@pytest.mark.parametrize("lang, label", [("fr", "Devises"), ("en", "FX")])
def test_the_hours_per_class_are_set_from_the_health_page(conn, lang, label):
    client = TestClient(app, follow_redirects=False)
    client.cookies.set("patrick_lang", lang)
    empty = client.get("/fragments/night-queue").text
    assert label in empty and 'name="fx"' in empty and f": {i18n.STRINGS['qb_none'][lang]}<" in empty
    sent = client.post("/api/queue/budgets", data={"fx": "2,5", "futures": "", "crypto": "abc"})
    assert sent.status_code == 303 and sent.headers["location"] == "/sante#nuit"
    assert class_budget.budgets() == {"fx": 2.5}
    page = client.get("/fragments/night-queue").text
    assert 'value="2.5"' in page and f": {i18n.STRINGS['qb_none'][lang]}<" not in page
