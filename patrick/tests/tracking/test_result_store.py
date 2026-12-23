"""OP28 et RA29 (lot J) : résultats gardés tant que leurs entrées ne changent pas, jamais au-delà."""
from __future__ import annotations

import sqlite3

import pandas as pd
import pytest
from analysis_support import seed_run

from patrick.analysis import registry
from patrick.tracking import history, result_store
from patrick.validation import metric_panel


@pytest.fixture
def app_db(tmp_path, monkeypatch):
    registry.clear_cache()
    conn, info = seed_run(tmp_path, monkeypatch)
    path = conn.execute("PRAGMA database_list").fetchone()[2]
    monkeypatch.setattr(result_store.trackdb, "default_db_path", lambda: path)
    yield conn, info
    registry.clear_cache()
    conn.close()


def _trial(conn, run_id):
    return conn.execute("SELECT trial_id FROM trial WHERE run_id = ? AND is_best = 1", (run_id,)).fetchone()[0]


def test_the_holdout_bootstrap_runs_once_and_again_when_a_prediction_changes(app_db, monkeypatch):
    conn, info = app_db
    trial, calls, real = _trial(conn, info["run_id"]), [], metric_panel.bootstrap_intervals
    monkeypatch.setattr(metric_panel, "bootstrap_intervals", lambda *a, **k: calls.append(1) or real(*a, **k))
    first = history.holdout_statistics(conn, trial, 1)
    assert history.holdout_statistics(conn, trial, 1) == first and len(calls) == 1
    conn.execute("UPDATE prediction SET p_up = 0.123 WHERE trial_id = ? AND split = 'holdout' AND ts = (SELECT MIN(ts) FROM prediction "
                 "WHERE trial_id = ? AND split = 'holdout')", (trial, trial))
    assert history.holdout_statistics(conn, trial, 1) != first and len(calls) == 2
    history.holdout_statistics(conn, trial, 5)
    assert len(calls) == 3                                       # autre horizon, autre calcul


@pytest.mark.parametrize("section", sorted(registry.STORED))
def test_a_stored_section_is_identical_to_a_fresh_one(app_db, section, monkeypatch):
    conn, info = app_db
    first = registry.build(conn, info["run_id"], section)
    monkeypatch.setitem(registry.SECTIONS, section, lambda ctx: pytest.fail("recalculée"))
    registry.clear_cache()
    assert registry.build(conn, info["run_id"], section) == first


def test_a_stored_section_follows_its_parameters_and_its_data(app_db, monkeypatch):
    conn, info = app_db
    calls = []
    monkeypatch.setitem(registry.SECTIONS, "errors", lambda ctx: calls.append(1) or {"n": len(calls)})
    a = registry.build(conn, info["run_id"], "errors")
    assert registry.build(conn, info["run_id"], "errors", {"path": "2"}) != a
    conn.execute("UPDATE prediction SET p_up = 0.4 WHERE split = 'live'")
    registry.clear_cache()
    assert registry.build(conn, info["run_id"], "errors")["n"] == 3


def test_nothing_is_written_next_to_another_database(tmp_path):
    conn = sqlite3.connect(tmp_path / "autre.db")
    conn.execute("CREATE TABLE t (x)")
    assert result_store.cached(conn, "x", "k", lambda: {"a": 1}) == {"a": 1}
    assert result_store.cached(sqlite3.connect(":memory:"), "x", "k", lambda: {"a": 2}) == {"a": 2}
    assert not (tmp_path / "views").exists()


def test_a_damaged_file_is_recomputed_and_old_files_are_pruned(app_db, monkeypatch):
    conn, _ = app_db
    base = result_store.folder(conn)
    result_store.cached(conn, "x", "k", lambda: {"a": 1})
    next(base.glob("result--x--*.json")).write_text("{", encoding="utf-8")
    assert result_store.cached(conn, "x", "k", lambda: {"a": 2}) == {"a": 2}
    monkeypatch.setattr(result_store, "MAX_FILES", 3)
    for i in range(6):
        result_store.cached(conn, "x", str(i), lambda: {"a": 3})
    assert len(list(base.glob("result--*.json"))) == 3


def test_the_fingerprint_sees_values_dates_and_names():
    s = pd.Series([1.0, 2.0], index=pd.to_datetime(["2026-01-01", "2026-01-02"]), name="a")
    assert result_store.fingerprint(s) == result_store.fingerprint(s.copy())
    assert len({result_store.fingerprint(x) for x in (s, s * 2, s.rename("b"), s.shift(1, freq="D"))}) == 4
