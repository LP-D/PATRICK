"""Le lanceur de bureau : l'enchaînement mise à jour -> assistant -> fusion -> serveur -> fenêtre -> publication,
et chaque réglage qui en désactive une étape. Tout ce qui touche au système (ports, processus, fenêtre,
sous-processus de synchronisation) est remplacé : seul l'ordre et les décisions du lanceur sont testés."""
from __future__ import annotations

import json
import sys
from types import SimpleNamespace

import psutil
import pytest

from patrick.core import settings
from patrick.desktop import launcher, prefs, runtime, share, training, update
from patrick.desktop.ui import Reporter
from patrick.sync import core as sync


class FakeReporter(Reporter):
    def __init__(self, setup_choice=None):
        self.statuses: list[str] = []
        self.errors: list[str] = []
        self.hidden = 0
        self.setup_asked = 0
        self.setup_choice = setup_choice

    def status(self, text):
        self.statuses.append(text)

    def hide(self):
        self.hidden += 1

    def error(self, text):
        self.errors.append(text)

    def ask_setup(self):
        self.setup_asked += 1
        return self.setup_choice


class Env:
    """Un « système » factice : enregistre ce que le lanceur lui demande."""

    def __init__(self, monkeypatch):
        self.events: list[str] = []
        self.server_up = False
        self.window_trackable = True
        self.update_result = {"status": "uptodate", "message": "PATRICK est à jour."}
        self.sync_result = {"code": 0, "lines": ["fusion : 3 run(s) importé(s)"], "seconds": 1}
        self.start_ok = True
        mp = monkeypatch
        mp.setattr(launcher, "WINDOW_POLL_S", 0)
        mp.setattr(launcher, "WINDOW_APPEAR_POLL_S", 0)
        mp.setattr(runtime, "port_open", lambda port, *a, **k: self.server_up)
        mp.setattr(runtime, "stop_server", self._stop)
        mp.setattr(runtime, "start_server", self._start)
        mp.setattr(runtime, "wait_for_port", lambda port, timeout, **k: self.start_ok)
        mp.setattr(runtime, "open_window", self._open)
        mp.setattr(runtime, "server_error_tail", lambda lines=8: "trace")
        mp.setattr(update, "apply", self._update)
        mp.setattr(launcher, "run_sync", self._sync)
        mp.setattr(launcher, "start_push_background", lambda: self.events.append("push"))
        mp.setattr(launcher, "start_after_close", self._after_close)
        mp.setattr(launcher, "resume_queue_detached", lambda: self.events.append("resume_queue"))
        mp.setattr(launcher, "_notify_run_continues", lambda runs: self.events.append(f"notify:{','.join(runs)}"))
        self.work = {"state": training.NONE, "runs": [], "queued": 0}
        mp.setattr(training, "status", lambda: self.work)
        mp.setattr(training, "stop", self._stop_training)
        self.nightly = False
        mp.setattr(runtime, "nightly_running", lambda: self.nightly)
        mp.setattr(launcher, "restart_launcher", lambda: self.events.append("restart_launcher"))
        self.counts = iter([])
        mp.setattr(runtime, "window_count", lambda: next(self.counts, 0))

    def _after_close(self, *, do_update, do_push):
        self.events.append("after_close:" + "+".join(n for n, on in (("update", do_update), ("push", do_push)) if on))

    def _stop_training(self, wait_s=30.0):
        self.events.append("stop_training")
        runs, self.work = self.work["runs"], {"state": training.NONE, "runs": [], "queued": 1}
        return runs

    def _stop(self, port):
        self.events.append("stop_server")
        self.server_up = False
        return 1

    def _start(self, port):
        self.events.append("start_server")
        self.server_up = True
        return SimpleNamespace(poll=lambda: None)

    def _open(self, url, app_window=True):
        self.events.append(f"open_window:{'app' if app_window else 'browser'}")
        self.counts = iter([1, 0, 0, 0])                      # la fenêtre apparaît puis se ferme tout de suite
        return self.window_trackable

    def _update(self, **kw):
        self.events.append("update")
        return self.update_result

    def _sync(self, mode, on_tick=None):
        self.events.append(f"sync:{mode}")
        return self.sync_result


