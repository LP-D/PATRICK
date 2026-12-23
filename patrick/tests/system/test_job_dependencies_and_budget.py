"""IM25 et IM26 (lot I, 23/12/2026) : budget de calcul hebdomadaire par classe d'actifs, et jobs qui en attendent un autre."""
from __future__ import annotations

import datetime as dt
import json

import pytest

from patrick.core import settings
from patrick.system import class_budget
from patrick.tracking import db as trackdb
from patrick.tracking import jobs as jobs_db


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "p.db"))
    monkeypatch.setenv("PATRICK_SETTINGS_PATH", str(tmp_path / "settings.json"))
    c = trackdb.connect(str(tmp_path / "p.db"))
    yield c
    c.close()


def _job(conn, symbol="XLV", name=None):
    return jobs_db.enqueue_job(conn, json.dumps({"name": name or symbol, "objective": {"target_symbol": symbol, "target_source": "yfinance"}}))


def _claim(conn, **kw):
    job = jobs_db.claim_next_job(conn, 1, **kw)
    return job and job["job_id"]


# ------------------------------------------------------------------------------------------------------------- IM26

def test_a_job_waits_for_the_success_of_the_one_it_depends_on(conn):
    a, b, c = _job(conn), _job(conn), _job(conn)
    jobs_db.set_dependency(conn, b, a)
    jobs_db.reorder_queued_jobs(conn, [b, a, c])                       # l'enfant remonté devant son parent attend quand même
    assert _claim(conn) == a
    assert _claim(conn) == c, "la file continue : le job en attente ne bloque pas les suivants"
    assert _claim(conn) is None
    jobs_db.finish_job(conn, a, "done")
    assert jobs_db.dependencies(conn) == {}, "attente levée"
    assert _claim(conn) == b


@pytest.mark.parametrize("end, state", [("error", "failed"), ("stopped", "failed"), ("removed", "removed")])
def test_a_failed_stopped_or_removed_parent_never_starts_its_child_nor_loses_it(conn, end, state):
    a = _job(conn, name="A")
    if end != "removed":
        assert _claim(conn) == a
    b, c = _job(conn), _job(conn)
    jobs_db.set_dependency(conn, b, a)
    jobs_db.set_dependency(conn, c, b)
    if end == "error":
        jobs_db.finish_job(conn, a, "error", error="boum")
    elif end == "stopped":
        jobs_db.finish_user_stopped_job(conn, a)
    else:
        jobs_db.delete_queued_job(conn, a)
    assert _claim(conn) is None
    assert jobs_db.list_queued_job_ids(conn) == [b, c], "l'enfant reste visible dans la file, à l'utilisateur de décider"
    deps = jobs_db.dependencies(conn)
    assert [(p["id"], p["state"]) for p in deps[b]] == [(a, state)] and [(p["id"], p["state"]) for p in deps[c]] == [(b, "waiting")]
    jobs_db.clear_dependencies(conn, b)                                # « le lancer quand même »
    assert _claim(conn) == b


def test_a_parent_put_back_in_the_queue_after_a_crash_keeps_its_child_waiting(conn, monkeypatch):
    a = _job(conn)
    assert _claim(conn) == a
    b = _job(conn)
    jobs_db.set_dependency(conn, b, a)
    monkeypatch.setattr(jobs_db, "worker_process_alive", lambda *args: False)
    assert jobs_db.recover_interrupted_jobs(conn)["requeued"] == [a]
    assert jobs_db.dependencies(conn)[b][0]["state"] == "waiting" and _claim(conn) == a


def test_a_cycle_an_unknown_parent_or_a_job_already_started_is_refused(conn):
    a, b, c = _job(conn), _job(conn), _job(conn)
    jobs_db.set_dependency(conn, b, a)
    jobs_db.set_dependency(conn, c, b)
    for child, parent, why in ((a, c, "cycle"), (a, a, "cycle"), (a, "inconnu", "unknown"), ("inconnu", a, "unknown")):
        with pytest.raises(jobs_db.DependencyError) as refused:
            jobs_db.set_dependency(conn, child, parent)
        assert refused.value.reason == why
    assert _claim(conn) == a
    with pytest.raises(jobs_db.DependencyError) as refused:
        jobs_db.set_dependency(conn, a, b)
    assert refused.value.reason == "started"


def test_removing_jobs_leaves_no_orphan_dependency_line(conn):
    a, b, c = _job(conn), _job(conn), _job(conn)
    jobs_db.set_dependency(conn, b, a)
    jobs_db.set_dependency(conn, c, b)
    jobs_db.delete_queued_job(conn, b)
    assert conn.execute("SELECT job_id, parent_id FROM job_dependency").fetchall() == [(c, b)]
    jobs_db.clear_queued_jobs(conn)
    assert conn.execute("SELECT COUNT(*) FROM job_dependency").fetchone()[0] == 0


# ------------------------------------------------------------------------------------------------------------- IM25

MONDAY = dt.datetime(2026, 12, 21, 0, 0).astimezone()


