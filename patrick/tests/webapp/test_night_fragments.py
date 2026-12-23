"""Page Santé, fragments de la nuit : bilan (AM22), durées face à la médiane (AF31), compte à rebours (AF32)."""
from __future__ import annotations

import datetime as dt
import re

import pytest
from fastapi.testclient import TestClient
from test_night_report import FUNDS, PARIS, REST, _night

from patrick.system import night_history
from patrick.system import night_status as ns
from patrick.webapp import app as webapp
from patrick.webapp.routes import analysis


def _text(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


@pytest.fixture
def page(tmp_path, monkeypatch):
    monkeypatch.setattr(ns, "TZ", PARIS)
    monkeypatch.setattr(ns, "repo_runs_dir", lambda: tmp_path)
    monkeypatch.setattr(night_history, "repo_runs_dir", lambda: tmp_path)

    def get(path, now, lang="fr"):
        monkeypatch.setattr(analysis, "local_now", lambda: dt.datetime.fromisoformat(now).replace(tzinfo=PARIS))
        client = TestClient(webapp.app)
        client.cookies.set("patrick_lang", lang)
        response = client.get(path)
        assert response.status_code == 200
        return _text(response.text)
    return get


def test_the_last_night_report_says_what_was_not_done_and_when_it_resumes(tmp_path, page):
    _night(tmp_path, sync=3)
    text = page("/fragments/night-history", "2026-12-22T22:00")
    assert "3 modèles reportés" in text and "22/12 à 23:00" in text and "124 challengers en ombre reportés" in text
    assert "synchronisation" in text and "Médiane" in text


def test_the_report_is_translated(tmp_path, page):
    _night(tmp_path, sync=3)
    text = page("/fragments/night-history", "2026-12-22T22:00", "en")
    assert "3 models postponed" in text and "Median" in text


def test_the_queue_shows_the_countdown_only_while_the_night_runs(tmp_path, page):
    _night(tmp_path, end="", predict=FUNDS + REST, written="2026-12-22T05:31:30")
    text = page("/fragments/night-queue", "2026-12-22T05:32")
    assert "16,0 h" in text and "3 modèles sur 5" in text and "60 %" in text
    _night(tmp_path)
    assert "heure limite" not in page("/fragments/night-queue", "2026-12-22T22:00").lower()
