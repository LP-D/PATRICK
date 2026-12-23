"""Fiabilité par source d'actualités (AM39) : retard, dépêches déjà parues, périmées, mises à part.

Le retard est l'écart entre la publication annoncée et la première lecture par PATRICK : il mesure surtout le rythme de la collecte, et ne
compare des sources qu'entre elles. GDELT donne l'heure où LUI a vu la page, reprise comme heure de publication : pas de retard à mesurer.
"""
from __future__ import annotations

import sqlite3

from patrick.text import clusters, store

MAX_LAG_HOURS = 72.0
NO_LAG_SOURCES = {"gdelt"}


def by_source(conn: sqlite3.Connection) -> list[dict]:
    """Une ligne par source, de la plus fournie à la moins fournie. `repeat_share` = part des dépêches utilisables presque identiques à
    une dépêche connue avant, de la même source ou d'une autre."""
    totals = conn.execute(
        f"SELECT source, COUNT(*), SUM({store.SET_ASIDE_SQL}), SUM(NOT {store.SET_ASIDE_SQL} AND {store.LAG_SQL} > ?) "
        "FROM news_item GROUP BY source ORDER BY COUNT(*) DESC, source", (MAX_LAG_HOURS,)).fetchall()
    if not totals:
        return []
    items = clusters.with_events(store.load_items(conn, max_lag_hours=MAX_LAG_HOURS))
    items = items.assign(repeat=items["item_id"] != items["event_id"], lag_hours=items["lag_hours"].clip(lower=0))
    stats = items.groupby("source").agg(n=("item_id", "count"), lag=("lag_hours", "median"), repeat=("repeat", "mean"))
    out = []
    for source, n, aside, stale in totals:
        s = stats.loc[source] if source in stats.index else None
        out.append({"source": source, "n_items": n, "n_usable": 0 if s is None else int(s["n"]), "n_stale": stale, "n_set_aside": aside,
                    "median_lag_hours": None if s is None or source in NO_LAG_SOURCES else round(float(s["lag"]), 2),
                    "repeat_share": None if s is None else float(s["repeat"])})
    return out
