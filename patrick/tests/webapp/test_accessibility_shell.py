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
    # les pastilles d'état sont des fonds de couleur : sans exception, ce mode les efface
    dots = re.search(r":is\(([^{]*)\)::before \{ forced-color-adjust: none; \}", block).group(1)
    assert all(name in dots for name in (".status-badge", ".run-toast", ".home-action > a", ".algo-tag"))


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


# --- CO24, AF26, AF27 -----------------------------------------------------------------------------------------------------------

def test_leaving_a_modified_launch_page_asks_first():
    shell = _read("shell.js")
    block = shell.split("CO24", 1)[1]
    assert "beforeunload" in block and "#run-form, #rl-form, #ml-rule-form" in block
    # l'écoute ne vit que pendant une modification : posée en permanence, elle priverait la page du retour arrière instantané
    assert 'removeEventListener("beforeunload"' in block
    # un lancement refusé n'a rien enregistré : la question doit revenir quand le bouton se réactive avec une erreur affichée
    assert "MutationObserver" in block and "#rl-errors" in block and ".fund-form-error" in block


def test_three_level_pages_show_where_they_sit():
    client = TestClient(app)
    course = client.get("/connaissances/cours/econometrie").text
    event = client.get("/resultats/evenement?symbol=AAPL&day=2026-10-30").text
    title = client.get("/resultats/titre/AAPL").text
    for html in (course, event, title):
        assert "is-top-page" not in html
    trail = event.split('class="topbar-crumbs"', 1)[1].split("</div>", 1)[0]
    assert 'href="/resultats"' in trail and 'href="/resultats/titre/AAPL"' in trail and "2026-10-30" in trail


_TEMPLATES = _STATIC.parent / "templates"
# Rien ne manque ici : l'état vide est une bonne nouvelle, ou sa phrase dit déjà la raison et ce qui le remplira.
_SELF_EXPLAINED = {"portfolio_no_contradiction", "news_agenda_no_data", "val_unavailable"}


def test_an_empty_state_says_why_or_what_to_do():
    bare = []
    for path in _TEMPLATES.glob("*.html"):
        for key, rest in re.findall(r"\{\{ empty_state\(t\('(\w+)'\)(.*?)\) \}\}", path.read_text(encoding="utf-8")):
            if not rest and key not in _SELF_EXPLAINED:
                bare.append((path.name, key))
    assert not bare


def test_empty_states_that_a_page_can_fill_link_to_it():
    expected = {
        "hypotheses.html": "hyp_empty", "leak_audit.html": "la_empty", "_champion_history.html": "ch_none", "_model_set.html": "ms_none",
        "_champion_regimes.html": "cr_none", "_price_signals.html": "ps_no_champion", "_fund_rule_form_block.html": "fund_rule_no_model",
        "_home_funds.html": "hf_empty", "mouvements.html": "mv_no_account", "patrimoine.html": "mv_no_account", "portfolio.html": "pf_hrp_empty",
        "_portfolio_bl.html": "pf_bl_empty", "patrimoine_account.html": "pat_chart_none", "target.html": "shap_no_model",
    }
    missing = []
    for name, key in expected.items():
        line = next(text for text in (_TEMPLATES / name).read_text(encoding="utf-8").splitlines() if f"t('{key}')" in text and "empty_" in text)
        if not re.search(r"'(/\w+|#[\w-]+)", line) and "dialog=" not in line:
            missing.append(name)
    assert not missing


def test_a_page_restored_by_the_back_button_follows_the_current_settings():
    """RA17 : le navigateur restaure la page telle qu'on l'a quittée ; la langue ou le thème ont pu changer entre-temps."""
    block = _read("shell.js").split("RA17", 1)[1]
    assert '"pageshow"' in block and "persisted" in block and "patrick_lang" in block
