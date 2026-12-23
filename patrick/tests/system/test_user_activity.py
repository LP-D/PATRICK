"""OP16 (lot I, 23/12/2026) : l'entraînement laisse le PC à la personne qui s'en sert. Désactivé par défaut, jamais pour une passe de prédictions."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from patrick.core import settings
from patrick.system import user_activity, worker
from patrick.tracking import jobs


@pytest.fixture
def job(conn):
    job_id = jobs.enqueue_job(conn, "{}")
    with conn:
        conn.execute("UPDATE job SET status = 'running', started_at = datetime('now') WHERE job_id = ?", (job_id,))
    return job_id


def test_nothing_is_suspended_unless_it_was_asked_for(monkeypatch):
    monkeypatch.setattr(user_activity, "idle_seconds", lambda: 0.0)
    assert user_activity.quiet_minutes() == 0 and user_activity.active() is False


@pytest.mark.parametrize("value", ["", "abc", -3, 500, None])
def test_an_unusable_setting_means_off(value):
    user_activity.set_quiet_minutes(value)
    assert user_activity.quiet_minutes() == 0


def test_a_system_that_does_not_tell_never_suspends(monkeypatch):
    user_activity.set_quiet_minutes(10)
    monkeypatch.setattr(user_activity, "idle_seconds", lambda: None)
    assert user_activity.active() is False


def test_the_training_waits_until_the_keyboard_has_been_quiet_and_the_wait_is_not_counted(conn, job, monkeypatch):
    user_activity.set_quiet_minutes(10)
    idle = iter([5.0, 300.0, 601.0])
    monkeypatch.setattr(user_activity, "idle_seconds", lambda: next(idle))
    slept = []
    user_activity.wait_until_quiet(conn, job, sleep=slept.append)
    assert len(slept) == 2
    (row,) = conn.execute("SELECT reason, job_id, ended_at IS NOT NULL FROM machine_idle").fetchall()
    assert row == ("user", job, 1)


def test_the_worker_checks_it_at_every_pause_point(conn, job, monkeypatch):
    seen = []
    monkeypatch.setattr(user_activity, "wait_until_quiet", lambda c, j: seen.append(j))
    worker._pause_gate(conn, job)()
    assert seen == [job]


def test_a_prediction_pass_never_reads_it():
    import inspect

    from patrick.live import predict, refresh
    assert "user_activity" not in inspect.getsource(refresh) + inspect.getsource(predict)


def test_the_setting_is_on_the_health_page_and_the_queue_says_when_it_waits(monkeypatch):
    from patrick.webapp import app as webapp
    client = TestClient(webapp.app)
    client.cookies.set("patrick_lang", "fr")
    assert client.post("/api/queue/quiet", data={"minutes": "15", "night_passes": "2"}, follow_redirects=False).status_code == 303
    assert settings.load()["training_quiet_minutes"] == 15
    monkeypatch.setattr(user_activity, "idle_seconds", lambda: 3.0)
    assert client.get("/api/run-state").json()["waits_for_user"] == 15
    page = client.get("/fragments/night-queue").text
    assert settings.load()["night_passes"] == 2 and '<option value="2" selected>' in page
    assert 'name="minutes"' in page and 'value="15"' in page
    client.post("/api/queue/quiet", data={"minutes": ""}, follow_redirects=False)
    assert client.get("/api/run-state").json()["waits_for_user"] is None
