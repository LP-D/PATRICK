"""IV18 : une erreur imprévue porte un identifiant, le même à l'écran, dans l'en-tête et dans le journal ; le détail technique ne sort pas."""
from __future__ import annotations

import logging
import re

import pytest
from fastapi.testclient import TestClient

from patrick.webapp import app as webapp_app


@pytest.fixture
def client(monkeypatch):
    def broken(*_args, **_kwargs):
        raise RuntimeError("détail <secret>")

    monkeypatch.setattr(webapp_app.home_tiles, "journal", broken)
    monkeypatch.setattr(webapp_app.market_data, "price_history", broken)
    return TestClient(webapp_app.app, raise_server_exceptions=False)


@pytest.mark.parametrize(("lang", "title"), [("fr", "Erreur imprévue"), ("en", "Unexpected error")])
def test_the_page_and_the_log_share_the_identifier(client, caplog, lang, title):
    with caplog.at_level(logging.ERROR):
        r = client.get(f"/fragments/home-journal?lang={lang}")
    error_id = r.headers["X-Error-Id"]
    assert r.status_code == 500 and re.fullmatch(r"[0-9a-f]{8}", error_id)
    assert title in r.text and f'value="{error_id}"' in r.text and "secret" not in r.text
    record = next(rec for rec in caplog.records if error_id in rec.getMessage())
    assert "/fragments/home-journal" in record.getMessage() and record.exc_info[0] is RuntimeError


def test_the_api_answers_in_json(client):
    r = client.get("/api/preview/GC=F")
    assert r.status_code == 500 and r.json()["error_id"] == r.headers["X-Error-Id"] and r.json()["error_id"] in r.json()["error"]


def test_expected_errors_keep_their_answer(client):
    r = client.get("/api/preview/inconnu")
    assert r.status_code == 404 and "X-Error-Id" not in r.headers