@pytest.fixture
def env(monkeypatch):
    return Env(monkeypatch)


def configure(tmp_path, *, folder=True, **prefs_changes):
    if folder:
        share.apply(str(tmp_path / "PATRICK"), wealth_reference=False)
    prefs.mark_setup_done()
    if prefs_changes:
        prefs.update(prefs_changes)


@pytest.fixture(autouse=True)
def _own_data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_SETTINGS_PATH", str(tmp_path / "pc" / ".patrick" / "settings.json"))


def test_a_missing_data_disk_stops_the_launcher_before_anything_starts(env, tmp_path, monkeypatch):
    configure(tmp_path)
    monkeypatch.setenv("PATRICK_DATA_ROOT", str(tmp_path / "PATRICK DATA"))
    rep = FakeReporter()

    assert launcher.run(rep) == 1

    assert env.events == [] and len(rep.errors) == 1 and "PATRICK DATA" in rep.errors[0]


def test_a_deferred_merge_is_named_in_the_launcher_log(env, tmp_path):
    configure(tmp_path)
    env.sync_result = {"code": 0, "seconds": 30, "lines": ["Reporté : fusion reportée : Fichier corrompu (sha256 différent) : patrick.db.gz"]}

    launcher.run(FakeReporter())

    log = (runtime.log_dir() / "launcher.log").read_text(encoding="utf-8")
    line = next(entry for entry in log.splitlines() if "synchronisation (fusion)" in entry)
    assert "reportée" in line and "sha256" in line                    # « code 0 » seul laissait croire que la fusion avait eu lieu


def test_a_merge_that_ran_is_logged_as_before(env, tmp_path):
    configure(tmp_path)

    launcher.run(FakeReporter())

    log = (runtime.log_dir() / "launcher.log").read_text(encoding="utf-8")
    line = next(entry for entry in log.splitlines() if "synchronisation (fusion)" in entry)
    assert "code 0" in line and "reportée" not in line


def test_normal_launch_runs_every_step_in_order(env, tmp_path):
    configure(tmp_path)
    rep = FakeReporter()
    assert launcher.run(rep) == 0
    assert env.events == ["update", "sync:pull", "start_server", "open_window:app", "stop_server", "after_close:update+push"]
    assert rep.errors == []


def test_closing_the_window_during_the_night_leaves_the_publication_to_the_night(env, tmp_path):
    """Le 21/11, la phase des fonds de la nuit s'est arrêtée 11 s après une publication lancée à la fermeture de la fenêtre."""
    configure(tmp_path)
    env.nightly = True
    assert launcher.run(FakeReporter()) == 0
    assert "stop_server" in env.events and not any(e.startswith("after_close") for e in env.events)
    log = (runtime.log_dir() / "launcher.log").read_text(encoding="utf-8")
    assert "laissées à la nuit" in log


def test_launch_records_what_happened_for_the_settings_page(env, tmp_path):
    configure(tmp_path)
    launcher.run(FakeReporter())
    last = launcher.read_json(launcher.LAST_LAUNCH)
    assert last["sync"]["lines"] == ["fusion : 3 run(s) importé(s)"] and last["update"]["status"] == "uptodate"


def test_without_a_shared_folder_nothing_is_synchronised(env, tmp_path):
    configure(tmp_path, folder=False)
    launcher.run(FakeReporter())
    assert env.events == ["update", "start_server", "open_window:app", "stop_server", "after_close:update"]


@pytest.mark.parametrize("pref, absent, closing", [("auto_update", "update", "after_close:push"), ("sync_on_start", "sync:pull", "after_close:update+push"),
                                                   ("sync_on_close", "push", "after_close:update")])
