"""Mise à jour de la version installée depuis GitHub, avec sauvegarde de la base avant une migration (une mise à jour sans
migration ne touche pas la base : la sauvegarde de nuit suffit) et retour en arrière si l'installation des composants échoue.

On suit la branche `stable`, que la CI avance sur un commit de `main` seulement quand toutes ses vérifications sont vertes
(`.github/workflows/tests.yml`, job `promote`) : un `main` cassé ne casse plus l'application des deux PC (audit externe du
2026-10-19). Tant qu'aucune version n'est validée (`stable` absente), rien n'est installé.

Règles de sécurité : on ne touche qu'à un dépôt PROPRE (aucune modification locale suivie) qui est sur `main`
et dont la version locale est un ancêtre de `origin/stable` (avance rapide uniquement, jamais de fusion ni
d'écrasement); on ne met pas à jour le code SOUS un run qui se calcule. Un worker en pause ou sans travail, lui, est arrêté puis relancé
(`training.py`) : jusqu'au 13/12/2026 il bloquait les mises à jour aussi longtemps qu'il vivait. Une seule mise à jour à la fois
(`update.lock`) : la fermeture, le lancement et le worker peuvent en demander une au même moment.

Sans rien demander (`RestartWatch`, préférence `auto_update`) : à la fermeture de la fenêtre, entre deux runs, et quand l'application
est ouverte mais que personne ne s'en sert. Une version qui n'a pas pu être installée n'est pas retentée en boucle : seuls un lancement ou
le bouton des Réglages la réessaient.

Mise à jour pendant un entraînement (demande du 25/11), deux façons, sans jamais mélanger deux versions dans le même processus :

- « à la fin du run en cours » (`request_after_run`) : une demande est posée ; le worker la lit entre deux jobs, s'arrête proprement et
  lance l'assistant de relance (`patrick.desktop relaunch --update --wait-pid`), qui attend sa fin, met à jour et relance le serveur ;
  le serveur relance un worker si la file n'est pas vide. Le run en cours finit entièrement sur l'ancienne version.
- « maintenant » (`apply(stop_worker=True)`) : le worker est arrêté, la mise à jour passe, le serveur relancé remet le job interrompu en
  file et un nouveau worker le reprend où il en était (reprise au niveau du scan, A14 : les ajustements déjà faits ne sont pas refaits).
  La fin de ce run tourne sur la nouvelle version ; son journal le dit.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

from patrick.desktop import prefs, runtime, training
from patrick.system import interprocess_lock

BRANCH = "main"            # branche locale qui doit être extraite
RELEASE_REF = "stable"     # branche distante suivie : le dernier commit dont la CI est verte
STATE_NAME = "update_state.json"
PENDING_NAME = "update_pending.json"
HANDOVER_NAME = "update_handover.json"     # l'assistant de relance a pris la suite d'un worker : la file attend le nouveau code
LOCK_NAME = "update.lock"
LOCK_WAIT_S = 30 * 60      # attente d'une mise à jour déjà en cours (composants à réinstaller : quelques minutes)
AUTO_ENV = "PATRICK_AUTO_UPDATE"      # « 0 » : jamais de redémarrage automatique (tests) ; « 1 » : aussi sur une installation isolée
WATCH_EVERY_S = 15 * 60    # GitHub interrogé au plus tous les quarts d'heure
_GIT_ENV = {"GIT_TERMINAL_PROMPT": "0", "GIT_HTTP_LOW_SPEED_LIMIT": "1000", "GIT_HTTP_LOW_SPEED_TIME": "10"}

Progress = Callable[[str], None]


def state_path() -> Path:
    return runtime.data_dir() / STATE_NAME


def load_state() -> dict:
    try:
        data = json.loads(state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_state(**fields) -> None:
    data = {**load_state(), **fields}
    path = state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)


def pending_path() -> Path:
    return runtime.data_dir() / PENDING_NAME


def request_after_run() -> dict:
    """Demande une mise à jour à la fin du run en cours (lue par le worker entre deux jobs)."""
    data = {"requested_at": _now()}
    path = pending_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    return data


def pending() -> dict | None:
    try:
        data = json.loads(pending_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def clear_pending() -> None:
    try:
        pending_path().unlink()
    except OSError:
        pass


def spawn_after_worker(worker_pid: int) -> None:
    """Lancé par le worker qui s'arrête pour une mise à jour : l'assistant attend sa fin, met à jour, relance le serveur. D'ici là, aucun
    worker ne doit repartir (`handover_running`) : le serveur encore ouvert en relançait un, avec l'ancien code, dès la fin du premier ;
    s'il avait le temps de prendre le run suivant, la mise à jour était refusée."""
    proc = runtime.spawn_detached([runtime.console_python(), "-m", "patrick.desktop", "relaunch", "--update", "--wait-pid", str(worker_pid)],
                                  cwd=runtime.project_dir(), log=runtime.log_dir() / "relaunch.log")
    _hold_queue(proc.pid)


