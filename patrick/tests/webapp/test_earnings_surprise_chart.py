"""AF42 : surprise et réaction du cours sur le même graphique, colonne par annonce."""
from __future__ import annotations

import re

from patrick.webapp import earnings_render as er

LABELS = {"title": "Surprise et réaction", "surprise": "Surprise", "reaction": "Réaction"}


def _h(day, surprise, car):
    return {"ann_date": day, "surprise_pct": surprise, "car": car}


HISTORY = [_h("2026-07-30", 5.0, 0.02), _h("2026-04-30", -4.0, 0.03), _h("2026-01-29", None, -0.01), _h("2025-10-30", 900.0, -0.05)]


def test_one_column_per_announcement_from_oldest_to_newest():
    svg = str(er.surprise_reaction_svg(HISTORY, LABELS))
    titles = re.findall(r"<title>([^<]*)</title>", svg)
    assert [t[:10] for t in titles] == ["2025-10-30", "2026-01-29", "2026-04-30", "2026-07-30"]
    assert "+900.0 %" in titles[0] and "-5.00 %" in titles[0] and "—" in titles[1]
    assert svg.count('data-part="surprise"') == 3 and svg.count('data-part="reaction"') == 4


def test_an_extreme_surprise_is_cut_and_marked_so_the_others_stay_readable():
    svg = str(er.surprise_reaction_svg(HISTORY, LABELS))
    heights = [float(h) for h in re.findall(r'data-part="surprise"[^>]* height="([\d.]+)"', svg)]
    assert svg.count("data-cut") == 1 and heights[0] < 20 * heights[1]


def test_agreement_counts_only_announcements_with_both_figures():
    assert er.surprise_agreement(HISTORY) == (1, 3)
    assert er.surprise_agreement([]) == (0, 0)


def test_without_any_surprise_there_is_no_chart():
    assert str(er.surprise_reaction_svg([_h("2026-01-01", None, 0.1)] * 3, LABELS)) == ""


def test_only_the_last_twenty_and_escaped_labels():
    many = [_h(f"20{y}-0{m}-01", 1.0, 0.01) for y in range(10, 26) for m in (1, 4)][::-1]
    svg = str(er.surprise_reaction_svg(many, {**LABELS, "title": '"><script>'}))
    assert len(re.findall("<title>", svg)) == 20 and "<script>" not in svg


def test_every_earnings_page_loads_the_scrolling_rule():
    """`table-wrap` n'avait aucun style : à 320 px le tableau élargissait toute la page (452 à 864 px)."""
    from pathlib import Path

    from patrick import webapp

    root = Path(webapp.__file__).parent
    assert "overflow-x: auto" in (root / "static/earnings.css").read_text(encoding="utf-8")
    for name in ("earnings", "earnings_title", "earnings_event"):
        assert "asset('earnings.css')" in (root / f"templates/{name}.html").read_text(encoding="utf-8"), name
