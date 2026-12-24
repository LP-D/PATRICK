"""Le lanceur : ce qui se passe quand on double-clique sur l'icône PATRICK.

    mise à jour -> assistant de premier démarrage -> fusion avec les autres PC -> serveur -> fenêtre
    -> (fenêtre fermée) arrêt du serveur et d'un worker en pause ou sans travail -> mise à jour -> publication de ce PC

Un run qui se calcule survit à la fermeture de la fenêtre, et se met à jour tout seul avant le run suivant (`system/worker.py`).
« Arrêter PATRICK » (`stop`) arrête tout, run compris : il reprend où il en était au lancement suivant.

Chaque étape lit ses réglages (page Réglages) et ne bloque jamais le démarrage : une mise à jour ou une
synchronisation qui échoue est journalisée (`~/.patrick/logs`), PATRICK s'ouvre quand même.
"""
from __future__ import annotations

import contextlib
import json
import os
import statistics
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import psutil

from patrick.core import paths
from patrick.desktop import prefs, runtime, share, training, update
from patrick.desktop.ui import Reporter
from patrick.sync import core as sync

SERVER_START_TIMEOUT_S = 120
WINDOW_APPEAR_TIMEOUT_S = 30
WINDOW_APPEAR_POLL_S = 1
WINDOW_POLL_S = 3
WINDOW_CLOSED_CHECKS = 3          # contrôles « fenêtre absente » d'affilée avant de considérer PATRICK fermé
SYNC_TIMEOUT_S = 4 * 3600
LAST_LAUNCH = "last_launch.json"
LAUNCH_TIMES = "launch_times.json"
LAUNCHES_KEPT = 60
LOADING_MAX_S = 60                # au-delà, le processus n'a pas été lancé pour cette ouverture
LAUNCH_STEPS = {"loading": "chargement", "update": "mise à jour", "sync": "fusion avec les autres PC", "server": "serveur", "window": "fenêtre"}
COMPARE_MIN = 3                   # ouvertures par version avant de comparer
SLOWER_RATIO, SLOWER_S = 1.3, 1.0
RELAUNCH_STATE = "relaunch.json"
STOP_STATE = "stop.json"          # heure du dernier « Arrêter PATRICK » : une relance commencée avant ne rouvre rien


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def log(message: str) -> None:
    try:
        with open(runtime.log_dir() / "launcher.log", "a", encoding="utf-8") as f:
            # heure locale voulue : c'est celle que l'utilisateur lira dans le journal
            f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {message}\n")  # noqa: DTZ005
    except OSError:
        pass


