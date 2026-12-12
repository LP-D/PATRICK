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
    assert not re.search(r"\.history-table-cls[^{]*nth-child", CSS)
    for name in ("kind", "horizon", "state", "m1", "gap", "dm", "date", "actions"):
        assert f".hc-{name}" in CSS, name


def test_the_suspect_tag_is_never_cut_with_the_name_of_the_run():
    template = (STATIC.parent / "templates" / "runs.html").read_text(encoding="utf-8")
    assert '<span class="hc-name-text">{{ (r.name or r.run_id) | safe }}</span>' in template
    assert ".hc-name-line > .tag { flex: none; }" in CSS


def test_no_text_rule_goes_below_eleven_pixels():
    assert re.findall(r"font-size: ?(?:[1-9]|10)(?:\.\d+)?px", CSS) == []


def test_a_synthetic_target_keeps_the_class_of_its_asset():
    assert asset_class_key("EURUSD=X__val") == asset_class_key("EURUSD=X") == "fx"
    assert asset_class_key("AAPL__alpha_SPY") == asset_class_key("AAPL")
