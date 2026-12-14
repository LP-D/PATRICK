"""Processus de l'application : serveur web, fenêtre, ports. Rien ici ne dépend de l'interface graphique."""
from __future__ import annotations

import contextlib
import os
import socket
import subprocess
import sys
import time
import webbrowser
from collections.abc import Callable
from pathlib import Path

import psutil

from patrick.core import settings

CREATE_NO_WINDOW = 0x08000000
DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200
APP_PROFILE_NAME = "app-profile-stable"      # profil dédié : n'interfère pas avec le Chrome habituel
WINDOW_SIZE = "1440,900"


def project_dir() -> Path:
    """Dossier du projet Python (celui de `pyproject.toml`)."""
    return Path(__file__).resolve().parents[2]


def repo_root() -> Path:
    """Racine du dépôt git (le dossier qui contient `patrick/`, `app/`, `docs/`)."""
    return project_dir().parent


def data_dir() -> Path:
    return settings.settings_path().parent


def log_dir() -> Path:
    path = data_dir() / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def profile_dir() -> Path:
    return data_dir() / APP_PROFILE_NAME


def console_python() -> str:
    """Interpréteur avec console (`python.exe`) même quand on tourne sous `pythonw.exe` : pour les sous-processus
    dont on capture la sortie."""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":
        console = exe.with_name("python.exe")
        if console.exists():
            return str(console)
    return str(exe)


def _no_window() -> int:
    return CREATE_NO_WINDOW if os.name == "nt" else 0


def run_hidden(args: list[str], *, cwd: str | Path | None = None, timeout: float = 60,
               env: dict | None = None) -> subprocess.CompletedProcess:
    """Lance un programme sans fenêtre, avec délai maximum. Ne lève jamais : code -1 si délai dépassé / introuvable."""
    try:
        return subprocess.run(args, cwd=cwd, capture_output=True, text=True, timeout=timeout, check=False,
                              encoding="utf-8", errors="replace", creationflags=_no_window(),
                              env={**os.environ, **(env or {})})
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(args, -1, "", "délai dépassé")
    except OSError as exc:
        return subprocess.CompletedProcess(args, -1, "", str(exc))


def spawn_detached(args: list[str], *, cwd: str | Path | None = None, log: Path | None = None) -> subprocess.Popen:
    """Lance un processus qui survit à celui qui l'a lancé (sans fenêtre)."""
    flags = (DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW) if os.name == "nt" else 0
    common = {"cwd": cwd, "stdin": subprocess.DEVNULL, "creationflags": flags, "close_fds": True,
              "start_new_session": os.name != "nt"}
    if log is None:
        return subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **common)
    with open(log, "ab") as out:
        return subprocess.Popen(args, stdout=out, stderr=out, **common)


# --- ports et serveur -------------------------------------------------------------------------------------------

def port_open(port: int, host: str = "127.0.0.1", timeout: float = 0.3) -> bool:
    with contextlib.closing(socket.socket(socket.AF_INET, socket.SOCK_STREAM)) as s:
        s.settimeout(timeout)
        return s.connect_ex((host, port)) == 0


def wait_for_port(port: int, timeout_s: float, *, alive: Callable[[], bool] | None = None,
                  tick: Callable[[], None] | None = None) -> bool:
    """Attend que `port` accepte les connexions. `alive` : abandonne dès qu'il renvoie False (serveur mort)."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if port_open(port):
            return True
        if alive is not None and not alive():
            return False
        if tick:
            tick()
        time.sleep(0.2)
    return port_open(port)


def listening_pids(port: int) -> list[int]:
    pids: set[int] = set()
    try:
        connections = psutil.net_connections(kind="tcp")
    except (psutil.AccessDenied, OSError):
        return []
    for conn in connections:
        # Socket en écoute = pas d'adresse distante. Le statut LISTEN, lui, n'est pas fiable sous certaines
        # versions de Windows (psutil renvoie « NONE » pour une socket pourtant en écoute).
        if conn.laddr and conn.laddr.port == port and not conn.raddr and conn.pid:
            pids.add(conn.pid)
    return sorted(pids)


def is_worker_cmdline(cmd: list[str] | None) -> bool:
    """Vrai pour la ligne de commande d'un entraînement (`python -m patrick.cli worker ...`)."""
    cmd = cmd or []
    return "patrick.cli" in cmd and "worker" in cmd


# Variables d'environnement qui donnent à un processus une AUTRE installation (aperçu isolé, tests) : ses processus ne sont pas les nôtres.
_INSTALL_ENV = ("PATRICK_DB_PATH", "PATRICK_SETTINGS_PATH")


def _install_key(env) -> tuple[str, ...]:
    return tuple(os.path.normcase(env.get(name) or "") for name in _INSTALL_ENV)


def is_isolated_install() -> bool:
    """Ce processus travaille-t-il sur une base ou des réglages à part (aperçu, tests) ?"""
    return any(_install_key(os.environ))


