"""Ce que fait le worker, vu de l'application de bureau, et son arrêt voulu (`patrick.desktop.training`) : de vrais processus, qui portent
la ligne de commande d'un worker mais ne calculent rien."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time

import psutil
import pytest

from patrick.desktop import runtime, training
from patrick.tracking import db as trackdb
from patrick.tracking import jobs as jobs_db

# `python -c CODE patrick.cli worker` : reconnu comme un worker (`runtime.is_worker_cmdline`) ; lance un enfant, comme le calcul parallèle.
_FAKE_WORKER = ("import os, subprocess, sys, time\n"
                "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
                "print(os.getpid(), child.pid, flush=True)\ntime.sleep(120)\n")


@pytest.fixture
def conn(tmp_path, monkeypatch):
    path = str(tmp_path / "patrick.db")
    monkeypatch.setenv("PATRICK_DB_PATH", path)
    monkeypatch.setenv("PATRICK_SETTINGS_PATH", str(tmp_path / "settings.json"))
    conn = trackdb.connect(path)
    yield conn
    conn.close()


@pytest.fixture
def worker(conn):
    """Un worker et son processus de calcul : `(pid du worker, pid du calcul)`."""
    proc = subprocess.Popen([sys.executable, "-c", _FAKE_WORKER, "patrick.cli", "worker"], stdout=subprocess.PIPE, text=True)
    pid, child = (int(part) for part in proc.stdout.readline().split())
    yield pid, child
    for victim in (child, pid, proc.pid):
        try:
            psutil.Process(victim).kill()
        except psutil.Error:
            continue
    proc.wait()
    proc.stdout.close()


def _job(conn, name: str, status: str, pid: int | None = None, *, paused: bool = False) -> None:
    with conn:
        conn.execute("INSERT INTO job (job_id, config_json, status, started_at, worker_pid, pause_requested) VALUES (?, ?, ?, datetime('now'), ?, ?)",
                     (name, json.dumps({"name": name}), status, pid, int(paused)))


def test_without_a_worker_nothing_runs_whatever_the_database_says(conn):
    """« Run fantôme » : un job resté « en cours » après une coupure de courant."""
    _job(conn, "fantôme", "running", 999_999_999)
    _job(conn, "suite", "queued")
    assert training.status() == {"state": training.NONE, "runs": [], "queued": 1}


def test_a_worker_without_a_run_is_waiting(conn, worker):
    _job(conn, "fantôme", "running", 999_999_999)
    _job(conn, "suite", "queued")
    assert training.status() == {"state": training.WAITING, "runs": [], "queued": 1}


def test_a_paused_run_is_not_a_computing_run(conn, worker):
    _job(conn, "dax", "running", worker[0], paused=True)
    assert training.status() == {"state": training.PAUSED, "runs": ["dax"], "queued": 0}
    with conn:
        conn.execute("UPDATE job SET pause_requested = 0")
    assert training.status() == {"state": training.RUNNING, "runs": ["dax"], "queued": 0}


def test_an_unreadable_database_is_treated_as_a_computing_run(conn, worker, monkeypatch, tmp_path):
    broken = tmp_path / "cassee.db"
    broken.write_bytes(b"pas une base" * 100)
    monkeypatch.setattr(training.paths, "db_path", lambda: str(broken))
    assert training.status()["state"] == training.RUNNING


def test_stopping_ends_the_worker_and_its_computation_and_keeps_the_run(conn, worker):
    pid, child = worker
    _job(conn, "dax", "running", pid, paused=True)
    _job(conn, "suite", "queued")
    assert training.stop(wait_s=10) == ["dax"]
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and (psutil.pid_exists(pid) or psutil.pid_exists(child)):
        time.sleep(0.1)
    assert not psutil.pid_exists(pid) and not psutil.pid_exists(child)
    assert runtime.worker_processes() == []
    job = jobs_db.get_job(conn, "dax")
    assert job["status"] == "queued" and job["pause_requested"] == 1          # en pause il était, en pause il revient
    assert training.status() == {"state": training.NONE, "runs": [], "queued": 2}


def test_stopping_never_creates_a_database(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "absente.db"))
    assert training.stop(wait_s=1) == [] and not os.path.exists(tmp_path / "absente.db")
