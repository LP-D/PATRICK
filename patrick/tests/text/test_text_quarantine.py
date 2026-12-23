"""CO37 : une dépêche datée du futur ou sans fuseau est mise à part, gardée en base mais jamais agrégée (`text/store.py`)."""
from __future__ import annotations

import pandas as pd
import pytest

from patrick.text import aggregate, entities, readiness, service, sources, store

NOW = pd.Timestamp("2026-10-16 12:00:00", tz="UTC")
FEED = sources.Feed("press", "https://press.example/rss", "news")


def _rss(*entries):
    items = "".join(f"<item><title>{t}</title><link>https://x.example/{i}</link><pubDate>{p}</pubDate></item>"
                    for i, (t, p) in enumerate(entries))
    return f'<?xml version="1.0"?><rss version="2.0"><channel><title>x</title>{items}</channel></rss>'


def _refresh(conn, *entries):
    linker = entities.EntityLinker(names={"AAPL": "Apple"}, themes={})
    return service.refresh(conn, feeds=[FEED], fetch=lambda u: _rss(*entries), now=NOW, linker=linker, with_gdelt=False)


@pytest.mark.parametrize("stamp, expected, missing", [
    ("Fri, 16 Oct 2026 10:00:00 GMT", "2026-10-16T10:00:00Z", False),
    ("Fri, 16 Oct 2026 10:00:00 -0400", "2026-10-16T14:00:00Z", False),
    ("Fri, 16 Oct 2026 10:00:00 -0000", "2026-10-16T10:00:00Z", False),       # RFC 5322 : heure UTC, lieu inconnu
    ("Fri, 16 Oct 2026 10:00:00", "2026-10-16T10:00:00Z", True),
    ("Fri, 16 Oct 2026 10:00:00 XYZ", "2026-10-16T10:00:00Z", True),           # fuseau illisible = fuseau absent
    ("2026-10-16T10:00:00", "2026-10-16T10:00:00Z", True),
    ("2026-10-16T10:00:00+02:00", "2026-10-16T08:00:00Z", False),
    ("2026-10-16", "2026-10-16", False),                                       # date seule : le magasin la lit en fin de journée
    ("Fri, 16 Oct 2026", "2026-10-16", False),
])
def test_a_stamp_without_a_time_zone_is_reported_not_read_as_utc(stamp, expected, missing):
    item = sources.parse_feed(_rss(("Titre", stamp)), FEED, NOW).items[0]
    assert (item.published_at, item.tz_missing) == (expected, missing)


def test_future_dated_and_zoneless_items_are_kept_but_not_used(conn):
    _refresh(conn, ("Apple shares surge on profit", "Fri, 16 Oct 2026 10:00:00 GMT"),
             ("Apple shares plunge on losses", "Fri, 16 Oct 2026 18:00:00 GMT"),            # 6 h dans le futur
             ("Apple warns of weak demand", "Fri, 16 Oct 2026 09:00:00"))                    # sans fuseau
    assert len(store.load_items(conn)) == 3
    assert list(store.load_items(conn, max_lag_hours=72)["title"]) == ["Apple shares surge on profit"]
    assert store.set_aside_counts(conn) == {"future": 1, "no_timezone": 1}
    assert list(service.scored_items_for_symbol(conn, "AAPL")["title"]) == ["Apple shares surge on profit"]
    assert [i["title"] for i in service.item_feed(conn)] == ["Apple shares surge on profit"]
    days = pd.bdate_range("2026-10-12", "2026-10-20")
    counts = aggregate.features_for_symbol(conn, "AAPL", days, service.LEXICON, service.lexicon_version())["news_count_20d"]
    assert counts.max() == 1.0


def test_set_aside_items_do_not_move_the_counters(conn):
    _refresh(conn, ("Apple shares surge on profit", "Fri, 16 Oct 2026 10:00:00 GMT"),
             ("Apple launches a product", "Mon, 16 Nov 2026 10:00:00 GMT"))
    assert readiness.quick_counts(conn)["news_days"] == 1 and readiness.measure(conn).n_items == 1
    summary = service.summary(conn, now=NOW)
    assert summary["last_known_at"] == "2026-10-16T12:00:00Z" and summary["n_set_aside"] == 1


def test_a_small_clock_difference_and_a_plain_date_are_not_the_future(conn):
    _refresh(conn, ("Apple a", "Fri, 16 Oct 2026 12:10:00 GMT"), ("Apple b", "2026-10-16"))
    assert store.set_aside_counts(conn) == {"future": 0, "no_timezone": 0}
    assert len(store.load_items(conn, max_lag_hours=72)) == 2


def test_a_set_aside_item_does_not_lower_the_novelty_of_the_next_one(conn):
    _refresh(conn, ("Apple shares surge on record profit", "Fri, 16 Oct 2026 09:00:00"))
    later = NOW + pd.Timedelta(hours=2)
    service.refresh(conn, feeds=[FEED], now=later, linker=entities.EntityLinker(names={}, themes={}),
                    fetch=lambda u: _rss(("Apple shares surge on record profit today", "Fri, 16 Oct 2026 13:00:00 GMT")))
    nov = store.load_scores(conn, service.NOVELTY, service.NOVELTY_VERSION).set_index("item_id")["score"]
    assert nov.iloc[-1] == 1.0
