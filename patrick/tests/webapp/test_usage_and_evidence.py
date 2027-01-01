"""IV9 (pages jamais ouvertes, compteur du navigateur) et IV8 (bandeau « niveau de preuve » commun)."""
from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from patrick.webapp import nav_registry
from patrick.webapp.app import app, templates


@pytest.fixture(scope="module")
def client():
    return TestClient(app)


def _page(client, url):
    return re.search(r'vitals\.js[^>]*data-page="([^"]*)"', client.get(url).text).group(1)


def test_only_a_page_without_parameter_is_named_to_the_counter(client):
    assert _page(client, "/reglages") == "/reglages" and _page(client, "/garde-fous?x=1") == "/garde-fous"
    assert _page(client, "/targets/GC=F") == "", "ni symbole ni numéro de run dans le compteur"


@pytest.mark.parametrize("lang", ["fr", "en"])
def test_settings_lists_every_page_hidden_until_the_browser_answers(client, lang):
    html = client.get(f"/reglages?lang={lang}").text
    listed = re.findall(r'<li data-page="([^"]+)" hidden><a href="([^"]+)">([^<]+)</a>', html)
    assert sorted(url for url, _href, _label in listed) == nav_registry.page_urls()
    assert all(url == href and label.strip() and not label.startswith("nav_") for url, href, label in listed)


def test_the_band_names_its_group_and_keeps_the_chips():
    html = templates.env.from_string('{% from "_evidence_verdict.html" import verdict, evidence_band %}'
                                     '{% call evidence_band("x", "Preuve <b>", "#d", "Détail") %}{{ verdict("Oui", "ok", "p = 0,01") }}{% endcall %}').render()
    assert 'role="group" aria-labelledby="x"' in html and 'id="x">Preuve &lt;b&gt;<' in html
    assert "exp-chip-ok" in html and "p = 0,01" in html and 'href="#d">Détail<' in html
