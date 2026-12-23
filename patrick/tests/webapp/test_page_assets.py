"""Scripts et données communes des pages (`webapp/page_assets.py`) : rien d'inutile, rien qui bloque l'affichage, rien de recopié."""
from __future__ import annotations

import gzip
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from page_support import shared_data

from patrick.webapp import app as web
from patrick.webapp import instruments, page_assets
from patrick.webapp.i18n import core as i18n

WEBAPP = Path(web.__file__).resolve().parent
TEMPLATES, STATIC = WEBAPP / "templates", WEBAPP / "static"
# Gabarits qu'une autre branche modifie au 23/12/2026 : leurs scripts gardent l'ancienne forme, à passer en `defer` ensuite.
STILL_BLOCKING = {"simulate.html", "risque.html", "donnees.html"}
PAGES = ["/", "/runs", "/runs?vue=analyses", "/predictions", "/fonds", "/simulate", "/risque", "/donnees", "/ml", "/dl", "/rl", "/news", "/resultats",
         "/exploration", "/econometrie", "/garde-fous", "/connaissances/dictionnaire", "/reglages", "/commodities", "/targets/AAPL", "/a-faire/failures"]


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "patrick.db"))
    monkeypatch.setenv("PATRICK_STORE_ROOT", str(tmp_path / "store"))
    return TestClient(web.app)


def _scripts(html: str) -> list[tuple[str, bool]]:
    return [(m[1], "defer" in m[2]) for m in re.finditer(r'<script src="(?:/static|/api/ui-data)/([\w.-]+\.js)[^"]*"([^>]*)>', html)]


# ------------------------------------------------------------------------------------------------ RA10, RA11
def test_a_page_without_charts_does_not_load_the_chart_engine(client):
    names = [n for n, _ in _scripts(client.get("/connaissances/cours").text)]
    assert not {"chart_kit.js", "names.js", "noms.js", "market.js", "asset_stats.js", "shap_waterfall.js", "ticker.js"} & set(names)


@pytest.mark.parametrize("url", PAGES)
def test_dependencies_run_before_the_scripts_that_use_them(client, url):
    """L'ordre d'exécution : d'abord les scripts sans `defer`, puis les autres, chacun dans l'ordre du document."""
    response = client.get(url)
    if response.status_code == 404:
        pytest.skip(f"{url} absente")
    scripts = _scripts(response.text)
    order = [n for n, d in scripts if not d] + [n for n, d in scripts if d]
    assert len(order) == len(set(order)), "un script chargé deux fois"
    assert order.index("plural.js") < order.index("ui.js")
    for name in order:
        for kit in page_assets.script_needs(name):
            assert kit in order and order.index(kit) < order.index(name), (url, name, kit)
        if name not in ("plural.js", "ui.js"):
            assert order.index("ui.js") < order.index(name), (url, name)
    if "names.js" in order:
        assert order.index("noms.js") < order.index("names.js")


def test_no_page_script_blocks_the_display():
    blocking = {p.name for p in TEMPLATES.glob("*.html") if p.name != "base_v2.html"
                and re.search(r'<script src="[^"]+"></script>', p.read_text(encoding="utf-8"))}
    assert blocking <= STILL_BLOCKING


def test_a_blocking_script_gets_its_dependencies_first_and_blocking_too(client):
    plan = page_assets.for_page('<script src="/static/simulate.js?v=1"></script>', "fr", i18n.js_strings("fr", "/simulate"))
    assert [h.get("static") for h in plan["head"]][-1] == "names.js" and all(not h["defer"] for h in plan["head"])


def test_page_specific_footer_scripts_follow_their_marker():
    assert page_assets.for_page('<div class="card asset-panel" data-symbol="AAPL">', "fr")["foot"] == ["asset_stats.js"]
    assert page_assets.for_page("<p>rien</p>", "fr")["foot"] == []