def _same_install(proc: psutil.Process) -> bool:
    """Ce processus travaille-t-il sur la même base et les mêmes réglages que nous ? Dans le doute (lecture refusée), oui."""
    try:
        return _install_key(proc.environ()) == _install_key(os.environ)
    except (psutil.Error, OSError):
        return True


def _patrick_processes(match: Callable[[list[str]], bool]) -> list[psutil.Process]:
    """Processus de cette installation dont la ligne de commande satisfait `match`."""
    return [proc for proc in psutil.process_iter(["cmdline"]) if match(proc.info.get("cmdline") or []) and _same_install(proc)]


def worker_processes() -> list[psutil.Process]:
    """Processus d'entraînement (`patrick.cli worker`) de cette installation, lanceur de l'environnement virtuel compris."""
    return _patrick_processes(is_worker_cmdline)


def server_processes() -> list[psutil.Process]:
    """Serveurs web (`patrick.cli serve`) de cette installation, y compris celui qui démarre et n'écoute pas encore."""
    return _patrick_processes(lambda cmd: "patrick.cli" in cmd and "serve" in cmd)


def sync_running() -> bool:
    """Une synchronisation (`patrick.cli sync`) de cette installation tourne-t-elle ?"""
    return bool(_patrick_processes(lambda cmd: "patrick.cli" in cmd and "sync" in cmd))


def _self_and_launchers(stop_at: int | None = None) -> set[int]:
    """Ce processus et ceux qui l'ont lancé, jusqu'à `stop_at` exclu. Sous Windows, le `python.exe` d'un environnement virtuel n'est qu'un
    lanceur : l'interpréteur est son enfant et meurt avec lui. L'assistant de relance, lancé par le serveur qu'il arrête, doit donc
    épargner son lanceur autant que lui-même."""
    me = psutil.Process()
    keep = {me.pid}
    with contextlib.suppress(psutil.Error):
        for parent in me.parents():
            if parent.pid == stop_at:
                break
            keep.add(parent.pid)
    return keep


def stop_processes(procs: list[psutil.Process], *, wait_s: float = 5.0) -> None:
    """Arrête ces processus (puis les force après `wait_s`), jamais celui qui appelle ni ceux qui l'ont lancé."""
    keep = _self_and_launchers()
    victims = [p for p in procs if p.pid not in keep]
    for p in victims:
        with contextlib.suppress(psutil.NoSuchProcess, psutil.AccessDenied):
            p.terminate()
    _, alive = psutil.wait_procs(victims, timeout=wait_s)
    for p in alive:
        with contextlib.suppress(psutil.NoSuchProcess, psutil.AccessDenied):
            p.kill()
    psutil.wait_procs(alive, timeout=2.0)


def descendants(proc: psutil.Process) -> list[psutil.Process]:
    """Les descendants de `proc` ; aucun s'il vient de disparaître (arrêter un serveur emporte son lanceur l'instant d'après)."""
    try:
        return proc.children(recursive=True)
    except psutil.Error:
        return []


def _worker_survivors(proc: psutil.Process) -> set[int]:
    """Les entraînements descendants de `proc` (le worker est lancé par le serveur web, détaché mais encore son enfant pour le
    système) et tout ce qu'ils ont lancé : calcul parallèle, suivi de ressources. Arrêter le serveur ne doit pas les emporter."""
    spared: set[int] = set()
    for child in descendants(proc):
        with contextlib.suppress(psutil.NoSuchProcess, psutil.AccessDenied):
            if child.pid not in spared and is_worker_cmdline(child.cmdline()):
                spared.add(child.pid)
                spared.update(p.pid for p in descendants(child))
    return spared


def kill_process_tree(pid: int, *, wait_s: float = 5.0) -> bool:
    """Arrête `pid` et ses descendants, SAUF le processus appelant et son lanceur (`_self_and_launchers`) : l'assistant de relance est
    lancé par le serveur qu'il doit arrêter, donc il en est un descendant. Jusqu'au 13/12/2026 seul l'appelant était épargné : sous
    Windows l'assistant mourait avec son lanceur à « Arrêt de PATRICK… », et le serveur ne revenait jamais.

    Sont aussi épargnés les entraînements (`patrick.cli worker`) et leurs descendants : le serveur web les lance, détachés, pour
    qu'un run survive à sa fermeture. Sans cette exception, fermer la fenêtre, relancer le serveur ou « Arrêter PATRICK » tuait le
    run en cours (le job restait « running » puis passait en erreur « worker interrupted »)."""
    try:
        proc = psutil.Process(pid)
    except psutil.NoSuchProcess:
        return False
    spared = _worker_survivors(proc) | _self_and_launchers(stop_at=pid)
    victims = [p for p in (*descendants(proc), proc) if p.pid not in spared]
    for p in victims:
        with contextlib.suppress(psutil.NoSuchProcess, psutil.AccessDenied):
            p.terminate()
    _, alive = psutil.wait_procs(victims, timeout=wait_s)
    for p in alive:
        with contextlib.suppress(psutil.NoSuchProcess, psutil.AccessDenied):
            p.kill()
    return True


