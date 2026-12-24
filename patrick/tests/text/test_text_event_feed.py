"""RA32 et AF41 : fil lu par pages de 30 événements, une ligne par événement avec ses dépêches et ses sources."""
from __future__ import annotations

import pandas as pd

from patrick.text import service, store

T0 = pd.Timestamp("2026-10-12 09:00:00", tz="UTC")


def _add(conn, *rows):
    """(source, titre, heures après T0)"""
    store.add_items(conn, [store.NewsItem(f"rss:{s}", "news", title, (T0 + pd.Timedelta(hours=h)).isoformat(), title,
                                          first_seen_at=(T0 + pd.Timedelta(hours=h)).isoformat()) for s, title, h in rows])


def _many(conn, n, start=0):
    _add(conn, *[("a", f"word{i}x other{i}y thing{i}z", start + i) for i in range(n)])


def test_one_line_per_event_with_its_sources(conn):
    _add(conn, ("a", "Oil prices plunge after sanctions are lifted", 0), ("b", "Oil prices plunge after sanctions are lifted today", 1),
         ("b", "Oil prices plunge as sanctions are lifted", 2), ("a", "Apple shares surge", 3))
    page = service.event_feed(conn)
    assert [g["title"] for g in page["groups"]] == ["Apple shares surge", "Oil prices plunge after sanctions are lifted"]
    oil = page["groups"][1]
    assert oil["n_items"] == 3 and oil["n_sources"] == 2 and [i["source"] for i in oil["others"]] == ["rss:b", "rss:b"]
    assert page["next"] is None


def test_pages_follow_each_other_without_hole_or_repeat(conn):
    _many(conn, 70)
    seen, cursor, sizes = [], None, []
    while True:
        page = service.event_feed(conn, before=cursor)
        seen += [g["item_id"] for g in page["groups"]]
        sizes.append(len(page["groups"]))
        cursor = page["next"]
        if cursor is None:
            break
    assert sizes == [30, 30, 10] and len(set(seen)) == 70 and seen == sorted(seen, reverse=True)


def test_a_story_arriving_between_two_pages_shifts_nothing(conn):
    _many(conn, 40)
    first = service.event_feed(conn)
    _add(conn, ("b", "brand new story about nothing else", 100), ("b", "word39x other39y thing39z", 101))
    second = service.event_feed(conn, before=first["next"])
    assert len(second["groups"]) == 10 and not {g["item_id"] for g in first["groups"]} & {g["item_id"] for g in second["groups"]}


def test_several_items_at_the_same_instant_are_all_reachable(conn):
    _add(conn, *[("a", f"word{i}x other{i}y thing{i}z", 0) for i in range(3)])
    first = service.event_feed(conn, limit=2)
    second = service.event_feed(conn, limit=2, before=first["next"])
    assert len(first["groups"]) == 2 and len(second["groups"]) == 1


def test_the_symbol_filter_keeps_the_event_as_soon_as_one_story_is_linked(conn):
    _add(conn, ("a", "Oil prices plunge after sanctions are lifted", 0), ("b", "Oil prices plunge after sanctions are lifted today", 1),
         ("a", "Apple shares surge", 3))
    ids = store.load_items(conn)["item_id"].tolist()
    store.save_links(conn, [(ids[1], "CL=F", "t")])
    page = service.event_feed(conn, symbol="CL=F")
    assert [g["n_items"] for g in page["groups"]] == [2] and page["groups"][0]["symbols"] == ["CL=F"]
    assert service.event_feed(conn, symbol="ZZZ") == {"groups": [], "next": None}


def test_only_the_page_is_read_in_detail(conn):
    """Les notes et résumés ne sont lus que pour les dépêches affichées (RA32)."""
    _many(conn, 70)
    asked = []
    conn.set_trace_callback(asked.append)
    service.event_feed(conn)
    conn.set_trace_callback(None)
    wide = [q for q in asked if ("summary" in q or "detail_json" in q) and "item_id IN (" not in q]
    assert wide == []