def test_each_preference_switches_its_step_off(env, tmp_path, pref, absent, closing):
    configure(tmp_path, **{pref: False})
    launcher.run(FakeReporter())
    assert absent not in env.events and "start_server" in env.events and env.events[-1] == closing


# --- fermeture : ce que devient l'entraînement ----------------------------------------------------------------------

@pytest.mark.parametrize("work", [{"state": training.PAUSED, "runs": ["GSPC_1"], "queued": 3}, {"state": training.WAITING, "runs": [], "queued": 0}])
def test_closing_stops_a_worker_that_computes_nothing_then_updates(env, tmp_path, work):
    """Demande du 13/12/2026 : fermer PATRICK avec un run en pause doit laisser passer la mise à jour."""
    configure(tmp_path)
    env.work = work
    launcher.run(FakeReporter())
    assert env.events[-3:] == ["stop_server", "stop_training", "after_close:update+push"]     # le serveur d'abord : il relancerait un worker


def test_closing_lets_a_computing_run_finish_and_says_so(env, tmp_path):
    configure(tmp_path)
    env.work = {"state": training.RUNNING, "runs": ["GSPC_1"], "queued": 0}
    launcher.run(FakeReporter())
    assert "stop_training" not in env.events and "notify:GSPC_1" in env.events and env.events[-1] == "after_close:update+push"


def test_closing_keeps_the_worker_of_a_queue_held_until_tonight(env, tmp_path):
    configure(tmp_path)
    env.work = {"state": training.WAITING, "runs": [], "queued": 4}
    launcher.run(FakeReporter())
    assert "stop_training" not in env.events


def test_after_closing_the_update_comes_before_the_publication(env, tmp_path):
    configure(tmp_path)
    env.update_result = {"status": "updated", "message": "Mis à jour : a -> b", "interrupted": True}
    assert launcher.after_close(do_update=True, do_push=True) == 0
    assert env.events == ["update", "resume_queue", "push"]


def test_a_launch_during_a_background_run_schedules_the_update_after_it(env, tmp_path):
    configure(tmp_path)
    env.update_result = {"status": "skipped", "reason": "training", "message": "Mise à jour reportée : un entraînement est en cours."}
    update.clear_pending()
    launcher.run(FakeReporter())
    assert update.pending() is not None and "open_window:app" in env.events


# --- « Arrêter PATRICK » --------------------------------------------------------------------------------------------

@pytest.fixture
def stoppable(env, monkeypatch):
    env.window, env.killed, env.servers = True, [], []

    def close():
        was, env.window = env.window, False
        env.events.append("close_window")
        return was

    monkeypatch.setattr(runtime, "close_window", close)
    monkeypatch.setattr(runtime, "server_processes", lambda: env.servers)
    monkeypatch.setattr(runtime, "kill_process_tree", lambda pid, **k: env.killed.append(pid) or True)
    monkeypatch.setattr(runtime, "stop_processes", lambda procs, **k: env.events.append("stop_guardian") or env.killed.extend(p.pid for p in procs))
    monkeypatch.setattr(runtime, "sync_running", lambda: False)
    return env


def test_stop_ends_the_launcher_the_window_the_server_and_the_run(stoppable, monkeypatch):
    """Avant : seul le port était visé. Le lanceur rouvrait PATRICK après sa synchronisation, et le worker bloquait les mises à jour."""
    monkeypatch.setattr(launcher.SingleInstance, "owner", lambda self: psutil.Process().ppid())
    stoppable.work = {"state": training.RUNNING, "runs": ["GSPC_1"], "queued": 2}
    stoppable.servers = [SimpleNamespace(pid=77)]                        # serveur en plein démarrage : il n'écoute pas encore
    out = launcher.stop()
    assert stoppable.events == ["stop_guardian", "close_window", "stop_server", "stop_training"]
    assert stoppable.killed == [psutil.Process().ppid(), 77]
    assert out == {"stopped": True, "runs": ["GSPC_1"], "kept": [], "left": []}
    assert "GSPC_1 reprendra où il en était" in launcher.stop_message(out)