def test_an_old_server_still_renders_the_hot_reloaded_template(client, monkeypatch):
    """Gabarits relus à chaud par un serveur démarré avant la mise à jour : `page_scripts` n'existe pas, tout est chargé comme avant."""
    monkeypatch.delitem(web.templates.env.globals, "page_scripts")
    html = client.get("/ml").text
    names = [n for n, _ in _scripts(html)]
    assert {"chart_kit.js", "names.js", "market.js", "asset_stats.js"} <= set(names)
    for block in ("i18n-data", "instrument-names", "cmdk-data", "glossary-data", "glossary-labels"):
        assert f'<script id="{block}" type="application/json">' in html


# ------------------------------------------------------------------------------------------------ RA14, RA15
def test_common_data_is_no_longer_copied_into_each_page(client):
    html = client.get("/connaissances/cours").text
    for block in ("i18n-data", "instrument-names", "cmdk-data", "glossary-data", "glossary-labels"):
        assert f'id="{block}"' not in html
    assert len(html) < 90_000            # 181 Ko le 23/12/2026 avant ce lot


@pytest.mark.parametrize("lang", ["fr", "en"])
@pytest.mark.parametrize("path", ["/", "/ml", "/runs?vue=analyses", "/news", "/resultats", "/garde-fous", "/exploration"])
def test_scripts_receive_exactly_the_texts_of_the_page(client, path, lang):
    html = client.get(f"{path}{'&' if '?' in path else '?'}lang={lang}").text
    assert shared_data(client, html)["I18N"] == i18n.js_strings(lang, "/analyses" if "analyses" in path else path)
    assert 'id="i18n-data"' not in html                                # tout vient d'un lot connu, rien n'est posé dans la page


def test_unknown_texts_stay_in_the_page_instead_of_being_lost():
    plan = page_assets.for_page("", "fr", {**i18n.js_strings("fr", ""), "nouveau": "texte"})
    assert plan["extra_texts"] == {"nouveau": "texte"}


def test_shared_files_are_kept_for_a_year_only_under_their_own_version(client):
    url = page_assets.data_url("ui", "fr")
    assert "immutable" in client.get(url).headers["cache-control"]
    assert client.get(url[:-2] + "zz").headers["cache-control"] == "no-cache"
    assert page_assets.data_url("ui", "en") != url                     # la langue est dans l'adresse : le changement est immédiat
    assert client.get("/api/ui-data/inconnu.js").status_code == 404
    assert client.get("/api/ui-data/ui.js?lang=de").status_code == 404
    assert client.get("/api/ui-data/textes.js?page=/n-existe-pas").status_code == 404


def test_a_name_learned_later_changes_the_address(monkeypatch):
    before = page_assets.data_url("noms", "fr")
    monkeypatch.setitem(instruments._learned, "ZZZ.TEST", ("stock", "Zed"))
    assert page_assets.data_url("noms", "fr") != before


# ------------------------------------------------------------------------------------------------ RA13
def test_static_files_are_compressed_once_per_version(client, monkeypatch):
    web._PACKED.clear()
    calls = []
    real = gzip.compress
    monkeypatch.setattr(web.gzip, "compress", lambda *a, **k: calls.append(1) or real(*a, **k))
    url = web.asset("patrick.css")
    first, second = client.get(url), client.get(url)
    assert calls == [1]
    assert first.headers["content-encoding"] == "gzip" and "Accept-Encoding" in first.headers["vary"]
    assert first.content == second.content == (STATIC / "patrick.css").read_bytes()          # une seule couche de compression
    assert int(first.headers["content-length"]) < 30_000 and "immutable" in first.headers["cache-control"]


def test_static_files_without_gzip_support_and_revalidation(client):
    url = web.asset("shell.js")
    plain = client.get(url, headers={"Accept-Encoding": "identity"})
    assert "content-encoding" not in plain.headers and "Accept-Encoding" in plain.headers["vary"]
    etag = client.get("/static/shell.js").headers["etag"]
    again = client.get("/static/shell.js", headers={"If-None-Match": etag})
    assert again.status_code == 304 and not again.content
