"""feature/nav-categories-registry -- `webapp/nav_registry.py` est la SEULE
source de la nav laterale (`base_v2.html`) : 4 categories fixes (PILOTAGE /
CLASSES D'ACTIFS / SIMULATION / PATRIMOINE), aucune page orpheline, aucun
lien de nav code en dur. Meme style que test_webapp_security_regressions.py :
vraies routes FastAPI + vrais templates Jinja, base SQLite isolee via
PATRICK_DB_PATH, pas de reseau (yfinance/fondamentaux monkeypatches)."""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from patrick.data.sources import fundamentals_source
from patrick.validation import equity_sufficiency
from patrick.webapp import nav_registry
from patrick.webapp.app import app
from patrick.webapp.i18n import core as i18n

TEMPLATES_DIR = Path(nav_registry.__file__).resolve().parent / "templates"

EXPECTED_CATEGORIES = ["pilotage", "modeles", "classes_actifs", "simulation", "patrimoine", "connaissances"]


@pytest.fixture(autouse=True)
def _isolated_env(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "patrick.db"))
    monkeypatch.setenv("PATRICK_STORE_ROOT", str(tmp_path / "store"))
    # /launch et /equities appellent yfinance (badge de suffisance) et les
    # fondamentaux -- stubs identiques a test_equity_asset_class.py.
    monkeypatch.setattr(
        equity_sufficiency.yfinance_source, "download_one",
        lambda symbol, start: pd.Series(np.arange(100, dtype=float)),
    )
    monkeypatch.setattr(fundamentals_source, "fetch_fundamentals",
                        lambda symbol: pd.DataFrame(columns=["fiscalDateEnding", "metric", "value"]))


def _app_get_paths() -> set[str]:
    return {
        r.path for r in app.routes
        if isinstance(r, APIRoute) and "GET" in r.methods
    }


# ---------------------------------------------------------------------------
# Structure du registre
# ---------------------------------------------------------------------------

def test_categories_are_the_six_fixed_ones_in_order():
    assert [c.key for c in nav_registry.CATEGORIES] == EXPECTED_CATEGORIES
    assert [c.label for c in nav_registry.CATEGORIES] == [
        "Pilotage", "Modèles", "Classes d'actifs", "Simulation", "Patrimoine", "Connaissances",
    ]


def test_every_entry_belongs_to_a_known_category():
    for entry in nav_registry.NAV_ENTRIES:
        assert entry.category in EXPECTED_CATEGORIES, entry


def test_no_duplicate_slug():
    slugs = [e.slug for e in nav_registry.NAV_ENTRIES]
    assert len(slugs) == len(set(slugs)), slugs


def test_no_duplicate_url_or_child_route():
    owned = [e.url for e in nav_registry.NAV_ENTRIES]
    owned += [c for e in nav_registry.NAV_ENTRIES for c in e.child_routes]
    assert len(owned) == len(set(owned)), owned


def test_no_duplicate_order_within_a_category():
    for cat in EXPECTED_CATEGORIES:
        orders = [e.order for e in nav_registry.NAV_ENTRIES if e.category == cat]
        assert len(orders) == len(set(orders)), (cat, orders)


# ---------------------------------------------------------------------------
# Resolution des routes / pages orphelines
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("entry", nav_registry.NAV_ENTRIES, ids=lambda e: e.slug)
def test_every_registry_url_resolves(entry):
    resp = TestClient(app).get(entry.url)
    assert resp.status_code == 200, (entry.url, resp.status_code)


def test_every_registry_route_is_declared_on_the_app():
    paths = _app_get_paths()
    for entry in nav_registry.NAV_ENTRIES:
        assert entry.url in paths, entry.url
        for child in entry.child_routes:
            assert child in paths, child


def test_the_old_launch_page_redirects_to_ml_keeping_its_query():
    resp = TestClient(app).get("/launch?target=ETH-USD&profile=quick", follow_redirects=False)
    assert resp.status_code == 308
    assert resp.headers["location"] == "/ml?target=ETH-USD&profile=quick"
    assert TestClient(app).get("/launch", follow_redirects=False).headers["location"] == "/ml"


