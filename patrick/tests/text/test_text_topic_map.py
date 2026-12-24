"""IM38 : carte des thèmes par semaine et par actif. Titres inventés."""
from __future__ import annotations

import pandas as pd

from patrick.text import store, topic_map

T0 = pd.Timestamp("2026-10-05 09:00:00", tz="UTC")          # un lundi
OIL = ["oil prices climb pipeline {}", "crude oil barrel pipeline prices {}", "oil barrel exports pipeline {}"]
BANK = ["central bank policy rate meeting {}", "policy rate decision central bank {}", "bank governor policy rate {}"]


def _unique(n):
    """Cinq mots propres à la dépêche : deux dépêches du même thème ne sont pas la même dépêche."""
    return " ".join(f"{p}{'abcdefghij'[n // 10]}{'klmnopqrst'[n % 10]}" for p in ("nom", "lieu", "chose", "acte", "date"))


def _fill(conn, weeks=3, per_week=12):
    items, n = [], 0
    for w in range(weeks):
        for i in range(per_week):
            words = OIL if (i % 4) < (1 + w) else BANK
            t = (T0 + pd.Timedelta(days=7 * w, hours=5 * i)).isoformat()
            items.append(store.NewsItem("rss:a", "news", str(n), t, words[i % 3].format(_unique(n)),
                                        first_seen_at=t))
            n += 1
    store.add_items(conn, items)
    ids = store.load_items(conn)
    store.save_links(conn, [(int(i), "CL=F", "t") for i, t in zip(ids["item_id"], ids["title"], strict=True) if "oil" in t])
    return ids


def test_weeks_and_assets_add_up(conn):
    ids = _fill(conn)
    m = topic_map.build(conn, now=T0 + pd.Timedelta(days=21), n_topics=2)
    assert [w["monday"] for w in m["weeks"]] == ["2026-10-05", "2026-10-12", "2026-10-19"]
    assert sum(w["n"] for w in m["weeks"]) == m["n_events"] <= len(ids)
    for w in m["weeks"]:
        assert sum(w["counts"]) + w["none"] == w["n"]
    oil = next(k for k, t in enumerate(m["topics"]) if "oil" in t["words"])
    shares = [w["counts"][oil] / w["n"] for w in m["weeks"]]
    assert shares[0] < shares[1] < shares[2]
    assert [a["symbol"] for a in m["assets"]] == ["CL=F"] and m["assets"][0]["counts"][oil] == m["assets"][0]["n"]


def test_too_few_events_gives_no_map(conn):
    _fill(conn, weeks=1, per_week=5)
    assert topic_map.build(conn, now=T0 + pd.Timedelta(days=7)) is None


def test_the_map_is_the_same_twice(conn):
    _fill(conn)
    now = T0 + pd.Timedelta(days=21)
    first = topic_map.build(conn, now=now, n_topics=2)
    assert first is not None and first == topic_map.build(conn, now=now, n_topics=2)


def test_the_current_week_is_marked_unfinished(conn):
    _fill(conn)
    m = topic_map.build(conn, now=T0 + pd.Timedelta(days=16), n_topics=2)
    assert [w["partial"] for w in m["weeks"]] == [False, False, True]