def stop_server(port: int) -> int:
    """Arrête ce qui écoute sur `port` (le serveur web ; le « worker » d'entraînement continue). Renvoie le nombre
    de processus arrêtés."""
    count = 0
    for pid in listening_pids(port):
        if pid != os.getpid() and kill_process_tree(pid):
            count += 1
    return count


def start_server(port: int) -> subprocess.Popen:
    from patrick.system.logfiles import rotate_if_large

    log = log_dir() / "serve-stable.log"
    for path in (log, Path(f"{log}.err")):          # 272 Mo et 93 Mo au 30/11 : jamais tournés jusque-là
        rotate_if_large(path)
    with open(log, "ab") as out, open(f"{log}.err", "ab") as err:
        return subprocess.Popen([console_python(), "-m", "patrick.cli", "serve", "--port", str(port)],
                                cwd=project_dir(), stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                                creationflags=_no_window())


def server_error_tail(lines: int = 8) -> str:
    from patrick.system.logfiles import tail_text

    return tail_text(log_dir() / "serve-stable.log.err", lines)     # la fin seulement : le fichier entier faisait 93 Mo


def worker_running() -> bool:
    """Un processus d'entraînement (`patrick.cli worker`) existe-t-il ? Il peut être en pause ou sans travail : voir `training.status`."""
    return bool(worker_processes())


NIGHTLY_MARKERS = ("daily_predict.py", "nightly_run.ps1")


def backup_running() -> bool:
    """Une sauvegarde de la base (`scripts/backup_db.py` : tâche de nuit, Réglages, mise à jour) tourne-t-elle ?"""
    for proc in psutil.process_iter(["cmdline"]):
        if any("backup_db.py" in arg for arg in proc.info.get("cmdline") or []):
            return True
    return False


def nightly_running() -> bool:
    """La tâche de nuit (`nightly_run.ps1`, ou l'une de ses passes `daily_predict.py`) tourne-t-elle ?"""
    for proc in psutil.process_iter(["cmdline"]):
        cmd = proc.info.get("cmdline") or []
        if any(marker in arg for arg in cmd for marker in NIGHTLY_MARKERS):
            return True
    return False


# --- fenêtre ----------------------------------------------------------------------------------------------------

def browser_candidates() -> list[Path]:
    env = os.environ
    bases = [env.get("ProgramFiles"), env.get("ProgramFiles(x86)"), env.get("LOCALAPPDATA")]
    paths = [Path(b) / rel for b in bases if b for rel in (r"Google\Chrome\Application\chrome.exe",)]
    paths += [Path(b) / r"Microsoft\Edge\Application\msedge.exe" for b in bases[:2] if b]
    return paths


def find_browser() -> Path | None:
    return next((p for p in browser_candidates() if p.exists()), None)


def open_window(url: str, *, app_window: bool = True) -> bool:
    """Ouvre PATRICK. Renvoie True si la fenêtre est une fenêtre dédiée dont on peut détecter la fermeture."""
    browser = find_browser() if app_window else None
    if browser is None:
        webbrowser.open(url)
        return False
    subprocess.Popen([str(browser), f"--app={url}", f"--user-data-dir={profile_dir()}", "--no-first-run",
                      "--no-default-browser-check", "--disable-background-mode", f"--window-size={WINDOW_SIZE}"],
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return True


def window_processes() -> list[psutil.Process]:
    """Processus Chrome/Edge qui utilisent le profil dédié de cette installation."""
    needle = os.path.normcase(str(profile_dir()))
    return [proc for proc in psutil.process_iter(["name", "cmdline"])
            if (proc.info.get("name") or "").lower() in ("chrome.exe", "msedge.exe")
            and any(needle in os.path.normcase(arg) for arg in proc.info.get("cmdline") or [])]


def window_count() -> int:
    """Nombre de processus de la fenêtre (0 = fenêtre fermée)."""
    return len(window_processes())


def close_window(wait_s: float = 5.0) -> bool:
    """Ferme la fenêtre de PATRICK : d'abord comme un clic sur la croix (`taskkill` sans `/F`), puis de force après `wait_s`. Renvoie False
    s'il n'y en avait pas."""
    if not window_processes():
        return False
    for proc in window_processes():
        if not any(arg.startswith("--type=") for arg in proc.info.get("cmdline") or []):      # le processus principal, qui porte la fenêtre
            run_hidden(["taskkill.exe", "/PID", str(proc.pid)], timeout=10)
    deadline = time.monotonic() + wait_s
    while window_count() and time.monotonic() < deadline:
        time.sleep(0.2)
    stop_processes(window_processes())
    return True