def test_child_route_target_page_resolves():
    """Route enfant parametree : une cible connue de l'univers doit rendre."""
    resp = TestClient(app).get("/targets/^VIX")
    assert resp.status_code == 200


def test_no_orphan_page_route():
    """Toute route GET de l'app est soit une page du registre (url ou route
    enfant), soit declaree non-page (API/JSON/fichier/redirect). Ajouter une
    page sans passer par le registre fait echouer ce test."""
    registered = set(nav_registry.registered_routes())
    orphans = sorted(
        p for p in _app_get_paths()
        if p not in registered and not nav_registry.is_non_page_route(p)
    )
    assert orphans == []


def test_non_page_declarations_do_not_shadow_registry_pages():
    for route in nav_registry.registered_routes():
        assert not nav_registry.is_non_page_route(route), route


# ---------------------------------------------------------------------------
# Rendu de la sidebar
# ---------------------------------------------------------------------------

def _sidebar(html: str) -> str:
    m = re.search(r'<nav class="sidebar-nav".*?</nav>', html, re.DOTALL)
    assert m is not None, "sidebar-nav introuvable"
    return m.group(0)


def _groups(sidebar_html: str) -> list[tuple[str, list[str]]]:
    """[(en-tete, [hrefs...]), ...] dans l'ordre du rendu."""
    out = []
    for g in re.finditer(r'<div class="sidebar-nav-group"[^>]*>(.*?)</div>', sidebar_html, re.DOTALL):
        body = g.group(1)
        heading = re.search(r'class="sidebar-nav-heading"[^>]*>([^<]*)<', body)
        hrefs = re.findall(r'<a href="([^"]+)"', body)
        out.append((heading.group(1).strip() if heading else None, hrefs))
    return out


def test_sidebar_is_grouped_by_category_with_section_headings():
    resp = TestClient(app).get("/")
    assert resp.status_code == 200
    groups = _groups(_sidebar(resp.text))

    expected = []
    for cat in nav_registry.CATEGORIES:
        entries = nav_registry.entries_for(cat.key)
        if entries:
            expected.append((cat.label.replace("'", "&#39;"), [e.url for e in entries]))
    assert groups == expected

    headings = [h for h, _ in groups]
    assert headings[0] == "Pilotage"                      # casse de phrase (v5) : plus de capitales espacées
    assert "Classes d&#39;actifs" in headings


def test_empty_category_is_not_rendered(monkeypatch):
    """Une categorie sans entree ne produit ni section ni en-tete -- teste sur
    un registre reduit, independamment du contenu courant de NAV_ENTRIES."""
    subset = tuple(e for e in nav_registry.NAV_ENTRIES if e.category != "simulation")
    monkeypatch.setattr(nav_registry, "NAV_ENTRIES", subset)
    keys = [s["key"] for s in nav_registry.nav_sections("/")]
    assert "simulation" not in keys
    resp = TestClient(app).get("/")
    side = _sidebar(resp.text)
    assert 'id="nav-cat-simulation"' not in side
    assert 'href="/simulate"' not in side


def test_patrimoine_category_lists_accounts_and_movements():
    """Roadmap bloc 4 : PATRIMOINE n'est plus vide -- comptes et mouvements,
    URLs a plat pour qu'une seule entree s'allume a la fois."""
    side = _sidebar(TestClient(app).get("/").text)
    assert 'id="nav-cat-patrimoine"' in side
    assert 'href="/patrimoine"' in side and 'href="/mouvements"' in side
    current = re.findall(r'<a href="([^"]+)"[^>]*aria-current="page"',
                         _sidebar(TestClient(app).get("/mouvements").text))
    assert current == ["/mouvements"]


def test_sidebar_links_all_registry_entries_exactly_once():
    resp = TestClient(app).get("/")
    hrefs = re.findall(r'<a href="([^"]+)"', _sidebar(resp.text))
    assert sorted(hrefs) == sorted(e.url for e in nav_registry.NAV_ENTRIES)