def _handover_path() -> Path:
    return runtime.data_dir() / HANDOVER_NAME


def _hold_queue(pid: int) -> None:
    """Aucun worker ne démarre tant que le processus `pid` vit ou jusqu'à `end_handover`."""
    import psutil

    with contextlib.suppress(psutil.Error, OSError):
        _handover_path().write_text(json.dumps({"pid": pid, "created": psutil.Process(pid).create_time()}), encoding="utf-8")


def handover_running() -> bool:
    """Une mise à jour s'installe-t-elle, ou l'assistant de relance d'un worker va-t-il le faire ? Faux dès que c'est fini ou si ce processus
    est mort : la file n'attend jamais pour rien."""
    import psutil

    try:
        data = json.loads(_handover_path().read_text(encoding="utf-8"))
        return abs(psutil.Process(int(data["pid"])).create_time() - float(data["created"])) < 1.0
    except (OSError, ValueError, KeyError, TypeError, psutil.Error):
        return False


def end_handover() -> None:
    """Le nouveau code est en place (ou ne viendra pas) : un worker peut repartir."""
    try:
        _handover_path().unlink()
    except OSError:
        pass


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class _Git:
    def __init__(self, repo: Path):
        self.repo = repo
        self.exe = shutil.which("git")

    def __call__(self, *args: str, timeout: float = 30):
        return runtime.run_hidden([self.exe or "git", "-C", str(self.repo), *args], timeout=timeout, env=_GIT_ENV)

    def out(self, *args: str, timeout: float = 30) -> str:
        proc = self(*args, timeout=timeout)
        return proc.stdout.strip() if proc.returncode == 0 else ""


def describe(repo: Path | None = None) -> dict:
    """Version installée (lecture seule, sans réseau) : `{"commit", "branch", "date", "git"}`."""
    repo = repo or runtime.repo_root()
    git = _Git(repo)
    if not git.exe or not (repo / ".git").exists():
        return {"git": False, "commit": None, "branch": None, "date": None, "repo": str(repo)}
    return {"git": True, "repo": str(repo), "commit": git.out("rev-parse", "--short", "HEAD") or None,
            "branch": git.out("rev-parse", "--abbrev-ref", "HEAD") or None,
            "date": git.out("log", "-1", "--format=%cs") or None}


def _validating(git: _Git, fetch: bool) -> int:
    """Commits de `main` que la CI n'a pas encore validés (absents de `stable`). Une information, jamais un obstacle : 0 si `main` est
    illisible. Sans elle, le bouton répondait « à jour » juste après une fusion (22/12/2026)."""
    if fetch and git("fetch", "-q", "origin", BRANCH, timeout=40).returncode != 0:
        return 0
    return int(git.out("rev-list", "--count", f"origin/{BRANCH}", "--not", "HEAD", f"origin/{RELEASE_REF}") or 0)


def _uptodate(message: str, validating: int) -> str:
    return f"{message} {validating} nouveauté(s) en cours de validation sur GitHub." if validating else message


