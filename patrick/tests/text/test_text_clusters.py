"""AM38 : dépêches presque identiques regroupées en un événement, sans regard vers l'avenir et sans toucher aux variables existantes."""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.text import aggregate, clusters, service, store

T0 = pd.Timestamp("2026-10-12 09:00:00", tz="UTC")


def _h(*hours):
    return [T0 + pd.Timedelta(hours=h) for h in hours]


TITLES = ["Oil prices plunge after sanctions are lifted", "Oil prices plunge after sanctions are lifted on Tuesday",
          "Apple shares surge as profit beats forecasts", "Sanctions are lifted, oil prices plunge after"]


def test_near_identical_titles_share_the_first_one():
    out = clusters.assign(TITLES, _h(0, 1, 2, 3))
    assert out.tolist() == [0, 0, 2, 0]


def test_same_words_outside_the_window_are_a_new_event():
    assert clusters.assign([TITLES[0]] * 2, _h(0, 24 * 5)).tolist() == [0, 1]


def test_recurring_columns_with_other_names_are_not_merged():
    got = clusters.assign(["Stocks making the biggest moves premarket: Alpha, Beta Motors, Gamma, Omicron and more",
                           "Stocks making the biggest moves premarket: Delta Foods, Omega, Sigma, Lambda Air and more"], _h(0, 24))
    assert got.tolist() == [0, 1]


def test_items_known_later_never_change_the_group_of_earlier_ones():
    rng = np.random.default_rng(3)
    words = ["oil", "gas", "rate", "bank", "profit", "apple", "surge", "plunge", "strike", "cut", "hike", "sanctions", "lifted", "forecast", "demand"]
    titles = [" ".join(rng.choice(words, 5)) for _ in range(200)]
    times = _h(*np.sort(rng.integers(0, 24 * 14, 200)))
    whole = clusters.assign(titles, times)
    for k in (20, 90, 150):
        n = int(np.sum(np.array(times) <= times[k]))          # tout ce qui est connu à cet instant
        assert clusters.assign(titles[:n], times[:n]).tolist() == whole[:n].tolist()


def test_a_group_is_attached_to_its_first_item_not_chained():
    """Chaque dépêche ressemble à la première du groupe : pas de dérive de proche en proche."""
    a = "alpha beta gamma delta epsilon zeta"
    b = "alpha beta gamma delta epsilon theta"
    c = "alpha beta gamma kappa epsilon theta"
    sims = clusters.similarities([a, b, c])
    assert sims[0, 1] >= clusters.THRESHOLD and sims[0, 2] < clusters.THRESHOLD
    assert clusters.assign([a, b, c], _h(0, 1, 2)).tolist() == [0, 0, 2]


def test_empty_input():
    assert clusters.assign([], []).tolist() == []


def _store(conn):
    rows = [("a", TITLES[0], 0, -0.8), ("b", TITLES[1], 1, -0.8), ("c", TITLES[3], 2, -0.8), ("d", TITLES[2], 3, 0.8)]
    store.add_items(conn, [store.NewsItem(f"rss:{s}", "news", s, t.isoformat(), title, first_seen_at=t.isoformat())
                           for (s, title, h, _), t in zip(rows, _h(0, 1, 2, 3), strict=True)])
    ids = store.load_items(conn)["item_id"].tolist()
    store.save_scores(conn, service.LEXICON, service.lexicon_version(), {i: (r[3], None) for i, r in zip(ids, rows, strict=True)})
    store.save_links(conn, [(i, "CL=F", "t") for i in ids])
    return ids


def test_one_vote_per_event_and_the_recorded_columns_do_not_move(conn):
    _store(conn)
    days = pd.bdate_range("2026-10-01", "2026-10-20")
    args = (conn, "CL=F", days, service.LEXICON, service.lexicon_version())
    before = aggregate.features_for_symbol(*args)
    grouped = aggregate.grouped_features_for_symbol(*args)
    pd.testing.assert_frame_equal(before, aggregate.features_for_symbol(*args))
    day = pd.Timestamp("2026-10-13")
    assert before.loc[day, "news_sent_mean_5d"] == -0.4 and before.loc[day, "news_count_5d"] == 4        # trois copies pèsent trois fois
    assert abs(grouped.loc[day, "news_grp_sent_mean_5d"]) < 1e-12 and grouped.loc[day, "news_grp_count_5d"] == 2
    assert not set(before.columns) & set(grouped.columns)


def test_the_training_columns_are_exactly_the_historical_ones(conn, monkeypatch):
    """Le regroupement n'entre dans aucun run : `build_text_features` rend les mêmes noms de colonnes qu'avant."""
    from patrick.features import text_features
    from patrick.text import readiness

    _store(conn)
    monkeypatch.setattr(readiness, "require_history", lambda *a, **k: None)
    cols = text_features.build_text_features(pd.bdate_range("2026-10-01", "2026-10-20"), "CL=F", conn=conn).columns
    assert len(cols) and not [c for c in cols if "grp" in c]


def test_overview_counts_events_and_averages_them(conn):
    _store(conn)
    row = service.asset_overview(conn, since=T0 - pd.Timedelta(days=1), now=T0 + pd.Timedelta(days=1)).set_index("symbol").loc["CL=F"]
    assert row["n_items"] == 4 and row["n_events"] == 2
    assert row["mean_score"] == -0.4 and abs(row["event_mean_score"]) < 1e-12
