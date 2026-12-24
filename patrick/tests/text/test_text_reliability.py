"""AM39 : par source, retard médian, part de dépêches déjà parues, part périmée, mises à part."""
from __future__ import annotations

import pandas as pd

from patrick.text import reliability, store

T0 = pd.Timestamp("2026-10-12 09:00:00", tz="UTC")


def _add(conn, source, title, published_h, lag_h, **kw):
    pub = T0 + pd.Timedelta(hours=published_h)
    store.add_items(conn, [store.NewsItem(source, "news", title, pub.isoformat(), title,
                                          first_seen_at=(pub + pd.Timedelta(hours=lag_h)).isoformat(), **kw)])


def test_figures_per_source(conn):
    _add(conn, "rss:fast", "Oil prices plunge after sanctions are lifted", 0, 1)
    _add(conn, "rss:fast", "Apple shares surge", 1, 3)
    _add(conn, "rss:slow", "Oil prices plunge after sanctions are lifted today", 1, 10)     # déjà parue ailleurs
    _add(conn, "rss:slow", "Old story", -2000, 2100)                                       # périmée : hors du retard médian
    _add(conn, "rss:slow", "Zoneless story", 2, 1, tz_missing=True)
    _add(conn, "gdelt", "Copper demand is rising", 0, 0)
    t = {r["source"]: r for r in reliability.by_source(conn)}
    assert (t["rss:fast"]["n_items"], t["rss:fast"]["median_lag_hours"], t["rss:fast"]["repeat_share"]) == (2, 2.0, 0.0)
    slow = t["rss:slow"]
    assert (slow["n_items"], slow["n_usable"], slow["n_stale"], slow["n_set_aside"]) == (3, 1, 1, 1)
    assert slow["median_lag_hours"] == 10.0 and slow["repeat_share"] == 1.0
    assert t["gdelt"]["median_lag_hours"] is None          # l'heure donnée est celle de GDELT : aucun retard mesurable


def test_a_source_with_nothing_usable_has_no_figure(conn):
    _add(conn, "rss:dead", "Old story", -2000, 2100)
    row = reliability.by_source(conn)[0]
    assert row["n_usable"] == 0 and row["median_lag_hours"] is None and row["repeat_share"] is None


def test_an_empty_store(conn):
    assert reliability.by_source(conn) == []
