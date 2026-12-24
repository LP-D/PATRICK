"""IM40 : calendrier des résultats limité aux titres réellement détenus."""
from __future__ import annotations

from datetime import date

import pandas as pd

from patrick.earnings import personal, store
from patrick.wealth import ledger

TODAY = date(2026, 10, 12)


def _row(symbol, day, **kw):
    return {"symbol": symbol, "ann_date": day, "ann_local_time": "", "timing": "BMO", "timing_source": "yahoo_time", "uncertain": 0,
            "reason": "", "eps_estimate": 1.0, "eps_actual": None, "surprise_pct": None, "source": "yahoo", **kw}


def _buy(symbol, qty=10, ts="2026-01-05", kind="buy", **kw):
    return {"ts": ts, "kind": kind, "symbol": symbol, "quantity": qty, "price": 100.0, **kw}


def _hold(conn):
    real = ledger.create_account(conn, "CTO", "CTO", mode="real")
    fictive = ledger.create_account(conn, "Essai", "CTO", mode="fictive")
    ledger.add_movement(conn, real, {"ts": "2026-01-02", "kind": "deposit", "amount": 100000})
    for mv in (_buy("AAA"), _buy("BBB"), _buy("BBB", kind="sell", ts="2026-02-05"), _buy("CCC")):
        ledger.add_movement(conn, real, mv)
    ledger.add_movement(conn, fictive, _buy("ZZZ"))


def test_only_titles_still_held_in_real_accounts(conn):
    _hold(conn)
    assert personal.held_symbols(conn) == ["AAA", "CCC"]           # vendu : sorti ; compte fictif : ignoré


def test_upcoming_rows_of_held_titles_only(conn):
    _hold(conn)
    store.upsert_calendar(conn, [_row("AAA", "2026-11-03"), _row("AAA", "2026-08-01", eps_actual=1.1), _row("BBB", "2026-10-20"),
                                 _row("AAA", "2027-11-03")])
    cal = personal.calendar(conn, TODAY)
    assert [(r["symbol"], r["ann_date"], r["days_left"]) for r in cal["rows"]] == [("AAA", "2026-11-03", 22)]
    assert cal["held"] == 2 and cal["without_date"] == ["CCC"]


def test_a_date_moved_by_yahoo_replaces_the_old_one(conn):
    _hold(conn)
    store.upsert_calendar(conn, [_row("AAA", "2026-10-28")])
    conn.execute("UPDATE earn_calendar SET fetched_at = datetime('now', '-9 day')")
    conn.commit()
    store.upsert_calendar(conn, [_row("AAA", "2026-11-04")])
    assert [r["ann_date"] for r in personal.calendar(conn, TODAY)["rows"]] == ["2026-11-04"]


def test_a_date_typed_by_the_user_survives(conn):
    _hold(conn)
    store.upsert_calendar(conn, [_row("AAA", "2026-10-28", timing_source="user", source="manual")])
    conn.execute("UPDATE earn_calendar SET fetched_at = datetime('now', '-90 day')")
    conn.commit()
    assert [r["ann_date"] for r in personal.calendar(conn, TODAY)["rows"]] == ["2026-10-28"]


def test_refresh_stores_future_dates_only_and_survives_a_failure(conn):
    _hold(conn)

    class Provider:
        def calendar(self, symbol):
            if symbol == "CCC":
                raise OSError("panne")
            return pd.DataFrame({"ts": pd.to_datetime(["2026-07-30 16:30", "2026-10-29 16:30"]).tz_localize("America/New_York"),
                                 "eps_estimate": [1.0, 1.2], "eps_actual": [1.1, None], "surprise_pct": [10.0, None]})

    out = personal.refresh(conn, Provider(), TODAY)
    assert out == {"symbols": 2, "dated": 1, "failed": ["CCC"]}
    assert [r["ann_date"] for r in store.calendar_for(conn, "AAA")] == ["2026-10-29"]


def test_no_account_gives_an_empty_calendar(conn):
    assert personal.calendar(conn, TODAY) == {"rows": [], "held": 0, "without_date": []}