def check(repo: Path | None = None, *, fetch: bool = True) -> dict:
    """Y a-t-il une nouvelle version ? `{"state", "message", "behind", "news", ...}` avec `state` parmi :
    `uptodate` (`validating` : nouveautés que la CI n'a pas encore validées), `available`, `unavailable` (pas de git / hors ligne),
    `skipped` (dépôt de développement)."""
    repo = repo or runtime.repo_root()
    git = _Git(repo)
    if not git.exe or not (repo / ".git").exists():
        return {"state": "unavailable", "message": "git est introuvable : les mises à jour automatiques sont indisponibles."}
    branch = git.out("rev-parse", "--abbrev-ref", "HEAD")
    if branch != BRANCH:
        return {"state": "skipped", "message": f"Ce dossier est sur la branche « {branch} » (développement) : "
                                              f"pas de mise à jour automatique.", "branch": branch}
    if git.out("status", "--porcelain", "--untracked-files=no"):
        return {"state": "skipped", "message": "Des modifications locales sont présentes : mise à jour ignorée.",
                "branch": branch}
    if fetch:
        fetched = git("fetch", "-q", "origin", RELEASE_REF, timeout=40)
        if fetched.returncode != 0:
            # `ls-remote --exit-code` : 2 = le dépôt répond mais n'a pas cette branche (aucune version validée) ;
            # toute autre erreur = injoignable.
            if git("ls-remote", "--exit-code", "--heads", "origin", RELEASE_REF, timeout=40).returncode == 2:
                return {"state": "skipped", "branch": branch,
                        "message": f"Aucune version validée n'est publiée (branche « {RELEASE_REF} » absente) : "
                                   f"mise à jour ignorée."}
            return {"state": "unavailable", "message": f"GitHub est injoignable (hors ligne ?) : "
                                                       f"{(fetched.stderr or fetched.stdout).strip()}",
                    "branch": branch}
    local, remote = git.out("rev-parse", "HEAD"), git.out("rev-parse", f"origin/{RELEASE_REF}")
    if not local or not remote:
        return {"state": "unavailable", "message": "Version introuvable.", "branch": branch}
    if local == remote:
        validating = _validating(git, fetch)
        return {"state": "uptodate", "message": _uptodate("PATRICK est à jour.", validating), "behind": 0, "validating": validating,
                "local": local, "remote": remote, "branch": branch}
    if git("merge-base", "--is-ancestor", remote, local).returncode == 0:
        # Cas courant sur le PC de développement : `main` tiré avant que la CI n'avance `stable`. Rien à installer, rien d'anormal.
        ahead = int(git.out("rev-list", "--count", f"origin/{RELEASE_REF}..HEAD") or 0)
        validating = _validating(git, fetch)
        message = _uptodate("PATRICK est à jour (cette copie est en avance sur la dernière version validée).", validating)
        return {"state": "uptodate", "message": message, "behind": 0, "validating": validating,
                "ahead": ahead, "local": local, "remote": remote, "branch": branch}
    if git("merge-base", "--is-ancestor", local, remote).returncode != 0:
        return {"state": "skipped", "message": f"La version locale n'est pas un ancêtre de origin/{RELEASE_REF} : "
                                              "mise à jour ignorée.", "local": local, "remote": remote,
                "branch": branch}
    behind = int(git.out("rev-list", "--count", f"HEAD..origin/{RELEASE_REF}") or 0)
    news = git.out("log", "-n", "8", "--format=%s", f"HEAD..origin/{RELEASE_REF}").splitlines()
    return {"state": "available", "message": f"{behind} nouveauté(s) disponible(s).", "behind": behind,
            "news": news, "local": local, "remote": remote, "branch": branch}


# A15 (200 idées, 2026-12-11) : versions figées des composants pour Windows et Python 3.12, celles avec lesquelles la suite complète passe
# (régénérées par le workflow `constraints-regen`). Appliquées seulement là où elles ont été résolues : un autre interpréteur ou un autre
# système installe comme avant, sans verrou.
WINDOWS_LOCK = "constraints-windows-py312.txt"
WINDOWS_LOCK_PYTHON = (3, 12)


def _lock_applies(version: tuple[int, ...] | None = None, platform: str | None = None) -> bool:
    """Le verrou Windows vaut-il pour cet interpréteur ?"""
    return (platform or sys.platform) == "win32" and tuple(version or sys.version_info[:2])[:2] == WINDOWS_LOCK_PYTHON


def pip_install_args(project_dir: Path, version: tuple[int, ...] | None = None, platform: str | None = None) -> list[str]:
    """Arguments de `pip install` du projet : `-c` le verrou Windows quand il existe et vaut pour cet interpréteur."""
    args = ["-m", "pip", "install", "-q", "-e", ".[web]"]
    if _lock_applies(version, platform) and (project_dir / WINDOWS_LOCK).exists():
        args += ["-c", WINDOWS_LOCK]
    return args