def test_a_step_that_fails_does_not_spare_the_next_ones(stoppable, monkeypatch):
    def gone():
        raise psutil.NoSuchProcess(1)

    monkeypatch.setattr(runtime, "close_window", gone)
    stoppable.work = {"state": training.PAUSED, "runs": ["dax"], "queued": 0}
    assert launcher.stop()["runs"] == ["dax"]
    assert "stop_server" in stoppable.events and stoppable.events[-1] == "stop_training"


def test_stop_can_leave_a_computing_run_but_never_a_paused_one(stoppable):
    stoppable.work = {"state": training.RUNNING, "runs": ["GSPC_1"], "queued": 0}
    out = launcher.stop(stop_run=False)
    assert out["kept"] == ["GSPC_1"] and "stop_training" not in stoppable.events
    stoppable.work = {"state": training.PAUSED, "runs": ["GSPC_1"], "queued": 0}
    assert launcher.stop(stop_run=False)["runs"] == ["GSPC_1"] and "stop_training" in stoppable.events


def test_stop_says_when_nothing_was_running(stoppable, monkeypatch):
    stoppable.window = False
    monkeypatch.setattr(runtime, "stop_server", lambda port: 0)
    out = launcher.stop()
    assert out["stopped"] is False and launcher.stop_message(out) == "PATRICK ne tournait pas."


def test_stop_names_what_finishes_by_itself(stoppable, monkeypatch):
    monkeypatch.setattr(runtime, "sync_running", lambda: True)
    out = launcher.stop()
    assert out["left"] == ["une synchronisation"] and "Une synchronisation finit seule." in launcher.stop_message(out)


def test_window_preference_opens_the_default_browser(env, tmp_path):
    configure(tmp_path, app_window=False)
    env.window_trackable = False
    assert launcher.run(FakeReporter()) == 0
    assert "open_window:browser" in env.events and "stop_server" not in env.events and "push" not in env.events


def test_a_running_server_is_reused_and_not_merged_under_its_feet(env, tmp_path):
    configure(tmp_path)
    env.server_up = True
    launcher.run(FakeReporter())
    assert "start_server" not in env.events and "sync:pull" not in env.events


def test_updated_code_restarts_the_launcher_instead_of_continuing(env, tmp_path):
    configure(tmp_path)
    env.update_result = {"status": "updated", "message": "Mis à jour"}
    assert launcher.run(FakeReporter()) == 0
    assert env.events == ["update", "restart_launcher"]


def test_failed_update_is_reported_but_patrick_still_opens(env, tmp_path):
    configure(tmp_path)
    env.update_result = {"status": "failed", "message": "pip a échoué"}
    rep = FakeReporter()
    launcher.run(rep)
    assert "pip a échoué" in rep.errors[0] and "open_window:app" in env.events


def test_an_exception_in_update_never_prevents_startup(env, tmp_path, monkeypatch):
    configure(tmp_path)
    monkeypatch.setattr(update, "apply", lambda **kw: (_ for _ in ()).throw(RuntimeError("réseau")))
    assert launcher.run(FakeReporter()) == 0 and "open_window:app" in env.events


def test_server_that_does_not_start_is_reported(env, tmp_path):
    configure(tmp_path)
    env.start_ok = False
    rep = FakeReporter()
    assert launcher.run(rep) == 1
    assert "n'a pas démarré" in rep.errors[0] and "trace" in rep.errors[0]
    assert not any(e.startswith("open_window") for e in env.events)


def test_first_run_asks_for_the_shared_folder_and_applies_the_choice(env, tmp_path):
    folder = str(tmp_path / "OneDrive" / "PATRICK")
    (tmp_path / "OneDrive").mkdir()
    rep = FakeReporter(setup_choice={"folder": folder, "wealth_reference": True, "schedule": True})
    launcher.run(rep)
    assert rep.setup_asked == 1 and sync.configured_folder() == folder and prefs.setup_done()
    assert sync.is_wealth_reference() is True
    assert "sync:pull" in env.events                          # la fusion se fait dans la foulée