def _write_json(name: str, data: dict) -> None:
    path = runtime.data_dir() / name
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=1, sort_keys=True, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def read_json(name: str) -> dict:
    try:
        data = json.loads((runtime.data_dir() / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _record_launch(**fields) -> None:
    with contextlib.suppress(OSError):
        _write_json(LAST_LAUNCH, {**read_json(LAST_LAUNCH), **fields, "at": _now()})


# --- durée du démarrage (RA34) ----------------------------------------------------------------------------------

class LaunchTimer:
    """Durée de chaque étape entre le double-clic et l'ouverture de la fenêtre. L'assistant de premier démarrage n'est pas compté : il attend
    l'utilisateur. Une mesure qui échoue ne gêne jamais le démarrage."""

    def __init__(self) -> None:
        self.steps: dict[str, float] = {}
        with contextlib.suppress(psutil.Error):
            loading = time.time() - psutil.Process().create_time()
            if 0 <= loading < LOADING_MAX_S:
                self.steps["loading"] = loading

    @contextlib.contextmanager
    def step(self, name: str):
        started = time.perf_counter()
        try:
            yield
        finally:
            self.steps[name] = self.steps.get(name, 0.0) + time.perf_counter() - started

    def save(self, *, after_update: bool) -> None:
        try:
            entry = {"at": _now(), "version": update.installed_commit()[:8] or "inconnue", "after_update": after_update,
                     "steps": {k: round(v, 2) for k, v in self.steps.items()}}
            history = [*launch_history(), entry][-LAUNCHES_KEPT:]
            _write_json(LAUNCH_TIMES, {"launches": history})
            log("durée du démarrage : " + launch_text(entry["steps"]) + slower_text(compare_launches(history)))
        except Exception as exc:  # noqa: BLE001 -- une mesure ne doit jamais empêcher PATRICK de s'ouvrir
            log(f"durée du démarrage non enregistrée : {type(exc).__name__}")


def launch_history() -> list[dict]:
    rows = read_json(LAUNCH_TIMES).get("launches")
    return [r for r in rows if isinstance(r, dict) and isinstance(r.get("steps"), dict)] if isinstance(rows, list) else []


def launch_text(steps: dict[str, float]) -> str:
    detail = ", ".join(f"{LAUNCH_STEPS[k]} {steps[k]:.1f} s" for k in LAUNCH_STEPS if k in steps)
    return f"{sum(steps.values()):.1f} s ({detail})"


def compare_launches(history: list[dict]) -> dict | None:
    """Médiane de chaque étape pour la version en place et pour la précédente ; `slower` : étapes nettement plus longues. None sans version
    précédente. Rien n'est jugé avant `COMPARE_MIN` ouvertures de chaque côté : une seule ouverture dépend trop de ce que fait le PC."""
    if not history:
        return None
    current = history[-1]["version"]
    previous = next((r["version"] for r in reversed(history) if r["version"] != current), None)
    if previous is None:
        return None

    def medians(version: str) -> tuple[dict[str, float], dict[str, int]]:
        found: dict[str, list[float]] = {}
        for row in history:
            if row["version"] == version:
                for name, seconds in row["steps"].items():
                    found.setdefault(name, []).append(float(seconds))
        return {k: statistics.median(v) for k, v in found.items()}, {k: len(v) for k, v in found.items()}

    (now, n_now), (before, n_before) = medians(current), medians(previous)
    slower = [k for k in LAUNCH_STEPS if k in now and k in before and min(n_now[k], n_before[k]) >= COMPARE_MIN
              and now[k] > before[k] * SLOWER_RATIO and now[k] - before[k] > SLOWER_S]
    return {"current": current, "previous": previous, "now": now, "before": before, "slower": slower,
            "enough": min(sum(r["version"] == v for r in history) for v in (current, previous)) >= COMPARE_MIN}


def slower_text(comparison: dict | None) -> str:
    if not comparison or not comparison["slower"]:
        return ""
    return " ; plus long que la version précédente : " + ", ".join(
        f"{LAUNCH_STEPS[k]} {comparison['before'][k]:.1f} à {comparison['now'][k]:.1f} s" for k in comparison["slower"])


class SingleInstance:
    """Un seul lanceur « gardien » à la fois (fichier verrou : PID + heure de création du processus)."""

    def __init__(self, name: str = "launcher") -> None:
        self.path = runtime.data_dir() / f"{name}.lock"
        self._mine = False

    @staticmethod
    def _token(pid: int) -> str | None:
        try:
            return f"{pid}:{psutil.Process(pid).create_time():.0f}"
        except psutil.Error:
            return None

    def acquire(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(2):
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                try:
                    owner = self.path.read_text(encoding="utf-8").strip()
                except OSError:
                    owner = ""
                pid = owner.split(":")[0]
                if pid.isdigit() and self._token(int(pid)) == owner:
                    return False
                with contextlib.suppress(OSError):
                    self.path.unlink()            # verrou périmé (lanceur tué)
                continue
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(self._token(os.getpid()) or str(os.getpid()))
            self._mine = True
            return True
        return False

    def owner(self) -> int | None:
        """PID du processus qui tient le verrou, None si le verrou est absent ou périmé (processus mort, numéro réattribué)."""
        try:
            token = self.path.read_text(encoding="utf-8").strip()
        except OSError:
            return None
        pid = token.split(":")[0]
        return int(pid) if pid.isdigit() and self._token(int(pid)) == token else None

    def release(self) -> None:
        if self._mine:
            with contextlib.suppress(OSError):
                self.path.unlink()
            self._mine = False


# --- synchronisation --------------------------------------------------------------------------------------------

def _sync_args(mode: str) -> list[str]:
    return [runtime.console_python(), "-m", "patrick.cli", "sync", "auto", "--only", mode, "--log-file",
            str(runtime.log_dir() / "sync.log")]


def run_sync(mode: str, on_tick=None) -> dict:
    """`patrick sync auto --only <mode>` dans un sous-processus. Renvoie `{"code", "lines", "seconds"}`."""
    started = time.monotonic()
    try:
        proc = subprocess.Popen(_sync_args(mode), cwd=runtime.project_dir(), stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                errors="replace", creationflags=runtime.CREATE_NO_WINDOW if os.name == "nt" else 0)
    except OSError as exc:
        return {"code": -1, "lines": [str(exc)], "seconds": 0}
    while True:
        try:
            out, _ = proc.communicate(timeout=1)
            break
        except subprocess.TimeoutExpired:
            elapsed = time.monotonic() - started
            if elapsed > SYNC_TIMEOUT_S:
                runtime.kill_process_tree(proc.pid)
                return {"code": -1, "lines": ["délai dépassé"], "seconds": round(elapsed)}
            if on_tick:
                on_tick(elapsed)
    return {"code": proc.returncode, "lines": [ln for ln in (out or "").splitlines() if ln.strip()],
            "seconds": round(time.monotonic() - started)}


def start_push_background() -> None:
    """Publie ce PC en arrière-plan (reporté par `sync auto` s'il y a un entraînement en cours)."""
    runtime.spawn_detached(_sync_args("push"), cwd=runtime.project_dir())
    log("synchronisation (publication) lancée en arrière-plan")


def _elapsed_text(seconds: float) -> str:
    minutes, secs = divmod(int(seconds), 60)
    return f"{minutes} min {secs:02d} s" if minutes else f"{secs} s"


# --- étapes -----------------------------------------------------------------------------------------------------

def step_update(rep: Reporter, port: int) -> str:
    """Renvoie `updated` si le code a changé (il faut alors redémarrer le lanceur avec le nouveau code)."""
    if not prefs.get_bool(prefs.KEY_AUTO_UPDATE):
        return "disabled"
    rep.status("Recherche de mises à jour…")
    result = update.apply(progress=rep.status, stop_server=lambda: runtime.stop_server(port))
    log(f"mise à jour : {result['status']} - {result['message']}")
    _record_launch(update={"status": result["status"], "message": result["message"]})
    if result["status"] == "failed":
        rep.error(result["message"] + f"\n\nJournal : {runtime.log_dir() / 'launcher.log'}")
    if result.get("reason") == "training":       # un run se calcule (lancé avant, fenêtre fermée) : le worker s'en charge quand il a fini
        with contextlib.suppress(OSError):
            update.request_after_run()
            log("mise à jour programmée à la fin du run en cours")
    return result["status"]


def step_first_run(rep: Reporter) -> None:
    if prefs.setup_done():
        return
    if sync.configured_folder():           # installation existante déjà réglée : rien à demander
        prefs.mark_setup_done()
        return
    rep.hide()
    choice = rep.ask_setup()
    if choice is None:
        log("assistant : reporté (Plus tard)")
        return
    try:
        result = share.apply(choice["folder"], wealth_reference=choice.get("wealth_reference"),
                             schedule=choice["schedule"])
    except share.ShareError as exc:
        rep.error(str(exc))
        return
    for warning in result["warnings"]:
        rep.error(f"Dossier enregistré, mais : {warning}")
    log(f"assistant : dossier partagé = {result['folder'] or 'aucun'}")


def step_sync_pull(rep: Reporter) -> None:
    folder = sync.configured_folder()
    if not folder or not prefs.get_bool(prefs.KEY_SYNC_ON_START):
        return
    rep.status("Synchronisation avec tes autres PC…")
    result = run_sync("pull", on_tick=lambda s: rep.status(
        f"Synchronisation avec tes autres PC… {_elapsed_text(s)}\n(la première fois peut durer plusieurs minutes)"))
    deferred = next((line for line in result["lines"] if line.startswith("Reporté")), None)
    note = f", reportée ({deferred.removeprefix('Reporté : ')})" if deferred else ""      # `sync auto` sort en code 0 même reportée
    log(f"synchronisation (fusion) : code {result['code']} en {result['seconds']} s{note}, détail dans sync.log")
    _record_launch(sync={"mode": "pull", "code": result["code"], "lines": result["lines"][-6:]})


def start_and_wait_for_server(rep: Reporter, port: int) -> bool:
    """Démarre le serveur s'il ne tourne pas. Renvoie False (et affiche l'erreur) s'il ne répond pas."""
    if runtime.port_open(port):
        return True
    rep.status("PATRICK démarre… un instant.")
    proc = runtime.start_server(port)
    if runtime.wait_for_port(port, SERVER_START_TIMEOUT_S, alive=lambda: proc.poll() is None):
        return True
    rep.error("Le serveur n'a pas démarré.\n\n"
              f"Journal : {runtime.log_dir() / 'serve-stable.log.err'}\n\n{runtime.server_error_tail()}")
    return False


def wait_window_closed(app_window_check=None) -> bool:
    """Attend l'apparition de la fenêtre puis sa fermeture. Renvoie False si elle n'est jamais apparue."""
    app_window_check = app_window_check or runtime.window_count
    deadline = time.monotonic() + WINDOW_APPEAR_TIMEOUT_S
    appeared = False
    while time.monotonic() < deadline and not appeared:
        time.sleep(WINDOW_APPEAR_POLL_S)
        appeared = app_window_check() > 0
    if not appeared:
        return False
    empty = 0
    while empty < WINDOW_CLOSED_CHECKS:
        time.sleep(WINDOW_POLL_S)
        empty = empty + 1 if app_window_check() == 0 else 0
    return True


# --- scénarios --------------------------------------------------------------------------------------------------

def run(rep: Reporter, *, skip_update: bool = False) -> int:
    """Lance PATRICK et reste là jusqu'à la fermeture de la fenêtre. Renvoie le code de sortie."""
    port = prefs.get_port()
    url = f"http://127.0.0.1:{port}/"
    instance = SingleInstance()
    if not instance.acquire():
        return _second_click(rep, port, url)
    try:
        timer = LaunchTimer()
        cold = not runtime.port_open(port)   # serveur déjà en marche : rien à mesurer
        problem = paths.data_root_problem()
        if problem:                          # disque de données débranché : rien ne démarre, on l'explique
            log(f"démarrage annulé : {problem}")
            rep.error(problem)
            return 1
        if not skip_update:
            try:
                with timer.step("update"):
                    status = step_update(rep, port)
            except Exception as exc:  # noqa: BLE001 -- une mise à jour ne doit jamais empêcher PATRICK de s'ouvrir
                log(f"mise à jour : erreur inattendue : {exc}")
                status = "error"
            if status == "failed":           # la fenêtre d'erreur attend l'utilisateur : durée sans rapport avec PATRICK
                timer.steps.pop("update", None)
            if status == "updated":
                instance.release()
                restart_launcher()
                return 0
        try:
            step_first_run(rep)
        except Exception as exc:  # noqa: BLE001
            log(f"assistant : erreur inattendue : {exc}")
        if not runtime.port_open(port):
            try:
                with timer.step("sync"):
                    step_sync_pull(rep)
            except Exception as exc:  # noqa: BLE001
                log(f"synchronisation : erreur inattendue : {exc}")
        with timer.step("server"):
            started = start_and_wait_for_server(rep, port)
        if not started:
            return 1
        rep.hide()
        with timer.step("window"):
            tracked = runtime.open_window(url, app_window=prefs.get_bool(prefs.KEY_APP_WINDOW))
        if cold:
            timer.save(after_update=skip_update)
        if not tracked:
            return 0                         # navigateur par défaut : fermeture non détectable
        if wait_window_closed():
            try:
                _window_closed(port)
            except Exception as exc:  # noqa: BLE001 -- la fenêtre est déjà fermée : on journalise
                log(f"fermeture : erreur inattendue : {exc}")
        return 0
    finally:
        instance.release()


def _window_closed(port: int) -> None:
    """Ce qui suit la fermeture de la fenêtre : plus de serveur, plus de worker qui ne calcule rien, puis mise à jour et publication."""
    runtime.stop_server(port)
    log("fenêtre fermée : serveur arrêté")
    work = training.status()
    if work["state"] == training.PAUSED or (work["state"] == training.WAITING and not work["queued"]):
        runs = training.stop()
        log("run en pause arrêté, il restera en pause au prochain lancement : " + ", ".join(runs) if runs else "worker sans travail arrêté")
    elif work["state"] == training.RUNNING:
        log("un run continue en arrière-plan : " + ", ".join(work["runs"]))
        _notify_run_continues(work["runs"])
    do_update = prefs.get_bool(prefs.KEY_AUTO_UPDATE)
    do_push = bool(sync.configured_folder()) and prefs.get_bool(prefs.KEY_SYNC_ON_CLOSE)
    if (do_update or do_push) and runtime.nightly_running():
        # Pendant la nuit, rien de concurrent : la tâche de nuit met à jour et publie elle-même, et le 21/11 sa phase des fonds s'est
        # arrêtée 11 s après une publication lancée à la fermeture (cause non établie).
        log("fenêtre fermée pendant la tâche de nuit : mise à jour et publication laissées à la nuit")
        return
    start_after_close(do_update=do_update, do_push=do_push)


def _notify_run_continues(runs: list[str]) -> None:
    from patrick.system.notify import toast

    toast("PATRICK est fermé, un run continue", f"{', '.join(runs)} se calcule en arrière-plan. Pour tout arrêter : « Arrêter PATRICK » "
                                                "dans le menu Démarrer.")


def start_after_close(*, do_update: bool, do_push: bool) -> None:
    """Mise à jour et publication après la fermeture, dans un processus à part : la fenêtre est partie, personne n'attend."""
    args = [flag for flag, wanted in (("--update", do_update), ("--push", do_push)) if wanted]
    if args:
        with contextlib.suppress(OSError):
            runtime.spawn_detached([runtime.console_python(), "-m", "patrick.desktop", "after-close", *args], cwd=runtime.project_dir(),
                                   log=runtime.log_dir() / "relaunch.log")


def after_close(*, do_update: bool, do_push: bool) -> int:
    """PATRICK vient d'être fermé : mise à jour d'abord, publication ensuite (elle part ainsi avec le nouveau code)."""
    if do_update:
        result = update.apply()
        log(f"mise à jour (fermeture) : {result['status']} - {result['message']}")
        if result.get("interrupted"):            # worker qui attendait l'heure d'une file retenue : elle doit partir quand même
            resume_queue_detached()
    if do_push:
        with contextlib.suppress(OSError):
            start_push_background()
    return 0


def resume_queue_detached() -> None:
    """Relance un worker s'il reste des runs en file, sans serveur. Processus à part : il charge le code qui vient d'être installé."""
    with contextlib.suppress(OSError):
        runtime.spawn_detached([runtime.console_python(), "-m", "patrick.desktop", "resume-queue"], cwd=runtime.project_dir(),
                               log=runtime.log_dir() / "relaunch.log")


def restart_launcher() -> None:
    """Relance le lanceur avec le code fraîchement mis à jour (celui-ci a encore l'ancien code en mémoire)."""
    exe = Path(sys.executable)
    runtime.spawn_detached([str(exe), "-m", "patrick.desktop", "launch", "--no-update"], cwd=runtime.project_dir())
    log("lanceur relancé après mise à jour")


def _second_click(rep: Reporter, port: int, url: str) -> int:
    if not runtime.port_open(port):
        rep.status("PATRICK démarre… un instant.")
        runtime.wait_for_port(port, SERVER_START_TIMEOUT_S)
    rep.hide()
    runtime.open_window(url, app_window=prefs.get_bool(prefs.KEY_APP_WINDOW))
    return 0


def stop(*, stop_run: bool = True) -> dict:
    """« Arrêter PATRICK » : plus rien de PATRICK ne tourne après, sauf ce que le résultat annonce.

    Jusqu'au 13/12/2026, seul ce qui écoutait sur le port était arrêté : le lanceur resté en arrière rouvrait PATRICK après sa
    synchronisation, la fenêtre restait ouverte sur un serveur mort, et les workers (en pause, sans travail, en double) bloquaient les
    mises à jour. Ordre : le lanceur (il rouvrirait un serveur), la fenêtre, les serveurs, puis les workers (un serveur vivant en
    relancerait). `stop_run=False` laisse finir un run qui se calcule ; un worker en pause ou sans travail est toujours arrêté.

    Une synchronisation déjà lancée et la tâche de nuit finissent seules (`left`) : les couper en pleine écriture n'apporterait rien.
    Renvoie `{"stopped": quelque chose tournait, "runs": runs interrompus, "kept": runs laissés en cours, "left": [...]}`."""
    with contextlib.suppress(OSError):
        _write_json(STOP_STATE, {"at": time.time()})
    guardian = SingleInstance().owner()

    def stop_guardian() -> bool:
        if not guardian or guardian == os.getpid():
            return False
        runtime.stop_processes([psutil.Process(guardian)])
        return True

    def stop_servers() -> bool:                      # ceux qui n'écoutent pas (encore), ou lancés à la main sur un autre port, compris
        found = runtime.stop_server(prefs.get_port())
        for server in runtime.server_processes():
            found += runtime.kill_process_tree(server.pid)
        return found > 0

    stopped = False
    for what, action in (("le lanceur", stop_guardian), ("la fenêtre", runtime.close_window), ("le serveur", stop_servers)):
        try:
            stopped = action() or stopped
        except (psutil.Error, OSError) as exc:       # un processus qui s'éteint pendant qu'on le lit ne doit pas laisser vivre les suivants
            log(f"Arrêter PATRICK : {what} : {exc}")
            stopped = True
    work = training.status()
    kept = work["runs"] if work["state"] == training.RUNNING and not stop_run else []
    runs: list[str] = []
    if work["state"] != training.NONE and not kept:
        runs = training.stop()
        stopped = True
        if runtime.worker_running():
            log("Arrêter PATRICK : un worker résiste à l'arrêt")
    left = [what for what, alive in (("une synchronisation", runtime.sync_running()), ("la tâche de nuit", runtime.nightly_running())) if alive]
    log("Arrêter PATRICK : " + ("tout est arrêté" if stopped else "rien ne tournait")
        + (f" ; run(s) interrompu(s) : {', '.join(runs)}" if runs else "") + (f" ; run(s) laissé(s) : {', '.join(kept)}" if kept else "")
        + (f" ; finit seul : {', '.join(left)}" if left else ""))
    return {"stopped": stopped, "runs": runs, "kept": kept, "left": left}


def stop_message(result: dict) -> str:
    """Le compte rendu de `stop` pour l'utilisateur."""
    lines = ["PATRICK est arrêté." if result["stopped"] else "PATRICK ne tournait pas."]
    if result["runs"]:
        lines.append(f"{', '.join(result['runs'])} reprendra où il en était au prochain lancement.")
    if result["kept"]:
        lines.append(f"{', '.join(result['kept'])} continue en arrière-plan.")
    if result["left"]:
        what = " et ".join(result["left"])
        lines.append(f"{what[0].upper()}{what[1:]} {'finissent seules' if len(result['left']) > 1 else 'finit seule'}.")
    return "\n".join(lines)


def _stop_requested_since(started: float) -> bool:
    """A-t-on cliqué sur « Arrêter PATRICK » depuis `started` (secondes epoch) ?"""
    at = read_json(STOP_STATE).get("at")
    return isinstance(at, (int, float)) and at >= started


# --- relance demandée depuis la page Réglages --------------------------------------------------------------------

def relaunch(*, do_sync: bool = False, do_update: bool = False, server_pid: int | None = None, stop_worker: bool = False,
             wait_pid: int | None = None) -> int:
    """Processus détaché lancé par la page Réglages : arrête le serveur, met à jour et/ou fusionne le partage,
    relance le serveur. La fenêtre reste ouverte : la page attend que le serveur revienne puis se recharge.
    L'avancement est écrit dans `~/.patrick/relaunch.json`.

    Aussi lancé par le worker entre deux runs (`wait_pid`) et par le serveur quand personne ne s'en sert. Le serveur n'est relancé que s'il
    tournait : PATRICK fermé, seul un worker repart pour la suite de la file (un serveur sans fenêtre serait un fantôme de plus)."""
    instance = SingleInstance("relaunch")
    if not instance.acquire():
        log("relance demandée alors qu'une autre est en cours : ignorée")
        return 0
    try:
        return _relaunch(do_sync=do_sync, do_update=do_update, server_pid=server_pid, stop_worker=stop_worker, wait_pid=wait_pid)
    finally:
        instance.release()


def _relaunch(*, do_sync: bool, do_update: bool, server_pid: int | None, stop_worker: bool, wait_pid: int | None) -> int:
    port = prefs.get_port()
    started = time.time()
    steps: list[str] = []

    def state(value: str, message: str = "") -> None:
        with contextlib.suppress(OSError):
            _write_json(RELAUNCH_STATE, {"state": value, "message": message, "steps": steps, "at": _now()})

    if wait_pid:                                 # mise à jour demandée « à la fin du run » : le worker qui s'arrête doit être parti
        state("running", "Fin de l'entraînement en cours…")
        deadline = time.monotonic() + 600
        while time.monotonic() < deadline and psutil.pid_exists(wait_pid):
            time.sleep(1.0)
    had_server, window = bool(server_pid) or runtime.port_open(port), SingleInstance().owner()
    state("running", "Arrêt de PATRICK…")
    time.sleep(1.0)                              # laisse partir la réponse HTTP qui a lancé cette relance
    if server_pid:
        runtime.kill_process_tree(server_pid)
    runtime.stop_server(port)
    code = 0
    try:
        if do_update:
            state("running", "Mise à jour…")
            res = update.apply(progress=lambda text: state("running", text), stop_worker=stop_worker)
            steps.append(res["message"])
            log(f"mise à jour (redémarrage) : {res['status']} - {res['message']}")
        if do_sync and sync.configured_folder():
            state("running", "Synchronisation avec tes autres PC…")
            res = run_sync("pull", on_tick=lambda s: state(
                "running", f"Synchronisation avec tes autres PC… {_elapsed_text(s)}"))
            steps.extend(res["lines"][-4:] or ["Synchronisation terminée."])
            log(f"synchronisation (Réglages) : code {res['code']} en {res['seconds']} s")
            _record_launch(sync={"mode": "pull", "code": res["code"], "lines": res["lines"][-6:]})
    except Exception as exc:  # noqa: BLE001 -- on relance le serveur quoi qu'il arrive
        steps.append(f"Erreur : {exc}")
        log(f"relance : erreur inattendue : {exc}")
        code = 1
    update.end_handover()
    if _stop_requested_since(started):
        log("relance : « Arrêter PATRICK » demandé entre-temps, rien n'est rouvert")
        state("done", "PATRICK est arrêté.")
        return code
    # `window` : le lanceur qui surveille la fenêtre. S'il est parti pendant la mise à jour, la fenêtre a été fermée entre-temps.
    if not had_server or (window and SingleInstance().owner() != window):
        resume_queue_detached()
        state("done" if code == 0 else "error", "Terminé.")
        return code
    state("running", "Redémarrage de PATRICK…")
    proc = runtime.start_server(port)
    if not runtime.wait_for_port(port, SERVER_START_TIMEOUT_S, alive=lambda: proc.poll() is None):
        state("error", "Le serveur n'a pas redémarré : " + runtime.server_error_tail())
        return 1
    if do_sync and sync.configured_folder():
        with contextlib.suppress(OSError):
            start_push_background()
    state("done" if code == 0 else "error", "Terminé.")
    return code
