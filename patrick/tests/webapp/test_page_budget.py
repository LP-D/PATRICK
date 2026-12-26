"""Budget par page (PE9 des 70 idées) : sur la base de démonstration, une page ne grossit pas de plus de 20 % sans qu'on le décide.

Mesuré sur la première réponse du serveur, celle que le navigateur attend : poids HTML, nombre d'éléments, nombre de scripts. Les blocs
chargés ensuite ne comptent pas. Une page qui maigrit passe toujours. Références : `page_budget.json`, à refaire avec

    PATRICK_UPDATE_BUDGET=1 pytest tests/webapp/test_page_budget.py        (PowerShell : $env:PATRICK_UPDATE_BUDGET=1, puis pytest)
"""
from __future__ import annotations

import json
import math
import os
from html.parser import HTMLParser
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_demo_db import TODAY, _module

from patrick.webapp import cached_views, nav_registry, predictions_snapshot
from patrick.webapp.app import app
from patrick.webapp.routes import analysis as analysis_routes

BUDGET = Path(__file__).with_name("page_budget.json")
MARGIN = 1.20
UNITS = {"octets": "octets de HTML", "elements": "éléments", "scripts": "scripts"}
EXTRA_PAGES = ("/targets/%5EGSPC",)                 # la fiche d'un actif n'est pas dans la navigation


class _Counter(HTMLParser):
    def __init__(self):
        super().__init__()
        self.elements = self.scripts = 0

    def handle_starttag(self, tag, attrs):
        self.elements += 1
        self.scripts += tag == "script"


def measure(html: str) -> dict[str, int]:
    counter = _Counter()
    counter.feed(html)
    return {"octets": len(html.encode("utf-8")), "elements": counter.elements, "scripts": counter.scripts}


def overruns(url: str, now: dict[str, int], budget: dict[str, dict[str, int]]) -> list[str]:
    """Une page absente des références (nouvelle) se compare à la plus lourde de chaque mesure : l'ajouter ne casse rien, l'exagérer si."""
    ref = budget.get(url) or {k: max(page[k] for page in budget.values()) for k in UNITS}
    return [f"{url} : {now[k]} {unit}, référence {ref[k]} ({now[k] / ref[k] - 1:+.0%})" for k, unit in UNITS.items() if now[k] > math.ceil(ref[k] * MARGIN)]


@pytest.fixture(scope="module")
def demo_path(tmp_path_factory):
    path = str(tmp_path_factory.mktemp("budget") / "patrick.db")
    _module().build(path, TODAY)
    return path


def test_no_page_outgrows_its_budget(demo_path, monkeypatch):
    monkeypatch.setenv("PATRICK_DB_PATH", demo_path)
    for module in (cached_views, predictions_snapshot):                    # machine lente : attendre le calcul, pas mesurer « en préparation » (202)
        monkeypatch.setattr(module, "FIRST_BUILD_WAIT_S", 120.0)
    analysis_routes._forget("live_board")
    client = TestClient(app)
    urls = sorted({*nav_registry.page_urls(), *EXTRA_PAGES})
    now = {}
    for url in urls:
        response = client.get(url)                                          # sans en-tête de navigateur : la page complète (ADR 0052)
        assert response.status_code == 200, url
        now[url] = measure(response.text)
    if os.environ.get("PATRICK_UPDATE_BUDGET"):
        BUDGET.write_text("{\n" + ",\n".join(f"  {json.dumps(u)}: {json.dumps(m)}" for u, m in now.items()) + "\n}\n", encoding="utf-8", newline="\n")
    budget = json.loads(BUDGET.read_text(encoding="utf-8"))

    found = [line for url in urls for line in overruns(url, now[url], budget)]

    assert not found, ("Page(s) plus lourde(s) de plus de 20 % :\n  " + "\n  ".join(found) + "\nQue faire : charger le bloc ajouté à l'ouverture "
                       "(`data-lazy-url`) ou partager ce qui se répète. Si ce poids est voulu, refaire les références avec "
                       "PATRICK_UPDATE_BUDGET=1 et ce même test, puis dire dans la PR pourquoi la page a grossi.")


def test_a_page_may_shrink_or_grow_by_a_fifth_but_not_more():
    budget = {"/a": {"octets": 1000, "elements": 100, "scripts": 6}, "/b": {"octets": 5000, "elements": 50, "scripts": 3}}
    assert overruns("/a", {"octets": 10, "elements": 1, "scripts": 0}, budget) == []
    assert overruns("/a", {"octets": 1200, "elements": 120, "scripts": 8}, budget) == []
    assert overruns("/a", {"octets": 1201, "elements": 100, "scripts": 6}, budget) == ["/a : 1201 octets de HTML, référence 1000 (+20%)"]
    assert overruns("/a", {"octets": 1000, "elements": 100, "scripts": 9}, budget) == ["/a : 9 scripts, référence 6 (+50%)"]
    assert overruns("/nouvelle", {"octets": 6000, "elements": 120, "scripts": 7}, budget) == []
    assert overruns("/nouvelle", {"octets": 6001, "elements": 120, "scripts": 7}, budget) != []


def test_the_measure_counts_elements_and_scripts_not_their_text():
    assert measure('<p>é</p><script>"<p>"</script><br><script src="x"></script>') == {"octets": 60, "elements": 4, "scripts": 2}
