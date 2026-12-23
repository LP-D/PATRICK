"""Clavier, lecteur d'écran et réglages de lecture (idées CO21 à CO23, AF17, AF19, AF20). Le comportement lui-même est vérifié dans un
navigateur ; ces tests gardent les règles qui le rendent possible."""
from __future__ import annotations

import re
from pathlib import Path

from page_support import FullPageClient as TestClient

from patrick.webapp.app import app

_STATIC = Path(__file__).parents[2] / "patrick" / "webapp" / "static"


def _read(name: str) -> str:
    return (_STATIC / name).read_text(encoding="utf-8")


def test_the_skip_link_comes_first_and_reaches_a_focusable_main():
    html = TestClient(app).get("/vocabulary").text
    body = html.split("<body", 1)[1]
    assert re.search(r"<a\b[^>]*>", body).group(0) == '<a class="visually-hidden" href="#main">'
    assert re.search(r'<main\b[^>]*id="main"[^>]*tabindex="-1"', body)


def test_every_landmark_of_the_same_kind_has_its_own_name():
    body = TestClient(app).get("/vocabulary").text.split("<body", 1)[1]
    assert len(re.findall(r"<main\b", body)) == 1
    for kind in ("nav", "aside"):
        names = [re.search(r'aria-label(?:ledby)?="([^"]+)"', tag) for tag in re.findall(rf"<{kind}\b[^>]*>", body)]
        assert all(names), kind
        labels = [name.group(1) for name in names]
        assert len(set(labels)) == len(labels), labels


def test_panels_give_the_focus_back():
    shell = _read("shell.js")
    for opener in ("setKbdHelp", "setDrawer"):
        block = shell.split(f"function {opener}(open)", 1)[1].split("\n    }\n", 1)[0]
        assert "giveBack" in block, opener
    assert "run-panel-close" in _read("rows.js")


def test_clickable_rows_form_a_single_tab_stop():
    rows = _read("rows.js")
    assert "ArrowDown" in rows and "ArrowUp" in rows and "tabIndex" in rows


def test_windows_high_contrast_keeps_borders_focus_and_meaning():
    css = _read("patrick.css")
    block = css.split("@media (forced-colors: active)", 1)[1]
    for expected in ("CanvasText", "Highlight", "forced-color-adjust: none"):
        assert expected in block


def test_text_size_is_a_setting_that_scales_every_token():
    css = _read("patrick.css")
    tokens = re.findall(r"--fs-(xs|sm|base|md|lg|xl|2xl|title|hero): ([^;]+);", css)
    assert len(tokens) == 9 and all("var(--fs-scale)" in value for _, value in tokens)
    assert ':root[data-fontsize="large"]' in css and ':root[data-fontsize="larger"]' in css
    for name in ("patrick.css", "patrick-pages.css"):       # une hauteur de ligne figée couperait un texte agrandi
        assert not re.search(r"line-height: \d+px", _read(name)), name
    client = TestClient(app)
    assert 'data-local-pref="patrick-fontsize"' in client.get("/reglages").text
    assert "patrick-fontsize" in client.get("/vocabulary").text.split("</head>", 1)[0]      # posé avant le premier affichage


def test_run_state_is_announced_once_not_at_every_refresh():
    app_js = _read("app.js")
    assert "announceRun(data)" in app_js
    assert 'stepsList.removeAttribute("aria-live")' in app_js      # réécrite à chaque lecture : tout serait relu