@pytest.mark.parametrize("path, expected_current", [
    ("/", "/"),
    ("/ml", "/ml"),
    ("/runs", "/runs"),
    ("/commodities", "/commodities"),
    ("/simulate", "/simulate"),
    ("/fonds", "/fonds"),
    ("/portfolio", "/portfolio"),
])
def test_sidebar_active_state_follows_current_route(path, expected_current):
    resp = TestClient(app).get(path)
    assert resp.status_code == 200
    current = re.findall(r'<a href="([^"]+)"[^>]*aria-current="page"', _sidebar(resp.text))
    assert current == [expected_current]


def test_active_state_rule_matches_legacy_prefix_behaviour():
    """Regle historique de base_v2.html : `/` exact, les autres par prefixe (donc /runs/{id}/detail allume Historique) ; depuis l'audit
    d'interface, une page enfant declaree dans `child_routes` allume aussi son entree (/targets/{ticker} -> Univers)."""
    by_slug = {e.slug: e for e in nav_registry.NAV_ENTRIES}
    assert nav_registry.is_active(by_slug["synthese"], "/")
    assert not nav_registry.is_active(by_slug["synthese"], "/runs")
    assert nav_registry.is_active(by_slug["runs"], "/runs/abc/detail")
    lit = [e.slug for e in nav_registry.NAV_ENTRIES if nav_registry.is_active(e, "/targets/^VIX")]
    assert lit == ["universe"]
    assert [e.slug for e in nav_registry.NAV_ENTRIES if nav_registry.is_active(e, "/compare-runs")] == ["runs"]
    assert not any(nav_registry.is_active(e, "/targets") for e in nav_registry.NAV_ENTRIES)


def test_base_template_has_no_hardcoded_nav_link():
    """Anti-duplication : la nav laterale ne contient plus aucun href en dur,
    tout vient du registre."""
    src = (TEMPLATES_DIR / "base_v2.html").read_text(encoding="utf-8")
    m = re.search(r'<nav class="sidebar-nav".*?</nav>', src, re.DOTALL)
    assert m is not None
    assert 'href="/' not in m.group(0)


def test_no_other_template_defines_a_sidebar_nav():
    for tpl in TEMPLATES_DIR.glob("*.html"):
        if tpl.name == "base_v2.html":
            continue
        assert "sidebar-nav" not in tpl.read_text(encoding="utf-8"), tpl.name


def test_sidebar_labels_are_translated():
    client = TestClient(app)
    client.cookies.set(i18n.LANG_COOKIE, "en")
    resp = client.get("/")
    side = _sidebar(resp.text)
    assert ">Overview<" in side
    assert "Asset classes" in side


# ---------------------------------------------------------------------------
# Arborescence : dossiers (style explorateur de VS Code)
# ---------------------------------------------------------------------------

def test_every_group_is_used_and_every_entry_group_exists_in_its_category():
    keys = {(g.category, g.key) for g in nav_registry.GROUPS}
    assert len(keys) == len(nav_registry.GROUPS), "cle de dossier dupliquee dans une categorie"
    for g in nav_registry.GROUPS:
        assert g.category in EXPECTED_CATEGORIES, g
        assert any(e.category == g.category and e.group == g.key for e in nav_registry.NAV_ENTRIES), f"dossier vide : {g}"
    for e in nav_registry.NAV_ENTRIES:
        assert not e.group or (e.category, e.group) in keys, f"dossier inconnu pour {e.slug}"


def test_the_tree_holds_exactly_the_flat_entries_and_a_folder_takes_its_first_entry_place():
    for section in nav_registry.nav_sections("/"):
        flat = [e["slug"] for e in section["entries"]]
        from_tree = [leaf["slug"] for node in section["nodes"]
                     for leaf in (node["entries"] if node["type"] == "folder" else [node])]
        assert sorted(flat) == sorted(from_tree), section["key"]
        # un dossier n'apparait qu'une fois, a la place de sa premiere entree
        folder_keys = [n["key"] for n in section["nodes"] if n["type"] == "folder"]
        assert len(folder_keys) == len(set(folder_keys))