def _components_changed(git: _Git, local: str, remote: str) -> bool:
    """La mise à jour change-t-elle les composants à installer : le pyproject, ou le verrou là où il sert ? Sans le verrou, une version relevée
    n'arrivait jamais (scikit-learn 1.9.1 verrouillé le 23/12/2026, 1.9.0 encore installé le 25)."""
    files = ["patrick/pyproject.toml", *([f"patrick/{WINDOWS_LOCK}"] if _lock_applies() else [])]
    return bool(git.out("diff", "--name-only", local, remote, "--", *files))


def _pip_install(project_dir: Path) -> tuple[int, str]:
    proc = runtime.run_hidden([runtime.console_python(), *pip_install_args(project_dir)], cwd=project_dir, timeout=1200)
    return proc.returncode, (proc.stdout + proc.stderr).strip()


MIGRATIONS_PATH = "patrick/patrick/tracking/migrations"     # seul endroit d'où une mise à jour change la base (`tracking/db.py`)
BACKUP_TIMEOUT_S = 900
# Débit de copie le plus lent mesuré sur la vraie base (71 Go en 4 227 s le 24/11 : ~17 Mo/s), avec une marge. Une base plus grosse que
# ce que ce débit copie dans `BACKUP_TIMEOUT_S` ne se sauvegarde pas pendant un lancement : la copie était tuée au bout de 15 min et
# laissait un `.part` de plusieurs dizaines de Go (26/11 et 30/11 : « la sauvegarde de la base a échoué (délai dépassé) »).
BACKUP_BYTES_PER_S = 15_000_000


def requires_python(pyproject_text: str) -> str | None:
    """`requires-python` d'un pyproject (texte), None s'il n'y en a pas."""
    m = re.search(r'^requires-python\s*=\s*"([^"]+)"', pyproject_text, re.MULTILINE)
    return m.group(1) if m else None


def python_mismatch(spec: str | None, version: tuple[int, int, int] | None = None) -> str | None:
    """A45 (200 idées, 2026-12-11) : message si l'interpréteur de ce PC ne satisfait pas `spec` (None s'il le satisfait, ou si on ne sait
    pas lire la contrainte : on ne bloque jamais une mise à jour sur un doute)."""
    if not spec:
        return None
    try:
        from packaging.specifiers import InvalidSpecifier, SpecifierSet
    except ImportError:
        return None
    try:
        allowed = SpecifierSet(spec)
    except InvalidSpecifier:
        return None
    major, minor, micro = version or tuple(sys.version_info[:3])
    current = f"{major}.{minor}.{micro}"
    if allowed.contains(current, prereleases=True):
        return None
    return (f"la nouvelle version demande Python {spec}, ce PC a Python {current} : installer un Python plus récent "
            "(python.org) puis relancer PATRICK")


def _schema_changes(git: _Git, local: str, remote: str) -> bool:
    """La mise à jour apporte-t-elle une migration de la base ? En cas de doute (git en échec), oui."""
    proc = git("diff", "--name-only", local, remote, "--", MIGRATIONS_PATH)
    return proc.returncode != 0 or bool(proc.stdout.strip())


