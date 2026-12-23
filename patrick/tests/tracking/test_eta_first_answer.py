"""RA28 : l'attente s'affiche dès l'ajout. Le premier calcul de l'historique (4,7 s sur 5 216 jobs, 23/12/2026) ne retient plus la réponse."""
from __future__ import annotations

import json

import pytest

from patrick.tracking import eta
from patrick.webapp import run_manager


@pytest.fixture
def jobs(conn, monkeypatch):
    monkeypatch.setattr(eta, "_cache", {})
    monkeypatch.setattr(eta, "_rebuild_in_background", lambda key: None)
    monkeypatch.setattr(run_manager, "_connect", lambda: _Open(conn))

    def add(job_id, status, minutes=None, kind=None):
        conn.execute("INSERT INTO job (job_id, config_json, status, created_at, started_at, finished_at) VALUES (?, ?, ?, '2026-12-01 10:00:00', ?, ?)",
                     (job_id, json.dumps({"kind": kind, "name": job_id} if kind else {"name": job_id}), status, "2026-12-01 10:00:00" if minutes else None,
                      f"2026-12-01 10:{minutes:02d}:00" if minutes else None))
        conn.commit()
    return add


class _Open:
    """La connexion du test, que `run_manager` croit fermer."""
    def __init__(self, conn):
        self._conn = conn

    def __getattr__(self, name):
        return getattr(self._conn, name)

    def close(self):
        pass


def test_a_large_history_is_not_waited_for_and_a_quick_average_is_shown_meanwhile(conn, jobs, monkeypatch):
    monkeypatch.setattr(eta, "SYNC_MAX_JOBS", 2)
    monkeypatch.setattr(eta, "build_history", lambda *a, **k: pytest.fail("calcul détaillé attendu"))
    for i, minutes in enumerate((10, 20, 30)):
        jobs(f"d{i}", "done", minutes)
    jobs("rl", "done", 50, kind="rl")
    jobs("q1", "queued")
    jobs("q2", "queued")

    first, second = run_manager.queued_runs()

    assert first["estimated_duration_s"] == 1200 and first["eta_basis"] == "family" and first["eta_n"] == 3
    assert first["queue_wait_s"] == 0 and second["queue_wait_s"] == 1200


def test_a_small_history_is_still_read_in_full_at_once(conn, jobs):
    jobs("d", "done", 10)
    assert eta.history_now(conn) is not None


def test_the_detailed_history_replaces_the_quick_average_once_ready(conn, jobs, monkeypatch):
    jobs("d", "done", 10)
    built = eta.build_history(conn)
    monkeypatch.setattr(eta, "SYNC_MAX_JOBS", 0)
    assert eta.history_now(conn) is None
    eta._cache[str(conn.execute("PRAGMA database_list").fetchone()[2])] = built
    assert eta.history_now(conn) is built


def test_without_any_finished_run_there_is_no_estimate(conn, jobs, monkeypatch):
    monkeypatch.setattr(eta, "SYNC_MAX_JOBS", -1)
    jobs("q", "queued")
    assert run_manager.queued_runs()[0]["estimated_duration_s"] is None and run_manager.queued_runs()[0]["queue_wait_s"] == 0