def _ran(conn, symbol, start, hours):
    """Un job terminé, commencé à `start` (heure locale)."""
    job = _job(conn, symbol)
    begin = start.astimezone(dt.UTC)
    with conn:
        conn.execute("UPDATE job SET status = 'done', started_at = ?, finished_at = ? WHERE job_id = ?",
                     (begin.strftime("%Y-%m-%d %H:%M:%S"), (begin + dt.timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M:%S"), job))


def test_without_a_budget_nothing_is_read_and_nothing_changes(conn):
    assert class_budget.budgets() == {}
    assert class_budget.exhausted(None) == frozenset()                # aucune lecture de la base : `None` suffit
    a = _job(conn, "EURUSD=X")
    assert _claim(conn, blocked=class_budget.exhausted(conn)) == a


def test_a_class_that_used_its_week_lets_the_others_pass(conn):
    settings.save({class_budget.KEY: {"fx": 3, "futures": 10}})
    now = MONDAY + dt.timedelta(days=2)
    _ran(conn, "EURUSD=X", MONDAY - dt.timedelta(hours=2), 4)          # commencé la semaine d'avant : 2 h comptent
    _ran(conn, "GC=F", MONDAY + dt.timedelta(hours=5), 4)
    assert class_budget.used(conn, now) == {"fx": pytest.approx(2.0), "futures": pytest.approx(4.0)}
    assert class_budget.exhausted(conn, now) == frozenset()
    _ran(conn, "USDJPY=X", MONDAY + dt.timedelta(hours=10), 1)
    assert class_budget.exhausted(conn, now) == {"fx"}

    fx, gold = _job(conn, "GBPUSD=X"), _job(conn, "SI=F")
    assert _claim(conn, blocked={"fx"}) == gold and _claim(conn, blocked={"fx"}) is None
    assert jobs_db.startable_later(conn, {"fx"}) is True
    jobs_db.finish_job(conn, gold, "done")
    assert class_budget.exhausted(conn, now + dt.timedelta(days=7)) == frozenset(), "le compteur repart le lundi"
    assert _claim(conn) == fx


def test_the_time_spent_paused_or_asleep_is_not_counted(conn):
    _ran(conn, "EURUSD=X", MONDAY + dt.timedelta(hours=1), 4)
    begin = (MONDAY + dt.timedelta(hours=2)).timestamp()
    jobs_db.record_suspension(conn, begin, begin + 3 * 3600)
    assert class_budget.used(conn, MONDAY + dt.timedelta(days=1)) == {"fx": pytest.approx(1.0)}


def test_zero_hours_forbids_the_class_and_an_unreadable_value_limits_nothing(conn):
    settings.save({class_budget.KEY: {"fx": 0, "futures": "beaucoup", "crypto": -4, "inconnue": 5}})
    assert class_budget.budgets() == {"fx": 0.0} and class_budget.exhausted(conn) == {"fx"}
    class_budget.set_budgets({"fx": None})
    assert class_budget.budgets() == {}


def test_a_job_waiting_for_a_failed_parent_is_not_startable_later(conn):
    a, b = _job(conn, "EURUSD=X"), _job(conn, "EURUSD=X")
    jobs_db.set_dependency(conn, b, a)
    jobs_db.delete_queued_job(conn, a)
    assert jobs_db.startable_later(conn, {"fx"}) is False and jobs_db.has_startable_job(conn) is False


def test_the_worker_rereads_the_count_after_a_job_and_the_setting_at_once(conn, monkeypatch):
    clock, counts = [0.0], []
    monkeypatch.setattr(class_budget, "used", lambda c, now=None: (counts.append(1), {"fx": 2.0})[1])
    gate = class_budget.Gate(lambda: clock[0])
    assert gate.blocked(conn) == frozenset() and not counts
    settings.save({class_budget.KEY: {"fx": 1}})
    assert gate.blocked(conn) == {"fx"} and gate.blocked(conn) == {"fx"} and len(counts) == 1
    settings.save({class_budget.KEY: {"fx": 5}})
    assert gate.blocked(conn) == frozenset() and len(counts) == 2
    gate.refresh()
    gate.blocked(conn)
    clock[0] = 61.0
    gate.blocked(conn)
    assert len(counts) == 4


def test_the_worker_waits_for_monday_but_leaves_when_only_a_failed_parent_holds_the_queue(conn, monkeypatch):
    """Le worker reste (la file repart seule lundi) si le budget seul retient ; il s'arrête si seul un parent en échec retient (rien ne se
    débloque sans l'utilisateur), et l'application n'en relance pas un pour rien."""
    from patrick.system import worker
    from patrick.webapp import run_manager

    settings.save({class_budget.KEY: {"fx": 0}})
    a, b = _job(conn, "EURUSD=X"), _job(conn, "XLV")
    jobs_db.set_dependency(conn, b, a)
    sleeps = []

    def sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 3:                                           # l'utilisateur retire le parent
            jobs_db.delete_queued_job(conn, a)

    monkeypatch.setattr(worker.time, "sleep", sleep)
    monkeypatch.setattr(worker, "_leaves_for_update", lambda *args: False)
    worker._worker_loop(1, trackdb.default_db_path(), poll_interval=0.0, idle_timeout=-1.0)
    assert sleeps == [5.0] * 3 and jobs_db.list_queued_job_ids(conn) == [b]

    launched = []
    monkeypatch.delenv("PATRICK_NO_AUTO_WORKER", raising=False)
    monkeypatch.setattr(run_manager, "ensure_worker_running", lambda: launched.append(1))
    run_manager.recover_interrupted_runs(force=True)
    assert not launched
    jobs_db.clear_dependencies(conn, b)
    run_manager.recover_interrupted_runs(force=True)
    assert launched
