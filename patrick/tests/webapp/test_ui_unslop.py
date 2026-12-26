"""Garde-fous de la passe de finition (12/12) : colonnes par classe, éléments masqués, sens des couleurs, petits textes."""
import re
from pathlib import Path

import pytest

from patrick.webapp import app as webapp
from patrick.webapp.i18n import core as i18n
from patrick.webapp.visual_tags import asset_class_key

STATIC = Path(webapp.__file__).parent / "static"
CSS = "\n".join((STATIC / n).read_text(encoding="utf-8") for n in ("patrick.css", "patrick-pages.css", "analysis.css", "knowledge.css"))


@pytest.mark.parametrize("status, label", [("done", "terminé"), ("stopped", "arrêté"), ("failed", "échec"), ("inconnu", "inconnu"), (None, "—")])
def test_a_run_status_is_shown_in_the_language_of_the_page(status, label):
    assert webapp.run_status_label(status) == label


def test_every_run_status_is_translated_in_both_languages():
    for status in ("done", "running", "queued", "failed", "error", "stopped", "shadow"):
        entry = i18n.STRINGS[f"run_st_{status}"]
        assert entry["fr"] and entry["en"] and entry["fr"] != entry["en"]


def test_a_fall_is_red_and_never_a_warning():
    for table in (webapp._PREDICTION_SIGNALS, webapp._PREDICTION_SIGNALS_ALPHA):
        assert "warning" not in repr(table) and "error" in repr(table)
    assert ".cls-sig-warning" not in CSS and ".cls-sig-error" in CSS


def test_components_with_their_own_display_still_obey_hidden():
    rule = re.search(r":is\(button, ([^)]*)\)\[hidden\] \{ display: none; \}", CSS)
    assert rule, "la règle qui rend `hidden` aux composants a disparu"
    for name in (".btn-secondary", ".btn-ghost", ".sidebar-nav-group", ".machine-chip", ".exp-check"):
        assert name in rule.group(1)


def test_history_column_widths_follow_classes_not_ranks():
    assert not re.search(r"\.history-table-(?:cls|rl)[^{]*nth-child", CSS)
    for name in ("kind", "state", "m1", "gap", "dm", "actions", "verdict", "excess", "dsr"):
        assert f".hc-{name}" in CSS, name


def _rl_table_layout():
    """Colonnes du tableau RL (gabarit), leurs largeurs fixes et les paliers qui les masquent (feuille de style)."""
    template = (STATIC.parent / "templates" / "runs.html").read_text(encoding="utf-8")
    head = template.split('history-table-rl"', 1)[1].split("</thead>", 1)[0]
    columns = re.findall(r'<th scope="col" class="[^"]*\bhc-([\w-]+)', head)
    widths: dict[str, int] = {}
    for selector, value in re.findall(r"^(\.history-table(?:-rl)? [^{]*)\{[^}]*?(?<![-\w])width: (\d+)px", CSS, re.MULTILINE):
        for name in re.findall(r"\.hc-([\w-]+)", selector):
            if selector.startswith(".history-table-rl") or name not in widths:   # la règle propre au RL l'emporte
                widths[name] = int(value)
    tiers = {int(t): set(re.findall(r"\.hc-([\w-]+)", rule)) for t, rule in
             re.findall(r"@container runs \(max-width: (\d+)px\) \{ (\.history-table-rl [^{]*)\{ display: none; \}", CSS)}
    floor = int(re.search(r"^\.history-table \{[^}]*min-width: (\d+)px", CSS, re.MULTILINE).group(1))
    return columns, widths, tiers, floor


def test_the_name_of_an_rl_run_stays_readable_at_every_width():
    # En `table-layout: fixed`, le nom prend ce que laissent les colonnes fixes : il tombait à 0 px sous ~1 255 px de fenêtre.
    columns, widths, tiers, floor = _rl_table_layout()
    assert len(columns) == 14 and columns[1] == "name" and tiers
    assert all(c in widths for c in columns if c != "name"), "toute colonne RL sauf le nom a une largeur fixe"
    assert not {"name", "verdict", "excess"} & set().union(*tiers.values())   # jamais le nom, la lecture ni l'écart annuel
    for room in [floor] + [t + 1 for t in tiers]:   # la place la plus étroite de chaque palier
        hidden = set().union(*(names for t, names in tiers.items() if room <= t))
        fixed = sum(widths[c] for c in columns if c != "name" and c not in hidden)
        assert max(room, floor) - fixed >= 120, (room, fixed)


def test_the_suspect_tag_is_never_cut_with_the_name_of_the_run():
    template = (STATIC.parent / "templates" / "runs.html").read_text(encoding="utf-8")
    assert '· {{ r.horizon | hlabel }}</span>{% if r.partial %}' in template           # le titre se coupe, le repère est à côté de lui
    assert ".hc-name-line > .tag { flex: none; }" in CSS


def test_no_text_rule_goes_below_eleven_pixels():
    assert re.findall(r"font-size: ?(?:[1-9]|10)(?:\.\d+)?px", CSS) == []


def test_a_synthetic_target_keeps_the_class_of_its_asset():
    assert asset_class_key("EURUSD=X__val") == asset_class_key("EURUSD=X") == "fx"
    assert asset_class_key("AAPL__alpha_SPY") == asset_class_key("AAPL")
