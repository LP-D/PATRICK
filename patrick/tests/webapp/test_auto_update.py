"""PATRICK ouvert sans run à finir : redémarrage automatique quand personne ne s'en sert (`webapp/auto_update.py`)."""
from __future__ import annotations

import asyncio

import pytest

from patrick.desktop import training, update
from patrick.system import priority
from patrick.webapp import auto_update


class Watch:
    def __init__(self, found):
        self.found, self.asked = found, 0

    def due(self):
        self.asked += 1
        return self.found


@pytest.fixture
def quiet(monkeypatch):
    """PATRICK inutilisé depuis une heure, rien ne tourne."""
    monkeypatch.setattr(priority, "unused_for", lambda: 3600.0)
    monkeypatch.setattr(auto_update, "_predictions_running", lambda: False)
    monkeypatch.setattr(training, "status", lambda: {"state": training.NONE, "runs": [], "queued": 0})
    monkeypatch.setattr(update, "auto_blocker", lambda: None)


def test_it_restarts_when_nobody_uses_it(quiet):
    assert auto_update.restart_now(Watch({"to": "x"})) is True
    assert auto_update.restart_now(Watch(None)) is False


def test_someone_using_it_is_never_interrupted_and_github_is_not_asked(quiet, monkeypatch):
    monkeypatch.setattr(priority, "unused_for", lambda: 30.0)
    watch = Watch({"to": "x"})
    assert auto_update.restart_now(watch) is False and watch.asked == 0


def test_a_prediction_pass_is_left_to_finish(quiet, monkeypatch):
    monkeypatch.setattr(auto_update, "_predictions_running", lambda: True)
    assert auto_update.restart_now(Watch({"to": "x"})) is False


@pytest.mark.parametrize(("state", "queued", "expected"), [
    (training.RUNNING, 3, False),            # le worker mettra à jour après ce run
    (training.WAITING, 3, False),            # un run va partir
    (training.NONE, 3, False),
    (training.WAITING, 0, True),
    (training.PAUSED, 3, True),              # demande du 13/12 : un run en pause ne retient pas la mise à jour
])
def test_only_a_computing_or_coming_run_holds_it_back(quiet, monkeypatch, state, queued, expected):
    monkeypatch.setattr(training, "status", lambda: {"state": state, "runs": [], "queued": queued})
    assert auto_update.restart_now(Watch({"to": "x"})) is expected


def test_a_backup_or_the_night_holds_it_back(quiet, monkeypatch):
    monkeypatch.setattr(update, "auto_blocker", lambda: "une sauvegarde tourne")
    assert auto_update.restart_now(Watch({"to": "x"})) is False


def test_no_watcher_when_automatic_updates_are_off(monkeypatch):
    monkeypatch.setattr(update, "auto_enabled", lambda: False)
    monkeypatch.setattr(auto_update.threading, "Thread", lambda **kw: 1 / 0)
    assert auto_update.start() is False


def test_a_server_that_is_not_the_application_never_restarts_it(monkeypatch):
    monkeypatch.setattr(auto_update, "POLL_S", 0.0)
    monkeypatch.setattr(auto_update.runtime, "listening_pids", lambda port: [])
    monkeypatch.setattr(auto_update, "restart_now", lambda watch: 1 / 0)
    monkeypatch.setattr(update, "RestartWatch", lambda: None)
    auto_update._watch_loop()


# ---------------------------------------------------------------- quelqu'un s'en sert-il ?

def _request(scope: dict) -> None:
    async def app(*_args):
        return None

    asyncio.run(priority.NavigationActivity(app)(scope, None, None))


@pytest.mark.parametrize(("scope", "counts"), [
    ({"type": "http", "method": "GET", "path": "/runs", "headers": [(b"accept", b"text/html")]}, True),
    ({"type": "http", "method": "POST", "path": "/api/queue/pause", "headers": []}, True),
    ({"type": "http", "method": "GET", "path": "/api/queue", "headers": []}, False),          # page laissée ouverte qui s'actualise seule
    ({"type": "http", "method": "GET", "path": "/static/app.js", "headers": []}, False),
    ({"type": "lifespan"}, False),
])
def test_only_pages_and_actions_count_as_use(monkeypatch, scope, counts):
    monkeypatch.setattr(priority, "_last_use", priority.time.monotonic() - 1000)
    _request(scope)
    assert (priority.unused_for() < 10) is counts
