"""Processus de l'application : ports, arrêt du serveur, détection de la fenêtre."""
from __future__ import annotations

import contextlib
import os
import socket
import subprocess
import sys
import textwrap
import time
from types import SimpleNamespace

import psutil
import pytest

from patrick.desktop import runtime


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def listener():
    """Un processus fils qui écoute sur un port (comme le serveur PATRICK)."""
    port = free_port()
    code = (f"import socket, time\ns = socket.socket()\ns.bind(('127.0.0.1', {port}))\ns.listen()\n"
            "print('ready', flush=True)\ntime.sleep(120)")
    proc = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
    proc.stdout.readline()
    yield port, proc
    if proc.poll() is None:
        proc.kill()
    proc.wait()


def test_port_open_and_wait_for_port(listener):
    port, _ = listener
    assert runtime.port_open(port) is True
    assert runtime.wait_for_port(port, 1) is True
    assert runtime.port_open(free_port()) is False


def test_wait_for_port_gives_up_when_the_server_died():
    started = time.monotonic()
    assert runtime.wait_for_port(free_port(), 30, alive=lambda: False) is False
    assert time.monotonic() - started < 5


def test_listening_pids_finds_the_listener(listener):
    port, proc = listener
    assert proc.pid in runtime.listening_pids(port) or any(
        psutil.Process(p).ppid() == proc.pid for p in runtime.listening_pids(port))


def test_stop_server_kills_what_listens_on_the_port(listener):
    port, proc = listener
    assert runtime.stop_server(port) >= 1
    proc.wait(timeout=10)
    assert runtime.port_open(port) is False
    assert runtime.stop_server(port) == 0                      # rien à arrêter : pas d'erreur


def test_stop_server_never_kills_the_calling_process(monkeypatch):
    killed = []
    monkeypatch.setattr(runtime, "listening_pids", lambda port: [__import__("os").getpid(), 99999999])
    monkeypatch.setattr(runtime, "kill_process_tree", lambda pid, **kw: killed.append(pid) or True)
    runtime.stop_server(8000)
    assert killed == [99999999]


def test_console_python_maps_pythonw_to_python(tmp_path, monkeypatch):
    (tmp_path / "python.exe").write_text("")
    (tmp_path / "pythonw.exe").write_text("")
    monkeypatch.setattr(sys, "executable", str(tmp_path / "pythonw.exe"))
    assert runtime.console_python() == str(tmp_path / "python.exe")


def _fake_processes(*procs, env=None):
    return lambda attrs=None: [SimpleNamespace(info=p, environ=lambda: dict(os.environ) if env is None else env) for p in procs]


def test_window_count_only_counts_the_dedicated_profile(monkeypatch):
    monkeypatch.setattr(psutil, "process_iter", _fake_processes(
        {"name": "chrome.exe", "cmdline": ["chrome.exe", f"--user-data-dir={runtime.profile_dir()}"]},
        {"name": "chrome.exe", "cmdline": ["chrome.exe", "--user-data-dir=C:/autre"]},
        {"name": "chrome.exe", "cmdline": ["chrome.exe", f"--user-data-dir=C:/autre-installation/{runtime.APP_PROFILE_NAME}"]},
        {"name": "msedge.exe", "cmdline": ["msedge.exe", f"--app=http://x --user-data-dir={runtime.profile_dir()}"]},
        {"name": "notepad.exe", "cmdline": [runtime.APP_PROFILE_NAME]},
    ))
    assert runtime.window_count() == 2


def test_worker_running_detects_the_training_process(monkeypatch):
    monkeypatch.setattr(psutil, "process_iter", _fake_processes(
        {"cmdline": ["python.exe", "-m", "patrick.cli", "serve"]}))
    assert runtime.worker_running() is False
    monkeypatch.setattr(psutil, "process_iter", _fake_processes(
        {"cmdline": ["python.exe", "-m", "patrick.cli", "worker", "--idle-timeout", "600"]}, {"cmdline": None}))
    assert runtime.worker_running() is True


