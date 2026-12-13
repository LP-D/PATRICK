"""Nouvelle version disponible : le worker s'arrête entre deux runs et l'assistant de relance prend la suite (demande du 2026-12-13).

Le run en cours finit sur la version qui l'a commencé ; le suivant part avec la nouvelle. Sans demande, une file vide avec PATRICK ouvert
est laissée au serveur (`webapp/auto_update.py`)."""
from __future__ import annotations

import json
import subprocess
import sys

import pytest

from patrick.desktop import runtime, update
from patrick.system import queue_hold
from patrick.system import worker as worker_module
from patrick.tracking import db as trackdb
from patrick.tracking import jobs as jobs_db
from patrick.webapp import run_manager


_SPAWN_AFTER_WORKER = update.spawn_after_worker           # la vraie : `loop` la remplace


class Watch:
    """Surveille la version validée (`update.RestartWatch`) : `found` = ce qu'elle annonce."""

    found: dict | None = None

    def due(self):
        return Watch.found


@pytest.fixture
def loop(tmp_path, monkeypatch):
    path = str(tmp_path / "patrick.db")
    monkeypatch.setenv("PATRICK_DB_PATH", path)
    monkeypatch.setenv("PATRICK_STORE_ROOT", str(tmp_path / "store"))
    monkeypatch.setenv("PATRICK_SETTINGS_PATH", str(tmp_path / "settings.json"))
    conn = trackdb.connect(path)
    state = type("State", (), {"ran": [], "relaunched": [], "server_open": False, "conn": conn})()
    Watch.found = None
    monkeypatch.setattr(update, "RestartWatch", Watch)
    monkeypatch.setattr(update, "auto_blocker", lambda: None)
    monkeypatch.setattr(update, "spawn_after_worker", state.relaunched.append)
    monkeypatch.setattr(runtime, "port_open", lambda port: state.server_open)

    def run(conn, job, pid):
        state.ran.append(job["job_id"])
        jobs_db.finish_job(conn, job["job_id"], "done")

    monkeypatch.setattr(worker_module, "_run_one_job", run)
    state.work = lambda: worker_module.run_worker_loop(poll_interval=0.01, idle_timeout=0.05)
    yield state
    conn.close()


def _queue(conn, *names: str) -> None:
    with conn:
        for name in names:
            conn.execute("INSERT INTO job (job_id, config_json, status) VALUES (?, ?, 'queued')", (name, json.dumps({"name": name})))


def test_without_a_new_version_the_queue_runs_to_the_end(loop):
    _queue(loop.conn, "a", "b")
    loop.work()
    assert loop.ran == ["a", "b"] and loop.relaunched == []


def test_a_new_version_is_installed_between_two_runs(loop):
    _queue(loop.conn, "a", "b")
    Watch.found = {"to": "abc"}
    loop.server_open = True
    loop.work()
    assert loop.ran == ["a"] and len(loop.relaunched) == 1                    # le premier finit, le second part avec la nouvelle version
    assert jobs_db.get_job(loop.conn, "b")["status"] == "queued"


def test_background_work_is_never_interrupted_for_it(loop, monkeypatch):
    _queue(loop.conn, "a", "b")
    Watch.found = {"to": "abc"}
    monkeypatch.setattr(update, "auto_blocker", lambda: "la tâche de nuit tourne")
    loop.work()
    assert loop.ran == ["a", "b"] and loop.relaunched == []


@pytest.mark.parametrize(("server_open", "relaunched"), [(True, 0), (False, 1)])
def test_after_the_last_run_an_open_window_is_left_to_the_server(loop, server_open, relaunched):
    """Quelqu'un lit peut-être le résultat du run qui vient de finir : le serveur attend que personne ne s'en serve."""
    _queue(loop.conn, "a")
    Watch.found = {"to": "abc"}
    loop.server_open = server_open
    loop.work()
    assert loop.ran == ["a"] and len(loop.relaunched) == relaunched


def test_an_explicit_request_is_honoured_once_whatever_the_queue(loop):
    _queue(loop.conn, "a")
    update.request_after_run()
    loop.server_open = True
    loop.work()
    assert loop.ran == ["a"] and len(loop.relaunched) == 1 and update.pending() is None


def test_a_queue_held_until_tonight_lets_the_update_through(loop, monkeypatch):
    _queue(loop.conn, "a")
    monkeypatch.setattr(queue_hold, "held", lambda: True)
    Watch.found = {"to": "abc"}
    loop.work()
    assert loop.ran == [] and len(loop.relaunched) == 1 and jobs_db.get_job(loop.conn, "a")["status"] == "queued"


def test_an_assistant_that_cannot_start_leaves_the_queue_running(loop, monkeypatch):
    _queue(loop.conn, "a", "b")
    Watch.found = {"to": "abc"}

    def refuse(pid):
        raise OSError("mémoire insuffisante")

    monkeypatch.setattr(update, "spawn_after_worker", refuse)
    loop.work()
    assert loop.ran == ["a", "b"]


# ---------------------------------------------------------------- d'ici à la relance, personne ne reprend la file avec l'ancien code

@pytest.fixture
def assistant(tmp_path, monkeypatch):
    """L'assistant de relance lancé par un worker : un vrai processus, qui attend."""
    monkeypatch.setenv("PATRICK_SETTINGS_PATH", str(tmp_path / "settings.json"))
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    monkeypatch.setattr(runtime, "spawn_detached", lambda *a, **k: proc)
    _SPAWN_AFTER_WORKER(1234)
    yield proc
    proc.kill()
    proc.wait()


def test_no_worker_starts_while_the_assistant_installs_the_update(loop, assistant, monkeypatch):
    """Constaté le 13/12 : le serveur encore ouvert relançait un worker dès la fin du premier, sur l'ancienne version."""
    started = []
    monkeypatch.setattr(run_manager, "_spawn_worker", started.append)
    run_manager.ensure_worker_running()
    assert started == [] and update.handover_running() is True
    update.end_handover()
    run_manager.ensure_worker_running()
    assert len(started) == 1


def test_an_assistant_that_died_holds_nothing(loop, assistant):
    assistant.kill()
    assistant.wait()
    assert update.handover_running() is False