def test_first_run_with_no_shared_folder_choice(env):
    rep = FakeReporter(setup_choice={"folder": None, "wealth_reference": False, "schedule": False})
    launcher.run(rep)
    assert sync.configured_folder() is None and prefs.setup_done() is True
    assert "sync:pull" not in env.events and "push" not in env.events


def test_later_leaves_the_assistant_for_next_time(env):
    rep = FakeReporter(setup_choice=None)
    launcher.run(rep)
    assert prefs.setup_done() is False and "start_server" in env.events
    launcher.run(rep)
    assert rep.setup_asked == 2


def test_existing_installation_is_not_asked_again(env, tmp_path):
    share.apply(str(tmp_path / "PATRICK"))
    settings.save({"setup_done": None})                          # installation d'avant l'assistant
    rep = FakeReporter()
    launcher.run(rep)
    assert rep.setup_asked == 0 and prefs.setup_done() is True


def test_invalid_choice_from_the_assistant_is_reported(env):
    rep = FakeReporter(setup_choice={"folder": str(share.data_dir()), "wealth_reference": False, "schedule": False})
    launcher.run(rep)
    assert rep.errors and prefs.setup_done() is False and "start_server" in env.events


def test_second_click_only_opens_another_window(env, tmp_path):
    configure(tmp_path)
    other = launcher.SingleInstance()
    assert other.acquire()
    try:
        env.server_up = True
        assert launcher.run(FakeReporter()) == 0
        assert env.events == ["open_window:app"]
    finally:
        other.release()


def test_lock_is_released_after_a_normal_run(env, tmp_path):
    configure(tmp_path)
    launcher.run(FakeReporter())
    assert not (runtime.data_dir() / "launcher.lock").exists()


def test_stale_lock_from_a_dead_process_is_taken_over():
    lock = runtime.data_dir() / "launcher.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text("99999999:123", encoding="utf-8")
    instance = launcher.SingleInstance()
    assert instance.acquire() is True
    assert launcher.SingleInstance().acquire() is False
    instance.release()


# --- fermeture de la fenêtre ---------------------------------------------------------------------------------------

def test_window_closed_needs_three_empty_checks_in_a_row(monkeypatch):
    monkeypatch.setattr(launcher, "WINDOW_POLL_S", 0)
    monkeypatch.setattr(launcher, "WINDOW_APPEAR_POLL_S", 0)
    counts = iter([1, 1, 0, 0, 1, 0, 0, 0])               # un « 0 » isolé (rechargement) ne compte pas
    seen = []
    assert launcher.wait_window_closed(lambda: seen.append(1) or next(counts)) is True
    assert len(seen) == 8


def test_window_that_never_appears_returns_false(monkeypatch):
    monkeypatch.setattr(launcher, "WINDOW_APPEAR_TIMEOUT_S", 0.05)
    monkeypatch.setattr(launcher, "WINDOW_APPEAR_POLL_S", 0.01)
    assert launcher.wait_window_closed(lambda: 0) is False


# --- relance depuis la page Réglages -------------------------------------------------------------------------------

def _relaunch_state() -> dict:
    return json.loads((runtime.data_dir() / launcher.RELAUNCH_STATE).read_text(encoding="utf-8"))


def test_relaunch_with_sync_stops_merges_restarts_then_publishes(env, tmp_path, monkeypatch):
    configure(tmp_path)
    env.server_up = True
    monkeypatch.setattr(launcher.time, "sleep", lambda s: None)
    assert launcher.relaunch(do_sync=True) == 0
    assert env.events == ["stop_server", "sync:pull", "start_server", "push"]
    state = _relaunch_state()
    assert state["state"] == "done" and "fusion : 3 run(s) importé(s)" in state["steps"]