def test_processes_of_an_isolated_installation_are_not_ours(monkeypatch):
    """Un aperçu ou une suite de tests travaille sur une autre base : « Arrêter PATRICK » ne doit pas l'emporter, ni l'inverse."""
    worker = {"cmdline": ["python.exe", "-m", "patrick.cli", "worker"]}
    server = {"cmdline": ["python.exe", "-m", "patrick.cli", "serve", "--port", "8000"]}
    monkeypatch.setattr(psutil, "process_iter", _fake_processes(worker, server, env={"PATRICK_DB_PATH": "C:/ailleurs/patrick.db"}))
    assert runtime.worker_processes() == [] and runtime.server_processes() == []
    monkeypatch.setattr(psutil, "process_iter", _fake_processes(worker, server))
    assert len(runtime.worker_processes()) == 1 and len(runtime.server_processes()) == 1


def test_open_window_falls_back_to_the_default_browser(monkeypatch):
    opened = []
    monkeypatch.setattr(runtime.webbrowser, "open", opened.append)
    assert runtime.open_window("http://127.0.0.1:8000/", app_window=False) is False
    assert opened == ["http://127.0.0.1:8000/"]


def test_open_window_uses_a_dedicated_profile(monkeypatch, tmp_path):
    launched = []
    monkeypatch.setattr(runtime, "find_browser", lambda: tmp_path / "chrome.exe")
    monkeypatch.setattr(runtime.subprocess, "Popen", lambda args, **kw: launched.append(args))
    assert runtime.open_window("http://127.0.0.1:8000/") is True
    assert "--app=http://127.0.0.1:8000/" in launched[0]
    assert any(a.startswith("--user-data-dir=") and runtime.APP_PROFILE_NAME in a for a in launched[0])


def test_run_hidden_never_raises():
    assert runtime.run_hidden(["programme-inexistant-xyz"]).returncode == -1
    out = runtime.run_hidden([sys.executable, "-c", "print('ok')"])
    assert out.returncode == 0 and out.stdout.strip() == "ok"
    slow = runtime.run_hidden([sys.executable, "-c", "import time; time.sleep(30)"], timeout=0.5)
    assert slow.returncode == -1 and "délai" in slow.stderr


def _alive(pid: int) -> bool:
    try:
        return psutil.Process(pid).is_running() and psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False


def test_kill_process_tree_spares_the_training_worker_and_what_it_launched(tmp_path):
    """Régression : le worker (`patrick.cli worker`) est un enfant du serveur ; arrêter le serveur le tuait avec son run en cours.
    Le serveur et ses autres enfants (calcul web) sont arrêtés ; le worker et ses descendants continuent."""
    pids = tmp_path / "pids.txt"
    worker_py, server_py = tmp_path / "worker.py", tmp_path / "server.py"
    worker_py.write_text(textwrap.dedent(f"""
        import os, subprocess, sys, time
        sub = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        with open({str(pids)!r}, "a") as f:
            print("worker", os.getpid(), file=f)
            print("sub", sub.pid, file=f)
        time.sleep(120)
    """), encoding="utf-8")
    server_py.write_text(textwrap.dedent(f"""
        import subprocess, sys, time
        subprocess.Popen([sys.executable, {str(worker_py)!r}, "patrick.cli", "worker"])
        other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        with open({str(pids)!r}, "a") as f:
            print("other", other.pid, file=f)
        time.sleep(120)
    """), encoding="utf-8")
    proc = subprocess.Popen([sys.executable, str(server_py)])
    found: dict[str, int] = {}
    try:
        deadline = time.monotonic() + 20
        while len(found) < 3 and time.monotonic() < deadline:
            if pids.exists():
                found = {k: int(v) for k, v in (line.split() for line in pids.read_text().splitlines() if line.strip())}
            time.sleep(0.1)
        assert set(found) == {"worker", "sub", "other"}
        assert runtime.kill_process_tree(proc.pid) is True
        assert proc.poll() is not None                              # le serveur est arrêté
        assert not _alive(found["other"])                           # ses autres enfants aussi
        assert _alive(found["worker"]) and _alive(found["sub"])     # le worker et son calcul parallèle continuent
    finally:
        for pid in (*found.values(), proc.pid):
            with contextlib.suppress(psutil.NoSuchProcess):
                psutil.Process(pid).kill()


