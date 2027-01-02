"""« Depuis ma dernière visite » (IV6, `webapp/since_visit.py`) : ce qui compte comme un changement, et le rendu de l'encadré."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from patrick.tracking import db
from patrick.webapp import since_visit

SINCE = datetime(2026, 12, 30, 12, tzinfo=UTC)
BEFORE, AFTER = "2026-12-30 08:00:00.000000", "2026-12-31 08:00:00.000000"


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "p.db"))
    connection = db.connect(str(tmp_path / "p.db"))
    connection.execute("PRAGMA foreign_keys = OFF")
    yield connection
    connection.close()


def _champion(conn, run_id, target, horizon=1, reason="first", at=BEFORE[:19]):
    conn.execute("INSERT INTO champion (target, horizon, run_id, trial_id, promoted_at, reason) VALUES (?,?,?,1,?,?)", (target, horizon, run_id, at, reason))


def _signal(conn, run_id, target, at, y_pred, p_up=0.6, horizon=1, origin="live"):
    conn.execute("INSERT INTO prediction_journal (recorded_at, kind, origin, run_id, trial_id, target, horizon, signal_date, y_pred, p_up, prev_hash, entry_hash) "
                 "VALUES (?, 'signal', ?, ?, 1, ?, ?, ?, ?, ?, '', hex(randomblob(8)))", (at, origin, run_id, target, horizon, at[:10], y_pred, p_up))


def test_only_the_same_champion_changing_side_is_a_flip(conn):
    for run, target in (("a", "GC=F"), ("b", "SI=F"), ("c", "HG=F"), ("d", "CL=F")):
        _champion(conn, run, target)
    _signal(conn, "a", "GC=F", BEFORE, 0), _signal(conn, "a", "GC=F", AFTER, 3, 0.55)               # baisse -> hausse
    _signal(conn, "b", "SI=F", BEFORE, 2), _signal(conn, "b", "SI=F", AFTER, 1, 0.1)                # hausse -> baisse
    _signal(conn, "c", "HG=F", BEFORE, 2), _signal(conn, "c", "HG=F", AFTER, 3)                     # deux classes de hausse : même sens
    _signal(conn, "d", "CL=F", BEFORE, 0), _signal(conn, "d", "CL=F", AFTER, 3, origin="backfill")  # rattrapage : pas un signal vu en direct
    _signal(conn, "vieux", "NG=F", BEFORE, 0), _signal(conn, "vieux", "NG=F", AFTER, 3)             # pas champion

    out = since_visit.overview(conn, SINCE, {("GC=F", 1)})["signals"]

    assert (out["n"], out["n_proven"]) == (2, 1)
    assert [(r["target"], r["up"], r["proven"]) for r in out["rows"]] == [("GC=F", True, True), ("SI=F", False, False)]


def test_a_return_trip_between_two_visits_is_not_a_flip(conn):
    _champion(conn, "a", "GC=F")
    for at, y in ((BEFORE, 0), ("2026-12-30 20:00:00.000000", 3), (AFTER, 1)):
        _signal(conn, "a", "GC=F", at, y)
    assert since_visit.overview(conn, SINCE, set())["signals"]["n"] == 0


def test_replaced_champions_are_grouped_and_first_models_left_out(conn):
    _champion(conn, "a", "GC=F", 1, "won_duel", AFTER[:19]), _champion(conn, "b", "GC=F", 5, "replaced_mute_champion", AFTER[:19])
    _champion(conn, "c", "SI=F", 1, "first", AFTER[:19]), _champion(conn, "d", "HG=F", 1, "won_duel", BEFORE[:19])
    out = since_visit.overview(conn, SINCE, set())["champions"]
    assert (out["n"], out["rows"], out["shown"]) == (2, [("GC=F", [1, 5])], 2)


def test_the_visit_date_is_checked():
    now = datetime(2027, 1, 1, tzinfo=UTC)
    assert since_visit.parse_since("2026-12-30T12:00:00.000Z", now) == SINCE
    assert since_visit.parse_since("2020-01-01T00:00:00Z", now) == now - timedelta(days=since_visit.MAX_DAYS)
    for bad in ("", None, "hier", "2027-02-01T00:00:00Z"):
        assert since_visit.parse_since(bad, now) is None


@pytest.mark.parametrize("lang", ["fr", "en"])
def test_the_box_renders_and_escapes(conn, lang):
    from patrick.fund import store
    from patrick.webapp.app import app

    _champion(conn, "a", "GC=F", 1, "won_duel", AFTER[:19])
    _signal(conn, "a", "GC=F", BEFORE, 0), _signal(conn, "a", "GC=F", AFTER, 3)
    sid = store.create_strategy(conn, "<b>Fonds</b>", "CTO", 1000, "2026-12-01")
    conn.execute("INSERT INTO fund_order (strategy_id, position_id, ts, action, instrument_kind, symbol, side, quantity, currency, fx_rate, created_at) "
                 "VALUES (?, 'p', '2026-12-31', 'open', 'stock', 'AAPL', 'long', 1, 'USD', 1, ?)", (sid, AFTER[:19]))
    conn.commit()
    client = TestClient(app)
    r = client.get(f"/fragments/home-since?depuis=2026-12-30T12:00:00Z&lang={lang}")
    assert r.status_code == 200
    assert "&lt;b&gt;Fonds&lt;/b&gt;" in r.text and "<b>Fonds" not in r.text
    assert ("passe à la hausse" if lang == "fr" else "now up") in r.text and "/targets/AAPL" in r.text
    assert client.get("/fragments/home-since?depuis=hier").status_code == 400
