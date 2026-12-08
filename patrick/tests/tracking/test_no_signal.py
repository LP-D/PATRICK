"""D17 (paquet 8 des 200 idées) : la raison pour laquelle une case de /predictions n'a pas de signal du jour."""
from __future__ import annotations

from patrick.tracking import db as trackdb
from patrick.tracking import no_signal

LIVE = {"split": "live", "ts": "2027-01-05 00:00:00"}
SIGNAL = ("Hausse faible", "▲", "ok")


def test_each_reason_in_its_order():
    r = no_signal.reason
    assert r(None, trained=False, suspect=None, signal=None) == "untrained"
    assert r(None, trained=True, suspect=None, signal=None) == "no_prediction"
    assert r(LIVE, trained=True, suspect="AUC 0,99", signal=None) == "suspect"
    assert r(LIVE, trained=True, suspect=None, signal=None) == "unknown_class"
    assert r({**LIVE, "split": "holdout"}, trained=True, suspect=None, signal=SIGNAL) == "not_live"
    assert r(LIVE, trained=True, suspect=None, signal=SIGNAL, stale=True, frozen=True) == "stale_data"
    assert r(LIVE, trained=True, suspect=None, signal=SIGNAL, frozen=True) == "frozen"
    assert r(LIVE, trained=True, suspect=None, signal=SIGNAL, last_value={"session_date": "2027-01-08"}) == "stale_prediction"
    assert r(LIVE, trained=True, suspect=None, signal=SIGNAL, last_value={"session_date": "2027-01-05"}) is None
    assert r(LIVE, trained=True, suspect=None, signal=SIGNAL) is None
    assert set(no_signal.REASONS) >= {"untrained", "no_prediction", "suspect", "unknown_class", "not_live", "stale_data", "frozen",
                                      "stale_prediction"}


def test_trained_pairs_and_frozen_series_read_the_database(conn):
    trackdb.upsert_snapshot(conn, "old", "h1", None, None, None)
    trackdb.create_run(conn, "r", target="^A", horizon=5, snapshot_id="old", config_json="{}", config_hash="h", git_sha="x", seed=1)
    assert no_signal.trained_pairs(conn, ["^A", "^B"], [5, 10]) == {("^A", 5)}
    assert no_signal.trained_pairs(conn, [], [5]) == set()
    with conn:
        conn.execute("UPDATE snapshot SET created_at = '2027-01-01' WHERE snapshot_id = 'old'")
        conn.execute("INSERT INTO snapshot (snapshot_id, created_at, data_hash) VALUES ('new', '2027-02-01', 'h2')")
        conn.execute("INSERT INTO data_quality_issue (snapshot_id, series, reason, detail) VALUES ('old', 'GONE', 'prix_figes', '')")
        conn.execute("INSERT INTO data_quality_issue (snapshot_id, series, reason, detail) VALUES ('new', 'STUCK', 'prix_figes', '')")
        conn.execute("INSERT INTO data_quality_issue (snapshot_id, series, reason, detail) VALUES ('new', 'GAP', 'trou_de_cotation', '')")
    assert no_signal.frozen_series(conn) == {"STUCK"}                  # le dernier instantané seulement
