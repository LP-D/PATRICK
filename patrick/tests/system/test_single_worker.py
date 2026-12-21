"""Un seul worker à la fois, et un arrêt voulu ne coûte rien au run (constat du 2026-12-13).

Du 29/11 au 11/12, deux à quatre workers calculaient en même temps : l'interface n'en montre qu'un, les autres étaient des « runs fantômes »
que ni la pause ni l'arrêt n'atteignaient, et qui faisaient refuser chaque mise à jour. Deux causes : un pouls périmé (veille du PC, base
verrouillée plus de 30 s) faisait prendre un worker vivant pour mort ; et plusieurs pages qui interrogent le serveur au même moment
lançaient chacune le leur."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading

import pytest

from patrick.system import interprocess_lock
from patrick.system import worker as worker_module
from patrick.tracking import db as trackdb
from patrick.tracking import jobs as jobs_db
from patrick.webapp import run_manager


@pytest.fixture
def db_path(tmp_path, monkeypatch):
    path = str(tmp_path / "patrick.db")
    monkeypatch.setenv("PATRICK_DB_PATH", path)
    monkeypatch.setenv("PATRICK_STORE_ROOT", str(tmp_path / "store"))
    monkeypatch.setattr(run_manager, "_last_recovery", 0.0)
    monkeypatch.delenv("PATRICK_NO_AUTO_WORKER", raising=False)
    trackdb.connect(path).close()
    return path


def _dead_pid() -> int:
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    return proc.pid


def _heartbeat(conn, pid: int, age: str) -> None:
    with conn:
        conn.execute("INSERT OR REPLACE INTO worker_heartbeat (id, pid, updated_at) VALUES (1, ?, strftime('%Y-%m-%d %H:%M:%f', 'now', ?))",
                     (pid, age))


def _running_job(conn, job_id: str, pid: int, *, paused: bool = False, resume_count: int = 0) -> None:
    with conn:
        conn.execute("INSERT INTO job (job_id, config_json, status, started_at, worker_pid, pause_requested, resume_count) "
                     "VALUES (?, ?, 'running', datetime('now'), ?, ?, ?)", (job_id, json.dumps({"name": job_id}), pid, int(paused), resume_count))


# ---------------------------------------------------------------- un worker vivant n'est jamais doublé

def test_a_live_worker_with_a_stale_heartbeat_is_still_alive(db_path, monkeypatch):
    """Réveil du PC ou base verrouillée : le pouls a plus de 30 s, le processus est bien là."""
    monkeypatch.setattr(jobs_db, "HEARTBEAT_STALE_S", 0.0)
    conn = trackdb.connect(db_path)
    _heartbeat(conn, os.getpid(), "-0 seconds")
    assert jobs_db.worker_is_alive(conn) is True
    conn.close()


def test_a_fresh_heartbeat_left_by_a_killed_worker_is_not_alive(db_path):
    conn = trackdb.connect(db_path)
    _heartbeat(conn, _dead_pid(), "-1 seconds")
    assert jobs_db.worker_is_alive(conn) is False
    _heartbeat(conn, 0, "-1 seconds")                      # place réservée par `ensure_worker_running` : le worker est en train de démarrer
    assert jobs_db.worker_is_alive(conn) is True
    _heartbeat(conn, 0, "-120 seconds")                    # réservation restée sans suite
    assert jobs_db.worker_is_alive(conn) is False
    conn.close()


def test_simultaneous_requests_launch_a_single_worker(db_path, monkeypatch):
    """02/12 à 09:51:57 : trois workers lancés dans la même seconde par trois pages ouvertes."""
    spawned = []
    monkeypatch.setattr(run_manager, "_spawn_worker", spawned.append)
    barrier = threading.Barrier(8)

    def ask():
        barrier.wait()
        run_manager.ensure_worker_running()

    threads = [threading.Thread(target=ask) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(spawned) == 1


def test_failed_worker_spawn_releases_its_reservation(db_path, monkeypatch):
    monkeypatch.setattr(run_manager.app_update, "handover_running", lambda: False)

    def fail_to_spawn(_idle_timeout):
        raise OSError("process creation failed")

    monkeypatch.setattr(run_manager, "_spawn_worker", fail_to_spawn)
    with pytest.raises(OSError, match="process creation failed"):
        run_manager.ensure_worker_running()

    conn = trackdb.connect(db_path)
    assert conn.execute("SELECT COUNT(*) FROM worker_heartbeat WHERE id = 1").fetchone()[0] == 0
    conn.close()


def test_a_second_worker_stops_at_once(db_path, monkeypatch):
    monkeypatch.setattr(worker_module, "_LOCK_WAIT_S", 0.0)
    monkeypatch.setattr(worker_module, "_worker_loop", lambda *a: (_ for _ in ()).throw(AssertionError("second worker lancé")))
    with interprocess_lock.file_lock(worker_module.worker_lock_path(db_path)):
        worker_module.run_worker_loop(poll_interval=0.01, idle_timeout=0.01)


def test_the_lock_is_free_again_once_the_worker_is_gone(db_path):
    worker_module.run_worker_loop(poll_interval=0.01, idle_timeout=0.01)
    with interprocess_lock.file_lock(worker_module.worker_lock_path(db_path)):
        pass


def test_a_worker_that_stops_gives_up_its_heartbeat(db_path):
    """Sinon la file attend 30 s de plus avant qu'un autre worker puisse partir (redémarrage entre deux runs)."""
    worker_module.run_worker_loop(poll_interval=0.01, idle_timeout=0.01)
    conn = trackdb.connect(db_path)
    assert conn.execute("SELECT COUNT(*) FROM worker_heartbeat").fetchone()[0] == 0
    conn.close()