def test_relaunch_with_update_applies_the_update_before_restarting(env, tmp_path, monkeypatch):
    configure(tmp_path)
    monkeypatch.setattr(launcher.time, "sleep", lambda s: None)
    env.update_result = {"status": "updated", "message": "Mis à jour : a -> b"}
    env.server_up = True
    launcher.relaunch(do_update=True)
    assert env.events == ["stop_server", "update", "start_server"]


def test_between_two_runs_with_patrick_closed_only_the_queue_restarts(env, tmp_path, monkeypatch):
    """Le worker continue fenêtre fermée : rouvrir un serveur que personne n'arrêtera serait un fantôme de plus."""
    configure(tmp_path)
    monkeypatch.setattr(launcher.time, "sleep", lambda s: None)
    env.update_result = {"status": "updated", "message": "Mis à jour : a -> b"}
    assert launcher.relaunch(do_update=True) == 0
    assert env.events == ["stop_server", "update", "resume_queue"] and _relaunch_state()["state"] == "done"


def test_the_queue_is_handed_back_before_the_server_restarts(env, tmp_path, monkeypatch):
    """Le serveur relancé reprend la file dès son démarrage : l'assistant ne doit plus la retenir."""
    configure(tmp_path, folder=False)
    monkeypatch.setattr(launcher.time, "sleep", lambda s: None)
    monkeypatch.setattr(update, "end_handover", lambda: env.events.append("end_handover"))
    env.server_up = True
    assert launcher.relaunch(do_update=True) == 0
    assert env.events == ["stop_server", "update", "end_handover", "start_server"]


def test_a_window_closed_during_the_relaunch_stays_closed(env, tmp_path, monkeypatch):
    configure(tmp_path)
    monkeypatch.setattr(launcher.time, "sleep", lambda s: None)
    env.server_up = True
    owners = iter([4242, None])                                # le lanceur surveillait la fenêtre, puis il est parti
    monkeypatch.setattr(launcher.SingleInstance, "owner", lambda self: next(owners))
    launcher.relaunch(do_update=True)
    assert "start_server" not in env.events and env.events[-1] == "resume_queue"


def test_stopping_patrick_during_the_relaunch_wins(env, tmp_path, monkeypatch):
    configure(tmp_path)
    monkeypatch.setattr(launcher.time, "sleep", lambda s: None)
    env.server_up = True

    def stopped_meanwhile(**kw):
        launcher._write_json(launcher.STOP_STATE, {"at": launcher.time.time() + 1})
        return env.update_result

    monkeypatch.setattr(update, "apply", stopped_meanwhile)
    launcher.relaunch(do_update=True)
    assert "start_server" not in env.events and "resume_queue" not in env.events


def test_two_relaunches_never_overlap(env, tmp_path):
    configure(tmp_path)
    other = launcher.SingleInstance("relaunch")
    assert other.acquire()
    try:
        assert launcher.relaunch(do_update=True) == 0 and env.events == []
    finally:
        other.release()


def test_relaunch_kills_the_given_server_pid_and_survives_a_failed_step(env, tmp_path, monkeypatch):
    configure(tmp_path)
    killed = []
    monkeypatch.setattr(launcher.time, "sleep", lambda s: None)
    monkeypatch.setattr(runtime, "kill_process_tree", lambda pid, **k: killed.append(pid))
    monkeypatch.setattr(launcher, "run_sync", lambda mode, on_tick=None: (_ for _ in ()).throw(OSError("disque")))
    assert launcher.relaunch(do_sync=True, server_pid=4242) == 1
    assert killed == [4242] and "start_server" in env.events        # le serveur revient quoi qu'il arrive
    assert _relaunch_state()["state"] == "error"


def test_relaunch_reports_a_server_that_does_not_come_back(env, tmp_path, monkeypatch):
    configure(tmp_path)
    monkeypatch.setattr(launcher.time, "sleep", lambda s: None)
    env.start_ok, env.server_up = False, True
    assert launcher.relaunch() == 1
    state = _relaunch_state()
    assert state["state"] == "error" and "trace" in state["message"]


