"""IM39 : deux communiqués successifs de la même banque et du même genre, comparés phrase à phrase. Textes inventés."""
from __future__ import annotations

import pandas as pd
import pytest

from patrick.text import statement_diff as sd
from patrick.text import store

OLD = ("The Committee decided to keep the rate at 3.00 percent. Growth has been solid in recent months. "
       "The Committee will meet again in March. Mr. Smith of the U.S. Office voted for the action.")
NEW = ("The Committee decided to raise the rate to 3.25 percent. Growth has been solid in recent months. "
       "Mr. Smith of the U.S. Office voted for the action. Energy costs are a new concern for households.")


def test_sentences_ignore_abbreviations_and_line_breaks():
    assert sd.sentences("Mr. Smith of the U.S. Office spoke. It ended.\nTitle without stop\nRates rose by 0.25 points.") == [
        "Mr. Smith of the U.S. Office spoke.", "It ended.", "Title without stop", "Rates rose by 0.25 points."]


def test_added_removed_changed_and_kept_sentences():
    d = sd.compare(OLD, NEW)
    assert d["n_kept"] == 2
    assert d["added"] == ["Energy costs are a new concern for households."]
    assert d["removed"] == ["The Committee will meet again in March."]
    assert len(d["changed"]) == 1
    words = d["changed"][0]
    assert "".join(t for op, t in words if op != "del").split() == ["The", "Committee", "decided", "to", "raise", "the", "rate", "to", "3.25", "percent."]
    assert "".join(t for op, t in words if op != "add").split() == ["The", "Committee", "decided", "to", "keep", "the", "rate", "at", "3.00", "percent."]


def test_a_figure_alone_is_a_change_and_the_same_text_is_not():
    assert len(sd.compare("Inflation was 2.1 percent in May.", "Inflation was 2.3 percent in May.")["changed"]) == 1
    same = sd.compare(OLD, OLD.replace("Growth has", "GROWTH  has"))
    assert same["n_kept"] == 4 and not (same["added"] or same["removed"] or same["changed"])


def test_an_empty_text():
    assert sd.compare("", "One sentence.")["added"] == ["One sentence."]


@pytest.mark.parametrize("source, title, kind", [
    ("rss:fed_monetary", "Federal Reserve issues FOMC statement", "decision"),
    ("rss:fed_monetary", "Minutes of the Federal Open Market Committee, June 16-17, 2026", "minutes"),
    ("rss:fed_monetary", "Minutes of the Board's discount rate meetings on June 8 and June 17, 2026", None),
    ("rss:ecb_press", "Monetary policy decisions", "decision"),
    ("rss:ecb_press", "First Last, Other Name: Monetary policy statement (with Q&A)", "statement"),
    ("rss:ecb_press", "Meeting of 28-29 October 2026", "minutes"),
    ("rss:boe_news", "Bank rate increased to 4% - November 2026 Monetary Policy Summary and Minutes", "decision"),
    ("rss:boe_news", "Financial Policy Committee Record – July 2026", "stability"),
    ("rss:boe_news", "Minutes of the Money Market Committee meeting – June 2026", None),
    ("rss:boc_press", "Bank of Canada raises the policy rate by 25 basis points to 2½%", "decision"),
    ("rss:boc_press", "Bank of Canada maintains the policy rate at 2¼%", "decision"),
    ("rss:boc_press", "Bank of Canada publishes its 2027 schedule for policy interest rate announcements", None),
])
def test_document_kinds(source, title, kind):
    assert sd.kind_of(source, title) == kind


def _doc(conn, source, title, day, text, status="ok"):
    store.add_items(conn, [store.NewsItem(source, "central_bank", title, day, title, first_seen_at="2026-12-23T00:00:00Z")])
    i = conn.execute("SELECT MAX(item_id) FROM news_item").fetchone()[0]
    conn.execute("INSERT INTO news_body (item_id, fetched_at, status, text) VALUES (?, '2026-12-23', ?, ?)", (i, status, text))
    conn.commit()
    return i


def test_pairs_are_consecutive_documents_of_the_same_bank_and_kind(conn):
    a = _doc(conn, "rss:fed_monetary", "Minutes of the Federal Open Market Committee, June", "2026-07-08T18:00:00Z", OLD)
    _doc(conn, "rss:ecb_press", "Meeting of 1-2 July 2026", "2026-07-20T11:00:00Z", OLD)
    _doc(conn, "rss:fed_monetary", "Minutes of the Federal Open Market Committee, unread", "2026-08-01T18:00:00Z", None, status="failed")
    b = _doc(conn, "rss:fed_monetary", "Minutes of the Federal Open Market Committee, July", "2026-08-19T18:00:00Z", NEW)
    assert [(p["new"]["item_id"], p["old"]["item_id"], p["kind"]) for p in sd.pairs(conn)] == [(b, a, "minutes")]
    out = sd.compare_document(conn, b)
    assert out["old"]["item_id"] == a and out["diff"]["n_kept"] == 2
    assert sd.compare_document(conn, a) is None and pd.notna(b)