# ---------------------------------------------------------------- arrêt voulu : ni la pause ni le quota de reprises n'y passent

def test_a_wanted_stop_keeps_the_pause_and_the_crash_allowance(db_path):
    conn = trackdb.connect(db_path)
    _running_job(conn, "paused", _dead_pid(), paused=True)
    _running_job(conn, "twice", _dead_pid(), resume_count=jobs_db.MAX_AUTO_RESUMES)
    out = jobs_db.recover_interrupted_jobs(conn, voluntary=True)
    assert sorted(out["requeued"]) == ["paused", "twice"] and out["failed"] == []
    paused, twice = jobs_db.get_job(conn, "paused"), jobs_db.get_job(conn, "twice")
    assert paused["status"] == "queued" and paused["pause_requested"] == 1
    assert paused["resume_count"] == 1                                   # > 0 : la reprise rejoue le même instantané de données
    assert twice["resume_count"] == jobs_db.MAX_AUTO_RESUMES             # inchangé : ce n'était pas un plantage
    conn.close()


def test_a_wanted_stop_can_happen_any_number_of_times(db_path):
    conn = trackdb.connect(db_path)
    _running_job(conn, "j", _dead_pid())
    for _ in range(5):
        assert jobs_db.recover_interrupted_jobs(conn, voluntary=True)["requeued"] == ["j"]
        jobs_db.claim_next_job(conn, _dead_pid())
    assert jobs_db.get_job(conn, "j")["resume_count"] == 1
    conn.close()


def test_a_paused_run_taken_back_waits_for_the_resume_button(db_path, monkeypatch):
    """Le run repris après une mise à jour reste en pause : rien n'est calculé avant « Reprendre », et le temps de pause est décompté."""
    conn = trackdb.connect(db_path)
    _running_job(conn, "p", _dead_pid(), paused=True)
    jobs_db.recover_interrupted_jobs(conn, voluntary=True)
    ran = []
    monkeypatch.setattr(worker_module, "_run_claimed_job", lambda conn, job, pid, raw: (ran.append(job["job_id"]),
                                                                                       jobs_db.finish_job(conn, job["job_id"], "done")))
    worker = threading.Thread(target=worker_module.run_worker_loop, kwargs={"poll_interval": 0.01, "idle_timeout": 0.3})
    worker.start()
    deadline = threading.Event()
    for _ in range(100):
        job = jobs_db.get_job(conn, "p")
        if job["status"] == "running":
            break
        deadline.wait(0.05)
    deadline.wait(0.5)
    assert jobs_db.get_job(conn, "p")["status"] == "running" and jobs_db.get_job(conn, "p")["pause_requested"] == 1 and ran == []
    assert conn.execute("SELECT COUNT(*) FROM machine_idle WHERE job_id = 'p' AND reason = 'pause' AND ended_at IS NULL").fetchone()[0] == 1
    assert jobs_db.set_job_paused(conn, "p", False)
    worker.join(timeout=15)
    assert ran == ["p"] and jobs_db.get_job(conn, "p")["status"] == "done"
    conn.close()
