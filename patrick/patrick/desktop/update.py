"""Mise à jour de la version installée depuis GitHub, avec sauvegarde de la base avant une migration (une mise à jour sans
migration ne touche pas la base : la sauvegarde de nuit suffit) et retour en arrière si l'installation des composants échoue.

On suit la branche `stable`, que la CI avance sur un commit de `main` seulement quand toutes ses vérifications sont vertes
(`.github/workflows/tests.yml`, job `promote`) : un `main` cassé ne casse plus l'application des deux PC (audit externe du
2026-10-19). Tant qu'aucune version n'est validée (`stable` absente), rien n'est installé.

Règles de sécurité : on ne touche qu'à un dépôt PROPRE (aucune modification locale suivie) qui est sur `main`
et dont la version locale est un ancêtre de `origin/stable` (avance rapide uniquement, jamais de fusion ni
d'écrasement); on ne met pas à jour le code SOUS un entraînement en cours.

Mise à jour pendant un entraînement (demande du 25/11), deux façons, sans jamais mélanger deux versions dans le même processus :

- « à la fin du run en cours » (`request_after_run`) : une demande est posée ; le worker la lit entre deux jobs, s'arrête proprement et
  lance l'assistant de relance (`patrick.desktop relaunch --update --wait-pid`), qui attend sa fin, met à jour et relance le serveur ;
  le serveur relance un worker si la file n'est pas vide. Le run en cours finit entièrement sur l'ancienne version.
- « maintenant » (`apply(stop_worker=True)`) : le worker est arrêté, la mise à jour passe, le serveur relancé remet le job interrompu en
  file et un nouveau worker le reprend où il en était (reprise au niveau du scan, A14 : les ajustements déjà faits ne sont pas refaits).
  La fin de ce run tourne sur la nouvelle version ; son journal le dit.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

from patrick.desktop import runtime

BRANCH = "main"            # branche locale qui doit être extraite
RELEASE_REF = "stable"     # branche distante suivie : le dernier commit dont la CI est verte
STATE_NAME = "update_state.json"
PENDING_NAME = "update_pending.json"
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
    """Lancé par le worker qui s'arrête pour une mise à jour demandée : l'assistant attend sa fin, met à jour, relance le serveur."""
    runtime.spawn_detached([runtime.console_python(), "-m", "patrick.desktop", "relaunch", "--update", "--wait-pid", str(worker_pid)],
                           cwd=runtime.project_dir(), log=runtime.log_dir() / "relaunch.log")


def stop_workers(wait_s: float = 30.0) -> int:
    """Arrête les processus `patrick.cli worker` (mise à jour « maintenant ») ; le job interrompu sera repris au démarrage suivant."""
    import contextlib

    import psutil

    # `runtime.kill_process_tree` épargne exprès les workers (un run survit à la fermeture du serveur) : ici on les vise, eux et leurs
    # processus de calcul.
    victims, n_workers = [], 0
    for proc in psutil.process_iter(["cmdline"]):
        if runtime.is_worker_cmdline(proc.info.get("cmdline")):
            with contextlib.suppress(psutil.NoSuchProcess):
                victims.extend([*proc.children(recursive=True), proc])
                n_workers += 1
    for p in victims:
        with contextlib.suppress(psutil.NoSuchProcess, psutil.AccessDenied):
            p.terminate()
    _, alive = psutil.wait_procs(victims, timeout=wait_s)
    for p in alive:
        with contextlib.suppress(psutil.NoSuchProcess, psutil.AccessDenied):
            p.kill()
    return n_workers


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


def check(repo: Path | None = None, *, fetch: bool = True) -> dict:
    """Y a-t-il une nouvelle version ? `{"state", "message", "behind", "news", ...}` avec `state` parmi :
    `uptodate`, `available`, `unavailable` (pas de git / hors ligne), `skipped` (dépôt de développement)."""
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
        return {"state": "uptodate", "message": "PATRICK est à jour.", "behind": 0, "local": local, "remote": remote,
                "branch": branch}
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


def pip_install_args(project_dir: Path, version: tuple[int, ...] | None = None, platform: str | None = None) -> list[str]:
    """Arguments de `pip install` du projet : `-c` le verrou Windows quand il existe et vaut pour cet interpréteur."""
    args = ["-m", "pip", "install", "-q", "-e", ".[web]"]
    version = tuple(version or sys.version_info[:2])
    platform = platform or sys.platform
    if platform == "win32" and version[:2] == WINDOWS_LOCK_PYTHON and (project_dir / WINDOWS_LOCK).exists():
        args += ["-c", WINDOWS_LOCK]
    return args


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


def _backup_database(project_dir: Path) -> tuple[int, str]:
    from patrick.tracking import backup as trackbackup
    from patrick.tracking import db as trackdb

    db_path = trackdb.default_db_path()
    if not os.path.exists(db_path):
        return 0, "pas de base à sauvegarder"
    age = trackbackup.latest_backup_age()
    if age is not None and age < timedelta(hours=trackbackup.RECENT_BACKUP_HOURS):
        hours = max(0, int(age.total_seconds() // 3600))
        return 0, f"sauvegarde récente (il y a {hours} h) : pas de nouvelle copie"
    if runtime.backup_running():
        # Le 30/11, la sauvegarde de rattrapage (13 h 30) tournait déjà : le lancement en a démarré une seconde, de la même base.
        return 1, "une sauvegarde est déjà en cours ; la mise à jour se fera au prochain lancement"
    size = os.path.getsize(db_path)
    if size > BACKUP_BYTES_PER_S * BACKUP_TIMEOUT_S:
        return 1, (f"la base ({size / 1e9:.0f} Go) est trop grosse pour être copiée pendant le lancement ; la mise à jour se fera "
                   f"après la prochaine sauvegarde (celle de la nuit, ou Réglages > Sauvegarder maintenant)")
    proc = runtime.run_hidden(
        [runtime.console_python(), str(project_dir / "scripts" / "backup_db.py"), "--log-file",
         str(runtime.log_dir() / "backup.log")], cwd=project_dir, timeout=BACKUP_TIMEOUT_S)
    return proc.returncode, (proc.stdout + proc.stderr).strip()


def apply(*, repo: Path | None = None, progress: Progress | None = None,
          stop_server: Callable[[], object] | None = None,
          worker_running: Callable[[], bool] = runtime.worker_running,
          backup: Callable[[Path], tuple[int, str]] = _backup_database,
          pip_install: Callable[[Path], tuple[int, str]] = _pip_install,
          stop_worker: bool = False, stop: Callable[[], int] | None = None) -> dict:
    """Met à jour si une nouvelle version existe. Renvoie `{"status", "message", "from", "to", "deps"}` avec `status`
    parmi `uptodate`, `updated`, `skipped`, `failed`. Ne lève jamais."""
    repo = repo or runtime.repo_root()
    say = progress or (lambda _text: None)
    info = check(repo)
    if info["state"] == "uptodate":
        _save_state(checked_at=_now(), available=False)
        return {"status": "uptodate", "message": info["message"]}
    if info["state"] != "available":
        return {"status": "skipped", "message": info["message"]}
    # A45 : contrôlé AVANT tout changement, entraînement compris (avant : l'installation des composants échouait, puis retour en arrière).
    mismatch = python_mismatch(requires_python(_Git(repo).out("show", f"{info['remote']}:patrick/pyproject.toml")))
    if mismatch:
        return {"status": "skipped", "message": f"Mise à jour reportée : {mismatch}."}
    interrupted = False
    if worker_running():
        if not stop_worker:
            return {"status": "skipped", "message": "Mise à jour reportée : un entraînement est en cours."}
        say("Arrêt de l'entraînement en cours (il reprendra où il en était)…")
        (stop or stop_workers)()
        if worker_running():
            return {"status": "skipped", "message": "Mise à jour reportée : l'entraînement en cours n'a pas pu être arrêté."}
        interrupted = True

    git, project = _Git(repo), repo / "patrick"
    local, remote = info["local"], info["remote"]
    say("Mise à jour de PATRICK…")
    if stop_server:
        stop_server()
    # Seule une migration modifie la base : sans elle, la sauvegarde de nuit suffit, et une copie de 71 Go ne bloque plus le lancement.
    if _schema_changes(git, local, remote):
        code, detail = backup(project)
        if code != 0:
            return {"status": "skipped", "message": f"Mise à jour reportée (sauvegarde préalable de la base impossible) : {detail}."}
    merged = git("merge", "--ff-only", f"origin/{RELEASE_REF}", timeout=60)
    if merged.returncode != 0:
        return {"status": "failed", "message": f"Mise à jour annulée : {(merged.stderr or merged.stdout).strip()}"}
    deps = bool(git.out("diff", "--name-only", local, remote, "--", "patrick/pyproject.toml"))
    if deps:
        say("Mise à jour des composants (quelques minutes)…")
        code, detail = pip_install(project)
        if code != 0:
            git("reset", "--hard", local, timeout=60)
            return {"status": "failed", "from": local, "message": "La mise à jour des composants a échoué : "
                                                                   f"PATRICK reste sur la version précédente. {detail[-300:]}"}
    _save_state(checked_at=_now(), available=False, last_update={"at": _now(), "from": local, "to": remote})
    return {"status": "updated", "from": local, "to": remote, "deps": deps, "interrupted": interrupted,
            "message": f"Mis à jour : {local[:7]} -> {remote[:7]}" + (" (composants réinstallés)" if deps else "")
                       + (" ; l'entraînement interrompu reprend où il en était, avec la nouvelle version" if interrupted else "")}