def test_nightly_running_detects_the_night_task_and_its_passes(monkeypatch):
    monkeypatch.setattr(psutil, "process_iter", _fake_processes(
        {"cmdline": ["python.exe", "-m", "patrick.cli", "serve"]}, {"cmdline": None}))
    assert runtime.nightly_running() is False
    monkeypatch.setattr(psutil, "process_iter", _fake_processes(
        {"cmdline": ["python.exe", r"C:\x\scripts\daily_predict.py", "--funds-only"]}))
    assert runtime.nightly_running() is True
    monkeypatch.setattr(psutil, "process_iter", _fake_processes(
        {"cmdline": ["powershell.exe", "-File", r"C:\x\scripts\nightly_run.ps1"]}))
    assert runtime.nightly_running() is True


def test_the_relaunch_assistant_survives_the_server_that_started_it(tmp_path):
    """Régression (10/11 au 13/12/2026) : l'assistant de relance, lancé par le serveur, mourait en l'arrêtant. Sous Windows, le `python.exe`
    d'un environnement virtuel est un lanceur dont l'interpréteur est l'enfant : `kill_process_tree` n'épargnait que l'interpréteur, le
    lanceur mourait et l'emportait. « Mettre à jour maintenant » n'a jamais abouti."""
    trace = tmp_path / "trace.txt"
    assistant, server = tmp_path / "assistant.py", tmp_path / "server.py"
    assistant.write_text(textwrap.dedent(f"""
        import sys
        from patrick.desktop import runtime
        runtime.kill_process_tree(int(sys.argv[1]))
        open({str(trace)!r}, "w").write("survit")
    """), encoding="utf-8")
    server.write_text(textwrap.dedent(f"""
        import os, time
        from patrick.desktop import runtime
        runtime.spawn_detached([runtime.console_python(), {str(assistant)!r}, str(os.getpid())], cwd={str(runtime.project_dir())!r})
        time.sleep(60)
    """), encoding="utf-8")
    proc = subprocess.Popen([sys.executable, str(server)], cwd=runtime.project_dir(),
                            env={**os.environ, "PYTHONPATH": str(runtime.project_dir())})
    try:
        proc.wait(timeout=30)                                   # le serveur est bien arrêté
        deadline = time.monotonic() + 15
        while not trace.exists() and time.monotonic() < deadline:
            time.sleep(0.1)
        assert trace.exists()
    finally:
        if proc.poll() is None:
            proc.kill()


def test_a_process_that_dies_while_being_read_does_not_break_the_stop(monkeypatch):
    """13/12/2026, essai réel : le lanceur du serveur s'éteignait entre deux lectures, l'arrêt plantait et le worker survivait."""
    def gone(self, recursive=False):
        raise psutil.NoSuchProcess(self.pid)

    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    monkeypatch.setattr(psutil.Process, "children", gone)
    assert runtime.kill_process_tree(proc.pid) is True
    assert proc.wait(timeout=10) is not None


def test_stop_processes_never_stops_the_caller_nor_what_launched_it():
    me = psutil.Process()
    runtime.stop_processes([me, *me.parents()[:1]], wait_s=0.1)
    assert me.is_running()


def test_closing_the_window_asks_first_then_insists(monkeypatch):
    state, asked, forced = {"open": True}, [], []
    main = SimpleNamespace(pid=11, info={"cmdline": ["chrome.exe", "--app=x"]})
    helper = SimpleNamespace(pid=12, info={"cmdline": ["chrome.exe", "--type=renderer"]})
    monkeypatch.setattr(runtime, "window_processes", lambda: [main, helper] if state["open"] else [])
    monkeypatch.setattr(runtime, "run_hidden", lambda args, **kw: asked.append(args))
    monkeypatch.setattr(runtime, "stop_processes", lambda procs, **kw: forced.extend(procs))
    assert runtime.close_window(wait_s=0.3) is True
    assert [a[2] for a in asked] == ["11"] and "/F" not in asked[0] and forced == [main, helper]      # elle ne se fermait pas
    state["open"] = False
    assert runtime.close_window() is False
