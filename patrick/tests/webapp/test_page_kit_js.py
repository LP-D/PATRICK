"""Modules communs des scripts (docs/design/suivi-et-vitesse-ressentie.md) : suivi périodique (`static/watch.js`, PE2) et ses emplois (PE1, CO10), petites fonctions
(`static/page_kit.js`, PR5), vitesse ressentie (`static/vitals.js`, PE10), résultats chargés à la demande (PE5), police à chasse fixe (PE8)."""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from patrick.webapp import page_assets
from patrick.webapp.app import app

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "patrick" / "webapp" / "static"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "patrick.db"))
    monkeypatch.setenv("PATRICK_STORE_ROOT", str(tmp_path / "store"))
    return TestClient(app)


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js absent")
@pytest.mark.parametrize("script", ["watch", "page_kit", "tracking", "target_greying"])
def test_under_node(script):
    done = subprocess.run(["node", str(ROOT / "tests" / "js" / f"{script}.test.js")], capture_output=True, text=True, encoding="utf-8", timeout=60, check=False)
    assert done.returncode == 0, f"{done.stdout}\n{done.stderr}"


def test_no_script_keeps_its_own_copy_of_the_common_functions():
    """Remplir un texte passe par `PatrickKit.fill`. Restent à part : `T` d'analysis_kit (garde `{clé}` pour null), chart_kit (sert aussi sans page_kit), simulate et trial_budget
    (valeurs traitées autrement)."""
    own = {p.name for p in STATIC.glob("*.js") if re.search(r"PatrickPlural\([^\n]*\)\s*\.replace\(/", p.read_text(encoding="utf-8"))}
    assert own == {"page_kit.js", "analysis_kit.js", "chart_kit.js", "simulate.js", "trial_budget.js"}


@pytest.mark.parametrize(("url", "host", "script"), [("/strategies", "st-app", "strategies_results.js"), ("/placements", "pl-app", "placements_results.js")])
def test_results_code_comes_later_with_everything_it_needs(client, url, host, script):
    html = client.get(url).text
    later = re.findall(r"/static/([\w.-]+\.js)", re.search(rf'id="{host}" data-results="([^"]+)"', html)[1])
    first = re.findall(r'<script src="/static/([\w.-]+\.js)', html)
    assert later[-1] == script and not set(later) & set(first)
    needs = {n for name in later for n in page_assets.script_needs(name)}
    assert needs - {"names.js"} <= set(later) | set(first), needs
    assert all((STATIC / name).is_file() for name in later)


def test_the_refresh_bar_brings_its_modules_once(client):
    html = client.get("/runs?vue=analyses").text + client.get("/predictions").text
    assert "refresh_bar.js" in html
    for page in ("/predictions", "/fonds"):
        names = re.findall(r'<script src="/static/([\w.-]+\.js)', client.get(page).text)
        if "refresh_bar.js" in names:
            assert names.count("watch.js") == names.count("page_kit.js") == names.count("refresh_bar.js") == 1
            assert names.index("watch.js") < names.index("refresh_bar.js")


def test_the_monospace_font_is_asked_early_only_where_it_shows(client):
    font = '<link rel="preload" href="/static/fonts/jetbrainsmono-latin.woff2"'
    assert font not in client.get("/strategies").text
    assert font in client.get("/diagnostics").text


def test_every_monospace_rule_is_known_to_the_early_font():
    """Une nouvelle règle en `--mono` doit entrer dans `page_assets.MONO`, sinon sa page n'aurait la police qu'après l'affichage."""
    css = "".join((STATIC / f).read_text(encoding="utf-8") for f in ("patrick.css", "patrick-pages.css"))
    selectors = re.findall(r"([^{}]+)\{[^{}]*font-family: var\(--mono\)", re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL))
    assert selectors
    samples = {"code": "<code>", "pre": "<pre>", "textarea": "<textarea>", "readonly": '<input readonly>', ".log-tail": '<p class="log-tail">',
               ".config-dump": '<p class="config-dump">', ".session-context": '<p class="session-context">', ".earn-textarea": '<p class="earn-textarea">'}
    on_demand = (".hc-run-id",)                                          # montré au survol, au focus ou à la sélection : rien à charger d'avance
    for selector in selectors:
        if any(mark in selector for mark in on_demand):
            assert ":hover" in selector, selector.strip()
            continue
        known = [html for mark, html in samples.items() if mark in selector]
        assert known and all(page_assets.MONO.search(html) for html in known), selector.strip()
    assert not page_assets.MONO.search('<p class="pk-mono">12</p>')


def test_speed_measures_never_leave_the_browser():
    source = (STATIC / "vitals.js").read_text(encoding="utf-8")
    assert not re.search(r"\b(?:fetch|sendBeacon|XMLHttpRequest|WebSocket|EventSource|Image)\b", source)
    assert "location.search" not in source and "location.href" not in source
