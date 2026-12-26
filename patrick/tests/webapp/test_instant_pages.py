"""Ouverture immédiate des pages lourdes (ADR 0052, `webapp/instant.py`) : cadre d'abord, corps ensuite, page complète sans navigateur."""
from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from patrick.tracking import db as trackdb
from patrick.webapp import instant
from patrick.webapp.app import app

TEMPLATES = Path(instant.__file__).resolve().parent / "templates"
PAGES = {"/analysis": "analysis.html", "/reel": "reel.html", "/universe": "universe.html", "/audit-fuite": "leak_audit.html", "/hypotheses": "hypotheses.html"}
NAVIGATION = {"Sec-Fetch-Dest": "document"}


@pytest.fixture(autouse=True)
def _db(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "p.db"))
    monkeypatch.setenv("PATRICK_STORE_ROOT", str(tmp_path / "store"))
    trackdb.connect(str(tmp_path / "p.db")).close()


@pytest.mark.parametrize("path", PAGES)
def test_a_navigation_gets_the_frame_without_reading_the_database(path, monkeypatch):
    def _no_read(*_a, **_k):
        raise AssertionError("le cadre ne doit rien lire en base")
    monkeypatch.setattr(trackdb, "connect", _no_read)
    r = TestClient(app).get(path + "?target=A%26B", headers=NAVIGATION)
    assert r.status_code == 200
    title = re.search(r'<h1 class="page-title">([^<]+)</h1>', r.text).group(1)
    assert title.strip() and "lazy-skeleton" in r.text
    assert f'data-lazy-url="{path}?target=A%26B&amp;corps=1"' in r.text          # les réglages de l'adresse suivent, encodés


@pytest.mark.parametrize("path", PAGES)
def test_the_body_comes_alone_and_the_full_page_still_exists(path):
    client = TestClient(app)
    body, full = client.get(path + "?corps=1"), client.get(path)
    assert "<html" not in body.text and 'class="page-title"' in body.text
    assert "<html" in full.text and "data-lazy-url" not in full.text.split('class="page-title"', 1)[1].split("</main>", 1)[0]
    assert body.text.strip().splitlines()[-1].strip() in full.text


@pytest.mark.parametrize("template", PAGES.values())
def test_a_split_page_holds_no_script(template):
    """Un script posé par `innerHTML` ne s'exécute pas : la page marcherait dans les tests et pas dans le navigateur."""
    assert "<script" not in (TEMPLATES / template).read_text(encoding="utf-8")


def test_only_the_navigation_registry_is_prefetched():
    html = TestClient(app).get("/reglages").text
    rules = re.search(r'<script type="speculationrules">(.*?)</script>', html).group(1)
    assert "set-lang" not in rules and "download" not in rules
    assert "sidebar-lang" in html and "sidebar-lang" not in rules