# --- sous-processus de synchronisation (réel) ---------------------------------------------------------------------

def test_run_sync_captures_output_and_exit_code(monkeypatch):
    monkeypatch.setattr(launcher, "_sync_args", lambda mode: [
        sys.executable, "-c", f"print('fusion {mode}'); print(); raise SystemExit(3)"])
    out = launcher.run_sync("pull")
    assert out["code"] == 3 and out["lines"] == ["fusion pull"]


def test_run_sync_reports_a_missing_interpreter(monkeypatch):
    monkeypatch.setattr(launcher, "_sync_args", lambda mode: ["programme-inexistant-xyz"])
    assert launcher.run_sync("pull")["code"] == -1


# --- durée du démarrage (RA34) ---------------------------------------------------------------------------------------

def _launches(*rows):
    launcher._write_json(launcher.LAUNCH_TIMES, {"launches": [{"at": "2026-12-24T08:00:00+00:00", "version": v, "after_update": False, "steps": s} for v, s in rows]})


def test_each_step_of_a_cold_start_is_timed_and_kept_with_its_version(env, tmp_path, monkeypatch):
    configure(tmp_path)
    monkeypatch.setattr(update, "installed_commit", lambda repo=None: "abcdef0123")
    launcher.run(FakeReporter())
    row = launcher.launch_history()[-1]
    assert row["version"] == "abcdef01" and {"update", "sync", "server", "window"} <= set(row["steps"]) and row["after_update"] is False
    launcher.run(FakeReporter(), skip_update=True)
    last = launcher.launch_history()[-1]
    assert len(launcher.launch_history()) == 2 and last["after_update"] is True and "update" not in last["steps"]


def test_the_assistant_and_a_server_already_up_are_not_measured(env, tmp_path, monkeypatch):
    env.server_up = True
    configure(tmp_path)
    launcher.run(FakeReporter())
    assert launcher.launch_history() == []
    timer = launcher.LaunchTimer()
    assert set(timer.steps) <= {"loading"}


def test_a_failed_update_waits_for_the_user_and_is_not_timed(env, tmp_path):
    configure(tmp_path)
    env.update_result = {"status": "failed", "message": "réseau"}
    launcher.run(FakeReporter())
    assert "update" not in launcher.launch_history()[-1]["steps"]


def test_a_measure_that_fails_never_prevents_startup(env, tmp_path, monkeypatch):
    configure(tmp_path)
    monkeypatch.setattr(update, "installed_commit", lambda repo=None: 1 / 0)
    assert launcher.run(FakeReporter()) == 0 and "open_window:app" in env.events
    (tmp_path / "pc" / ".patrick" / launcher.LAUNCH_TIMES).write_text('{"launches": "abîmé"}', encoding="utf-8")
    assert launcher.launch_history() == []


def test_a_slower_step_is_named_only_with_enough_launches():
    _launches(*[("v1", {"server": 5.0, "sync": 2.0})] * 3, *[("v2", {"server": 9.0, "sync": 2.1})] * 2)
    assert launcher.compare_launches(launcher.launch_history())["slower"] == []
    from patrick.system import doctor
    assert [i["status"] for i in doctor.launch_items()] == ["info", "info"]
    _launches(*[("v1", {"server": 5.0, "sync": 2.0})] * 3, *[("v2", {"server": 9.0, "sync": 2.1})] * 3)
    comparison = launcher.compare_launches(launcher.launch_history())
    assert comparison["slower"] == ["server"] and "serveur 5.0 à 9.0 s" in launcher.slower_text(comparison)
    assert [i["status"] for i in doctor.launch_items()] == ["info", "warning"]


def test_one_version_alone_has_nothing_to_compare():
    _launches(("v1", {"server": 5.0}))
    assert launcher.compare_launches(launcher.launch_history()) is None
