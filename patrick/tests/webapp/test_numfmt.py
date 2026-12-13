"""Format des nombres unique (D23 des 200 idées, 2026-12-08) : `webapp/numfmt.py`."""
from __future__ import annotations

import math
import re
from pathlib import Path

from patrick.webapp import numfmt
from patrick.webapp.routes import wealth

TEMPLATES = Path(__file__).resolve().parents[2] / "patrick" / "webapp" / "templates"
# Les `'%.3f' | format(v)` des gabarits, antérieurs au filtre `num` : ce nombre ne peut que baisser.
LEGACY_FORMAT_MAX = 169
_LEGACY = re.compile(r"'%[^']*[fdeg%]'\s*\|\s*format")


def test_french_uses_narrow_no_break_space_thousands_and_decimal_comma():
    assert numfmt.number(1234567.891, 2) == "1 234 567,89"
    assert numfmt.eur(1234.5) == "1 234,50 €"
    assert numfmt.pct(0.125) == "12,5 %"
    assert numfmt.pct(0.125, 1, signed=True) == "+12,5 %"
    assert numfmt.pct(-0.125, 1, signed=True) == "-12,5 %"
    assert numfmt.number(2.5, 1, unit="j") == "2,5 j"


def test_english_uses_standard_separators_and_leading_euro():
    assert numfmt.number(1234567.891, 2, "en") == "1,234,567.89"
    assert numfmt.eur(1234.5, 2, "en") == "€1,234.50"
    assert numfmt.pct(0.125, 1, True, "en") == "+12.5%"


def test_missing_values_are_a_dash():
    for v in (None, math.nan, float("nan"), "abc"):
        assert numfmt.number(v) == "—"
        assert numfmt.eur(v) == "—"
        assert numfmt.pct(v) == "—"
        assert numfmt.qty(v) == "—"


def test_quantity_drops_decimals_only_when_whole():
    assert numfmt.qty(12.0) == "12"
    assert numfmt.qty(1234.5) == "1 234,5000"
    assert numfmt.qty(1234.5, "en") == "1,234.5000"


def test_wealth_filters_delegate_with_unchanged_output():
    assert wealth.fmt_eur(1234.5) == "1 234,50 €"
    assert wealth.fmt_eur(None) == "—"
    assert wealth.fmt_pct(0.0512, 2, signed=True) == "+5,12 %"
    assert wealth.fmt_qty(3) == "3"


def test_num_filter_follows_the_page_language():
    from patrick.webapp.app import templates
    tpl = templates.env.from_string("{{ v | num(1) }}|{{ v | num(1, unit='%', scale=100) }}|{{ none | num }}")
    assert tpl.render(v=0.25, lang="fr") == "0,2|25,0 %|—"
    assert tpl.render(v=0.25, lang="en") == "0.2|25.0%|—"


def test_legacy_printf_formats_in_templates_only_decrease():
    n = sum(len(_LEGACY.findall(p.read_text(encoding="utf-8"))) for p in TEMPLATES.rglob("*.html"))
    assert n <= LEGACY_FORMAT_MAX, (
        f"{n} `'%.Nf' | format(...)` dans les gabarits (plafond {LEGACY_FORMAT_MAX}) : utiliser le filtre `num` (webapp/numfmt.py)")


def test_model_metrics_keep_the_point_but_their_percentages_follow_the_page():
    """Audit v5 : « 51.0 % » et « 51,6 % » se côtoyaient sur la Synthèse. AUC et Brier gardent le point des articles."""
    from patrick.webapp import app as webapp_app

    fmt = webapp_app.templates.env.filters["pmfmt"]
    assert fmt({"lang": "fr"}, 0.516, "Acc_dir_p") == "51,6 %"
    assert fmt({"lang": "en"}, 0.516, "Acc_dir_p") == "51.6 %"
    assert fmt({"lang": "fr"}, 0.521, "AUC_dir") == "0.521"
