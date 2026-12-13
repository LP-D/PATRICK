"""Le raccourci « Arrêter PATRICK » (`python -m patrick.desktop stop`) : ce qu'il demande, ce qu'il arrête, ce qu'il dit."""
from __future__ import annotations

import sys

import pytest

from patrick.desktop import __main__ as desktop
from patrick.desktop import launcher, prefs, training, ui


@pytest.fixture
def stop(monkeypatch):
    """Le système remplacé : `state.work` = ce que fait le worker, `state.answer` = réponse à la question."""
    state = type("State", (), {"work": {"state": training.NONE, "runs": [], "queued": 0}, "answer": True, "questions": [], "stops": [],
                               "updates": [], "messages": [], "result": {"stopped": True, "runs": [], "kept": [], "left": []}})()
    monkeypatch.setattr(training, "status", lambda: state.work)
    monkeypatch.setattr(ui, "ask", lambda text: (state.questions.append(text), state.answer)[1])
    monkeypatch.setattr(ui, "notify", lambda text, **kw: state.messages.append(text))
    monkeypatch.setattr(launcher, "stop", lambda *, stop_run: (state.stops.append(stop_run), state.result)[1])
    monkeypatch.setattr(launcher, "start_after_close", lambda **kw: state.updates.append(kw))
    monkeypatch.setattr(prefs, "get_bool", lambda key: True)

    def click() -> int:
        with monkeypatch.context() as m:
            m.setattr(sys, "stdout", None)                   # `pythonw` : le raccourci n'a pas de console
            return desktop.main(["stop"])

    state.click = click
    return state


def test_the_shortcut_stops_everything_then_updates_in_the_background(stop):
    assert stop.click() == 0
    assert stop.stops == [True] and stop.questions == []
    assert stop.updates == [{"do_update": True, "do_push": False}] and stop.messages == ["PATRICK est arrêté."]


def test_a_paused_run_is_stopped_without_a_question(stop):
    stop.work = {"state": training.PAUSED, "runs": ["dax"], "queued": 0}
    stop.click()
    assert stop.questions == [] and stop.stops == [True]


@pytest.mark.parametrize(("answer", "stops"), [(True, [True]), (False, [False]), (None, [])])
def test_a_computing_run_is_named_and_the_user_decides(stop, answer, stops):
    stop.work, stop.answer = {"state": training.RUNNING, "runs": ["dax"], "queued": 0}, answer
    assert stop.click() == 0
    assert "dax" in stop.questions[0] and stop.stops == stops
    if answer is None:
        assert stop.messages == [] and stop.updates == []


def test_no_update_while_something_else_is_still_finishing(stop):
    stop.result = {"stopped": True, "runs": ["dax"], "kept": [], "left": ["une synchronisation"]}
    stop.click()
    assert stop.updates == []
    assert stop.messages == ["PATRICK est arrêté.\ndax reprendra où il en était au prochain lancement.\nUne synchronisation finit seule."]


def test_nothing_running_means_nothing_more_to_do(stop):
    stop.result = {"stopped": False, "runs": [], "kept": [], "left": []}
    stop.click()
    assert stop.updates == [] and stop.messages == ["PATRICK ne tournait pas."]


def test_a_failure_is_shown_never_silent(stop, monkeypatch):
    monkeypatch.setattr(launcher, "stop", lambda *, stop_run: 1 / 0)
    assert stop.click() == 1
    assert len(stop.messages) == 1 and "n'a pas pu être arrêté" in stop.messages[0] and "launcher.log" in stop.messages[0]


def test_in_a_terminal_it_never_opens_a_window(stop, monkeypatch, capsys):
    stop.work = {"state": training.RUNNING, "runs": ["dax"], "queued": 0}
    monkeypatch.setattr(ui, "ask", lambda text: 1 / 0)
    monkeypatch.setattr(ui, "notify", lambda text, **kw: 1 / 0)
    assert desktop.main(["stop"]) == 0 and stop.stops == [True]
    assert capsys.readouterr().out == "PATRICK est arrêté.\n"
    assert desktop.main(["stop", "--keep-run"]) == 0 and stop.stops == [True, False]
