"""Relevé de l'historique d'un essai (`tracking/trial_history.py`) : un seul passage, gardé pour les runs terminés, jamais périmé."""
from __future__ import annotations

import pytest

from patrick.tracking import db as trackdb
from patrick.tracking import trial_history


@pytest.fixture
def conn(tmp_path):
    conn = trackdb.connect(str(tmp_path / "patrick.db"))
    trackdb.upsert_snapshot(conn, "s", "hash", None, None, None)
    yield conn
    conn.close()


def _trial(conn, run_id, status="done"):
    trackdb.create_run(conn, run_id, target="SPY", horizon=1, snapshot_id="s", config_json="{}", config_hash=run_id, git_sha="x", seed=1)
    trial = trackdb.create_trial(conn, run_id, "GLOBAL", "RandomForest", "SMOTE", 4, "shap")
    conn.execute("UPDATE run SET status = ? WHERE run_id = ?", (status, run_id))
    conn.executemany(
        "INSERT INTO prediction (trial_id, ts, split, y_true, y_pred, y_proba, p_up) VALUES (?, ?, ?, ?, ?, ?, ?)",
        [(trial, "2026-01-01", "test", 3, 2, 0.6, 0.7), (trial, "2026-01-02", "test", 0, 2, 0.6, None), (trial, "2026-01-03", "test", None, 1, 0.6, 0.4),
         (trial, "2026-02-01", "holdout", 2, 3, None, 0.75), (trial, "2026-02-02", "holdout", 1, 0, 0.9, 0.25),
         (trial, "2026-03-01", "live", 1, 3, 0.9, 0.9), (trial, "2026-03-02", "shadow", 1, 3, 0.9, 0.9)])
    conn.commit()
    return trial


def _scans(conn, call):
    """`(résultat, nombre de parcours de l'historique)`"""
    seen = []
    conn.set_trace_callback(seen.append)
    try:
        return call(), sum("AVG(" in s for s in seen)
    finally:
        conn.set_trace_callback(None)


def test_one_pass_counts_everything_the_views_need(conn):
    trial = _trial(conn, "a")
    past = trial_history.read(conn, [trial, None, 10**6])[trial]
    assert past.signals == {"test": (3, 2), "holdout": (1, 1)}                         # lignes avec une confiance, dont avec une P(hausse)
    assert past.directions == {"test": (2, 1, 2, 1), "holdout": (2, 1, 1, 1)}          # l'issue inconnue ne compte pas ; live et ombre jamais
    assert past.brier == (0.0625, 0.5, 2)


def test_a_finished_run_is_read_once_and_a_running_one_every_time(conn):
    done, running = _trial(conn, "a"), _trial(conn, "b", status="running")
    first, scans = _scans(conn, lambda: trial_history.read(conn, [done, running]))
    assert scans == 1 and set(first) == {done, running}
    assert _scans(conn, lambda: trial_history.read(conn, [done])) == ({done: first[done]}, 0)
    assert _scans(conn, lambda: trial_history.read(conn, [running]))[1] == 1


def test_a_holdout_written_after_the_run_is_finished_is_seen(conn):
    """Le duel des champions l'écrit après `finish_run` : une page ouverte entre les deux ne doit pas garder un relevé sans holdout."""
    trial = _trial(conn, "a")
    rows = conn.execute("SELECT trial_id, ts, split, y_true, y_pred, y_proba, p_up FROM prediction WHERE split = 'holdout'").fetchall()
    conn.execute("DELETE FROM prediction WHERE split = 'holdout'")
    early = trial_history.read(conn, [trial])[trial]
    assert early.brier is None and set(early.signals) == {"test"}
    conn.executemany("INSERT INTO prediction (trial_id, ts, split, y_true, y_pred, y_proba, p_up) VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
    late = trial_history.read(conn, [trial])[trial]
    assert late.brier == (0.0625, 0.5, 2) and set(late.signals) == {"test", "holdout"}


def test_an_archived_then_restored_history_is_never_stale(conn):
    trial = _trial(conn, "a")
    before = trial_history.read(conn, [trial])
    rows = conn.execute("SELECT trial_id, ts, split, y_true, y_pred, y_proba, p_up FROM prediction WHERE split IN ('test', 'holdout')").fetchall()
    conn.execute("DELETE FROM prediction WHERE split IN ('test', 'holdout')")          # ce que fait `prediction_archive`
    assert trial_history.read(conn, [trial]) == {}
    conn.executemany("INSERT INTO prediction (trial_id, ts, split, y_true, y_pred, y_proba, p_up) VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
    assert trial_history.read(conn, [trial]) == before


def test_a_short_list_never_waits_for_a_view_being_computed(conn):
    trial = _trial(conn, "a")
    with trial_history._LOCK:          # une vue calcule son relevé : un second `with` sur ce verrou bloquerait le test
        assert set(trial_history.read(conn, [trial])) == {trial}


def test_the_order_is_the_same_from_the_base_and_from_memory(conn):
    trials = [_trial(conn, name) for name in "abcdefghij"]
    assert list(trial_history.read(conn, trials[5:])) == trials[5:]
    assert list(trial_history.read(conn, reversed(trials))) == trials