def _recent_backup() -> str | None:
    """Ce qui dispense d'une nouvelle copie de la base (aucune base, sauvegarde de moins de 24 h), None s'il en faut une."""
    from patrick.tracking import backup as trackbackup
    from patrick.tracking import db as trackdb

    if not os.path.exists(trackdb.default_db_path()):
        return "pas de base à sauvegarder"
    age = trackbackup.latest_backup_age()
    if age is not None and age < timedelta(hours=trackbackup.RECENT_BACKUP_HOURS):
        hours = max(0, int(age.total_seconds() // 3600))
        return f"sauvegarde récente (il y a {hours} h) : pas de nouvelle copie"
    return None


def backup_blocker() -> str | None:
    """Pourquoi la sauvegarde préalable ne peut pas se faire maintenant ; None si elle est inutile ou possible. Consulté AVANT d'arrêter le
    serveur ou un entraînement : on n'interrompt rien pour une mise à jour qui sera reportée."""
    from patrick.tracking import db as trackdb

    if _recent_backup() is not None:
        return None
    if runtime.backup_running():
        # Le 30/11, la sauvegarde de rattrapage (13 h 30) tournait déjà : le lancement en a démarré une seconde, de la même base.
        return "une sauvegarde est déjà en cours ; la mise à jour se fera au prochain lancement"
    size = os.path.getsize(trackdb.default_db_path())
    if size > BACKUP_BYTES_PER_S * BACKUP_TIMEOUT_S:
        return (f"la base ({size / 1e9:.0f} Go) est trop grosse pour être copiée pendant le lancement ; la mise à jour se fera "
                f"après la prochaine sauvegarde (celle de la nuit, ou Réglages > Sauvegarder maintenant)")
    return None


def _backup_database(project_dir: Path) -> tuple[int, str]:
    done = _recent_backup()
    if done is not None:
        return 0, done
    blocker = backup_blocker()
    if blocker is not None:
        return 1, blocker
    proc = runtime.run_hidden(
        [runtime.console_python(), str(project_dir / "scripts" / "backup_db.py"), "--log-file",
         str(runtime.log_dir() / "backup.log")], cwd=project_dir, timeout=BACKUP_TIMEOUT_S)
    return proc.returncode, (proc.stdout + proc.stderr).strip()


def apply(*, repo: Path | None = None, progress: Progress | None = None,
          stop_server: Callable[[], object] | None = None,
          worker_running: Callable[[], bool] = runtime.worker_running,
          training_state: Callable[[], str] = training.state,
          backup: Callable[[Path], tuple[int, str]] = _backup_database,
          backup_blocked: Callable[[], str | None] = backup_blocker,
          pip_install: Callable[[Path], tuple[int, str]] = _pip_install,
          stop_worker: bool = False, stop: Callable[[], object] = training.stop,
          lock_wait_s: float = LOCK_WAIT_S) -> dict:
    """Met à jour si une nouvelle version existe. Renvoie `{"status", "message", "from", "to", "deps", "reason"}` avec `status`
    parmi `uptodate`, `updated`, `skipped`, `failed` ; `reason` dit un simple report (`training` : un run se calcule ; `postponed` : Python
    ou sauvegarde). Ne lève jamais.

    Une mise à jour déjà en cours (fermeture de la fenêtre juste avant, worker entre deux runs) est attendue, jamais doublée ; si elle s'est
    terminée après le démarrage de ce processus, le résultat est `updated` : il a encore l'ancien code en mémoire."""
    repo = repo or runtime.repo_root()
    say = progress or (lambda _text: None)
    options = {"worker_running": worker_running, "training_state": training_state, "stop_server": stop_server, "backup": backup,
               "backup_blocked": backup_blocked, "pip_install": pip_install, "stop_worker": stop_worker, "stop": stop}
    lock = runtime.data_dir() / LOCK_NAME
    for wait_s in (0.0, lock_wait_s):
        try:
            with interprocess_lock.file_lock(lock, timeout_s=wait_s):
                result = _remember_attempt(_apply(repo, say, **options))
            break
        except interprocess_lock.LockTimeout:
            say("Une mise à jour est déjà en cours…")
    else:
        return {"status": "skipped", "message": "Mise à jour reportée : une autre mise à jour est déjà en cours."}
    if result["status"] == "uptodate" and (done := _updated_since_start()):
        return {"status": "updated", "from": done["from"], "to": done["to"], "deps": False, "interrupted": False,
                "message": f"Mis à jour : {done['from'][:7]} -> {done['to'][:7]}"}
    return result


def _updated_since_start() -> dict | None:
    """La dernière mise à jour si elle s'est terminée après le démarrage de ce processus, qui a donc chargé l'ancien code."""
    import psutil

    last = load_state().get("last_update") or {}
    try:
        at = datetime.fromisoformat(last["at"]).timestamp()
    except (KeyError, TypeError, ValueError):
        return None
    return last if at >= int(psutil.Process().create_time()) else None


def _remember_attempt(result: dict) -> dict:
    """Note la version qui n'a pas pu être installée : `restart_wanted` ne la redemande pas après chaque run."""
    if result["status"] == "updated":
        _save_state(failed_to=None)
    elif result.get("to") and not result.get("reason"):          # `reason` : simple report, la même version passera plus tard
        _save_state(failed_to=result["to"])
    return result


def _install_components(project: Path, pip_install: Callable[[Path], tuple[int, str]], say: Progress) -> tuple[int, str]:
    say("Mise à jour des composants (quelques minutes)…")
    code, detail = pip_install(project)
    if code == 0:
        _save_state(deps_pending=None)
    return code, detail


def _apply(repo: Path, say: Progress, *, worker_running, training_state, stop_server, backup, backup_blocked, pip_install,
           stop_worker: bool, stop) -> dict:
    git, project = _Git(repo), repo / "patrick"
    info = check(repo)
    state = training.NONE
    if worker_running():
        state = training_state()
        if state == training.NONE:             # un worker vit mais on ne sait pas ce qu'il fait : prudence
            state = training.RUNNING
    if info["state"] == "uptodate":
        if load_state().get("deps_pending") and state != training.RUNNING:
            # PC éteint entre l'avance du code et l'installation des composants : elle est reprise, sinon la nouvelle version tournerait
            # avec les anciens composants sans que rien ne le dise.
            code, detail = _install_components(project, pip_install, say)
            if code != 0:
                return {"status": "failed", "message": f"Les composants de la dernière mise à jour n'ont pas pu être installés : {detail[-300:]}"}
        _save_state(checked_at=_now(), available=False)
        return {"status": "uptodate", "message": info["message"]}
    if info["state"] != "available":
        return {"status": "skipped", "message": info["message"]}
    local, remote = info["local"], info["remote"]
    # A45 : contrôlé AVANT tout changement, entraînement compris (avant : l'installation des composants échouait, puis retour en arrière).
    mismatch = python_mismatch(requires_python(git.out("show", f"{remote}:patrick/pyproject.toml")))
    if mismatch:
        return {"status": "skipped", "to": remote, "reason": "postponed", "message": f"Mise à jour reportée : {mismatch}."}
    if state == training.RUNNING and not stop_worker:
        return {"status": "skipped", "to": remote, "reason": "training", "message": "Mise à jour reportée : un entraînement est en cours."}
    # Seule une migration modifie la base : sans elle, la sauvegarde de nuit suffit, et une copie de 71 Go ne bloque plus le lancement.
    migration = _schema_changes(git, local, remote)
    blocker = backup_blocked() if migration else None
    if blocker:
        return {"status": "skipped", "to": remote, "reason": "postponed",
                "message": f"Mise à jour reportée (sauvegarde préalable de la base impossible) : {blocker}."}
    _hold_queue(os.getpid())                   # un serveur resté ouvert (mise à jour de nuit) relancerait un worker au milieu de l'installation
    try:
        return _install(git, project, say, local=local, remote=remote, state=state, migration=migration, worker_running=worker_running,
                        stop_server=stop_server, backup=backup, pip_install=pip_install, stop=stop)
    finally:
        end_handover()


def _install(git: _Git, project: Path, say: Progress, *, local: str, remote: str, state: str, migration: bool, worker_running, stop_server,
             backup, pip_install, stop) -> dict:
    """Arrête ce qui tourne, avance le code de `local` à `remote`, installe les composants."""
    # Le serveur d'abord : tant qu'il tourne, il relance un worker dès qu'un autre disparaît.
    if stop_server:
        stop_server()
    interrupted = False
    if state != training.NONE:
        say("Arrêt de l'entraînement en cours (il reprendra où il en était)…" if state == training.RUNNING else "Mise à jour de PATRICK…")
        stop()
        if worker_running():
            return {"status": "skipped", "to": remote, "interrupted": True,
                    "message": "Mise à jour reportée : l'entraînement en cours n'a pas pu être arrêté."}
        interrupted = True
    say("Mise à jour de PATRICK…")
    outcome = {"to": remote, "interrupted": interrupted}
    if migration:
        code, detail = backup(project)
        if code != 0:
            return {"status": "skipped", **outcome, "message": f"Mise à jour reportée (sauvegarde préalable de la base impossible) : {detail}."}
    deps = _components_changed(git, local, remote)
    if deps:
        _save_state(deps_pending=remote)
    merged = git("merge", "--ff-only", f"origin/{RELEASE_REF}", timeout=60)
    if merged.returncode != 0:
        _save_state(deps_pending=None)
        return {"status": "failed", **outcome, "message": f"Mise à jour annulée : {(merged.stderr or merged.stdout).strip()}"}
    if deps:
        code, detail = _install_components(project, pip_install, say)
        if code != 0:
            git("reset", "--hard", local, timeout=60)
            _save_state(deps_pending=None)
            return {"status": "failed", **outcome, "from": local, "message": "La mise à jour des composants a échoué : "
                                                                             f"PATRICK reste sur la version précédente. {detail[-300:]}"}
    _save_state(checked_at=_now(), available=False, last_update={"at": _now(), "from": local, "to": remote})
    return {"status": "updated", **outcome, "from": local, "deps": deps,
            "message": f"Mis à jour : {local[:7]} -> {remote[:7]}" + (" (composants réinstallés)" if deps else "")
                       + (" ; l'entraînement interrompu reprend où il en était, avec la nouvelle version" if interrupted else "")}


# --- redémarrage automatique ---------------------------------------------------------------------------------------

def installed_commit(repo: Path | None = None) -> str:
    """Version présente sur le disque ; chaîne vide sans git."""
    return _Git(repo or runtime.repo_root()).out("rev-parse", "HEAD")


def auto_enabled() -> bool:
    """Redémarrages automatiques permis ? Jamais sur une installation isolée (aperçu, tests : base ou réglages à part), qui partage le code
    mais pas les données : elle mettrait à jour et relancerait la vraie. `PATRICK_AUTO_UPDATE` force l'un ou l'autre."""
    flag = os.environ.get(AUTO_ENV)
    if flag == "0" or (flag is None and runtime.is_isolated_install()):
        return False
    return prefs.get_bool(prefs.KEY_AUTO_UPDATE)


def auto_blocker() -> str | None:
    """Travail d'arrière-plan qu'une mise à jour automatique laisse finir (elle attend la vérification suivante)."""
    if runtime.nightly_running():
        return "la tâche de nuit tourne"
    if runtime.backup_running():
        return "une sauvegarde tourne"
    if runtime.sync_running():
        return "une synchronisation tourne"
    return None


def restart_wanted(since: str, repo: Path | None = None) -> dict | None:
    """Faut-il redémarrer pour passer à la bonne version ? `since` : version chargée par le processus qui pose la question.

    Deux cas : une version validée attend sur GitHub et peut être installée tout de suite ; ou elle est déjà sur le disque, installée pendant
    que PATRICK tournait (mise à jour de nuit, `git pull`), et ce processus travaille encore avec l'ancien code."""
    repo = repo or runtime.repo_root()
    git = _Git(repo)
    info = check(repo)
    if info["state"] == "available":
        remote = info["remote"]
        if (load_state().get("failed_to") == remote
                or python_mismatch(requires_python(git.out("show", f"{remote}:patrick/pyproject.toml")))
                or (_schema_changes(git, info["local"], remote) and backup_blocker())):
            return None
        return {"to": remote, "message": info["message"]}
    newer_on_disk = info["state"] == "uptodate" and not info.get("ahead") and since and info["local"] != since
    if newer_on_disk and git.out("diff", "--name-only", since, info["local"], "--", "patrick/patrick", "patrick/pyproject.toml"):
        return {"to": info["local"], "message": "une nouvelle version est déjà installée"}
    return None


class RestartWatch:
    """Pour un processus qui dure (serveur, worker) : faut-il redémarrer ? Interroge GitHub au plus toutes les `every_s` secondes et garde
    la réponse entre-temps. Ne lève jamais."""

    def __init__(self, every_s: float = WATCH_EVERY_S, repo: Path | None = None) -> None:
        self.every_s, self.repo = every_s, repo
        self.since = installed_commit(repo) if auto_enabled() else ""
        self._checked: float | None = None
        self.found: dict | None = None

    def due(self) -> dict | None:
        if not self.since or not auto_enabled():
            return None
        now = time.monotonic()
        if self._checked is None or now - self._checked >= self.every_s:
            self._checked = now
            try:
                self.found = restart_wanted(self.since, self.repo)
            except (OSError, ValueError):
                self.found = None
        return self.found