def test_the_folder_holding_the_current_page_is_open_and_the_others_are_closed():
    html = TestClient(app).get("/runs").text
    side = _sidebar(html)
    opened = re.search(r'<li class="nav-folder" data-nav-key="pilotage/suivi" data-has-active>\s*'
                       r'<button[^>]*aria-expanded="true"', side)
    assert opened is not None
    closed = re.search(r'<li class="nav-folder" data-nav-key="pilotage/signaux">\s*<button[^>]*aria-expanded="false"[^>]*>[^<]*</button>\s*'
                       r'<ul class="nav-tree" id="nav-list-pilotage-signaux" hidden>', side)
    assert closed is not None


def test_folder_and_category_headings_are_buttons_that_control_their_list():
    side = _sidebar(TestClient(app).get("/").text)
    for key in EXPECTED_CATEGORIES:
        assert re.search(rf'<button type="button" class="sidebar-nav-heading" id="nav-cat-{key}" aria-expanded="(true|false)" '
                         rf'aria-controls="nav-list-{key}">', side), key
        assert f'<ul class="nav-tree" id="nav-list-{key}"' in side


def test_tree_labels_are_translated():
    side = _sidebar(TestClient(app).get("/?lang=en").text)
    for label in ("Model tracking", "Signals", "Research", "Markets"):
        assert f">{label}<" in side, label


def test_a_course_page_lights_only_the_courses_entry():
    """`/connaissances` (Parcours) est un préfixe de `/connaissances/cours/...` : seule l'entrée la plus précise est la page courante."""
    from patrick.webapp.nav_registry import NAV_ENTRIES, is_active
    for path, slug in (("/connaissances", "knowledge_hub"), ("/connaissances/cours/econometrie", "knowledge_courses"),
                       ("/connaissances/dictionnaire", "knowledge_dictionary"), ("/runs/run1/detail", "runs")):
        assert [e.slug for e in NAV_ENTRIES if is_active(e, path)] == [slug], path


# ---------------------------------------------------------------------------
# Onglets entre pages sœurs (ADR 0052) : une entrée de menu par sujet
# ---------------------------------------------------------------------------

def test_sister_pages_share_one_menu_entry_and_keep_their_address():
    entries = {e.url: e for e in (*nav_registry.NAV_ENTRIES, *nav_registry.UTILITY_ENTRIES)}
    for group in nav_registry.PAGE_TABS:
        first, *others = [tab.url for tab in group]
        assert first in entries and others, group
        for url in others:
            assert url not in entries and url in entries[first].child_routes, url
            assert nav_registry.is_active(entries[first], url)


@pytest.mark.parametrize("path", [tab.url for group in nav_registry.PAGE_TABS for tab in group])
def test_a_page_with_sisters_shows_its_tabs_and_marks_the_current_one(path):
    html = TestClient(app).get(path).text
    tabs = re.search(r'<nav class="run-tabs page-tabs".*?</nav>', html, re.DOTALL).group(0)
    group = next(g for g in nav_registry.PAGE_TABS if any(t.url == path for t in g))
    assert re.findall(r'<a href="([^"]+)"', tabs) == [t.url for t in group]
    assert re.findall(r'<a href="([^"]+)" aria-current="page"', tabs) == [path]


def test_a_page_reached_by_a_tab_stays_in_the_palette_and_in_split():
    from patrick.webapp import page_assets
    from patrick.webapp.routes import workbench
    tabbed = {p["url"] for p in nav_registry.tab_pages()}
    assert tabbed == {"/decisions", "/sante-statistique", "/variables", "/data-quality", "/audit-fuite", "/diagnostics"}
    for listed in (page_assets.palette("fr"), workbench.split_pages("en")):
        urls = [p["url"] for p in listed]
        assert tabbed <= set(urls) and len(urls) == len(set(urls))
    assert "run-tabs page-tabs" not in TestClient(app).get("/runs").text
