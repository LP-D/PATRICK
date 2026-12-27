"""`patrick doctor` : l'état de l'installation en une sortie (IM21). Lecture seule : ni migration, ni téléchargement, ni réglage changé.

Les clés sont annoncées « présente » ou « absente », jamais leur valeur, leur longueur ni un extrait. Un contrôle en panne n'en masque aucun
autre, et son message ne reprend que le type de l'erreur : le texte d'une exception peut contenir une adresse avec sa clé.
"""
from __future__ import annotations

import os
import platform
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from importlib import metadata
from pathlib import Path

from patrick.core import paths

OK, INFO, WARNING, ERROR = "ok", "info", "warning", "error"
MARKS = {OK: "[ok]", INFO: "[--]", WARNING: "[!]", ERROR: "[X]"}
LOW_DISK_GB, NO_DISK_GB = 50, 15          # mêmes seuils que la page Santé
OLD_BACKUP_DAYS = 3
STALE_MAIN = 20                            # au-delà, le code lu n'est plus celui dont on parle
KEYS = (("FRED_API_KEY", "séries macro par l'API de la Fed de Saint-Louis ; sans elle, lecture publique plus lente et données révisées"),
        ("PATRICK_BACKUP_PASSPHRASE", "copie hors site chiffrée"),
        ("PATRICK_SYNC_PASSPHRASE", "patrimoine chiffré sur le partage entre PC"),
        ("AMPLITUDE_API_KEY", "mesure d'usage, facultative"),
        ("ANTHROPIC_API_KEY", "questions sur un run, facultatif et payant"))
EXTRAS = {"web": "interface", "deep": "réseaux de neurones", "rl": "apprentissage par renforcement", "imports": "anciens classeurs", "backup": "chiffrement"}
_NAME = re.compile(r"[A-Za-z0-9._-]+")


def _item(status: str, label: str, detail: str = "") -> dict:
    return {"status": status, "label": label, "detail": detail}


def _canonical(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _project_dir() -> Path:
    return Path(__file__).resolve().parents[2]


def python_items() -> list[dict]:
    version = platform.python_version()
    good = sys.version_info >= (3, 11)
    return [_item(OK if good else ERROR, f"Python {version}", sys.executable if good else "PATRICK demande Python 3.11 ou plus récent"),
            _item(INFO, "Code", str(_project_dir()))]


def _declared() -> tuple[list[str], dict[str, list[str]]]:
    """Dépendances de `pyproject.toml` : obligatoires, puis par option."""
    import tomllib

    project = tomllib.loads((_project_dir() / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    names = lambda reqs: [_NAME.match(r).group() for r in reqs]
    return names(project["dependencies"]), {k: names(v) for k, v in project["optional-dependencies"].items()}


def _version(name: str) -> str | None:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def _locked() -> dict[str, str]:
    """Versions figées de l'installation Windows ; vide si le fichier manque ou ne vaut pas pour cette version de Python."""
    path = _project_dir() / "constraints-windows-py312.txt"
    if os.name != "nt" or sys.version_info[:2] != (3, 12) or not path.is_file():
        return {}
    pinned = re.findall(r"^([A-Za-z0-9._-]+)==(\S+)", path.read_text(encoding="utf-8"), flags=re.MULTILINE)
    return {_canonical(n): v for n, v in pinned}


def dependency_items() -> list[dict]:
    required, extras = _declared()
    missing = [n for n in required if _version(n) is None]
    out = [_item(ERROR if missing else OK, f"{len(required) - len(missing)} dépendances obligatoires sur {len(required)}",
                 "manquantes : " + ", ".join(missing) if missing else "")]
    for key, use in EXTRAS.items():
        absent = [n for n in extras.get(key, []) if _version(n) is None]
        out.append(_item(INFO if absent else OK, f"Option {key} ({use})", "non installé : " + ", ".join(absent) if absent else ""))
    locked = _locked()
    if os.name == "nt" and not locked:
        out.append(_item(INFO, "Versions non comparées au verrou", f"il vaut pour Python 3.12, ce PC est en {platform.python_version()}"))
    different = [f"{name} {have} (prévu {want})" for name, want in locked.items() if (have := _version(name)) is not None and have != want]
    if different:
        more = f" et {len(different) - 6} autre(s)" if len(different) > 6 else ""
        out.append(_item(WARNING, f"{len(different)} version(s) différente(s) du verrou", ", ".join(different[:6]) + more))
    return out


def key_items() -> list[dict]:
    return [_item(OK if os.environ.get(name, "").strip() else INFO, f"{name} : {'présente' if os.environ.get(name, '').strip() else 'absente'}", use)
            for name, use in KEYS]


def disk_items() -> list[dict]:
    problem = paths.data_root_problem()
    if problem:
        return [_item(ERROR, "Disque de données introuvable", problem)]
    out, seen = [], set()
    for label, folder in (("Base et journaux", paths.home_dir()), ("Données", paths.data_root()), ("Cache des variables", paths.feature_cache_dir())):
        existing = next((p for p in (folder, *folder.parents) if p.exists()), None)
        if existing is None:
            out.append(_item(ERROR, label, f"{folder} : disque absent"))
            continue
        volume = os.stat(existing).st_dev
        free = shutil.disk_usage(existing).free / 1e9
        status = OK if free >= LOW_DISK_GB else (WARNING if free >= NO_DISK_GB else ERROR)
        out.append(_item(INFO if volume in seen else status, label, f"{folder}, {free:.0f} Go libres" + (" (même disque)" if volume in seen else "")))
        seen.add(volume)
    return out


def task_items(run=None) -> list[dict]:
    if os.name != "nt" and run is None:
        return [_item(INFO, "Tâches planifiées", "propres à Windows")]
    from patrick.tracking import health

    tasks = health.scheduled_tasks(run)
    if not tasks:
        return [_item(WARNING, "Aucune tâche PATRICK trouvée", "ni nuit, ni synchronisation automatiques")]
    return [_item(OK if t["last_result"] in health.TASK_OK_CODES else WARNING, t["name"],
                  f"{t['status']}, dernière fois {t['last_run']} (code {t['last_result']}), prochaine {t['next_run']}") for t in tasks]


def database_items() -> list[dict]:
    from patrick.tracking import backup
    from patrick.tracking import db as trackdb

    path = Path(paths.db_path())
    if not path.is_file():
        return [_item(INFO, "Base", f"{path} n'existe pas encore : elle sera créée au premier lancement")]
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)
    try:
        version = conn.execute("SELECT COALESCE(MAX(version), 0) FROM schema_version").fetchone()[0]
        champions = conn.execute("SELECT COUNT(*) FROM champion").fetchone()[0]
        busy = conn.execute("SELECT COUNT(*) FROM job WHERE status = 'running'").fetchone()[0]
    finally:
        conn.close()
    expected = trackdb._latest_migration_version()
    out = [_item(OK, "Base", f"{path}, {path.stat().st_size / 1e9:.1f} Go, {champions} modèle(s) en titre, {busy} run(s) en cours")]
    if version < expected:
        out.append(_item(INFO, f"Schéma {version}, le code en est à {expected}", "mise à niveau automatique au prochain lancement"))
    elif version > expected:
        out.append(_item(ERROR, f"Schéma {version}, plus récent que le code ({expected})", "mettre PATRICK à jour avant de l'utiliser"))
    else:
        out.append(_item(OK, f"Schéma {version}, à jour"))
    age = backup.latest_backup_age()
    out.append(_item(WARNING, "Aucune sauvegarde complète trouvée") if age is None else
               _item(OK if age.days < OLD_BACKUP_DAYS else WARNING, f"Dernière sauvegarde complète il y a {age.days} jour(s)"))
    return out


def launch_items() -> list[dict]:
    """Durée des dernières ouvertures de l'application, étape par étape, et comparaison avec la version précédente (RA34)."""
    from patrick.desktop import launcher

    history = launcher.launch_history()
    if not history:
        return [_item(INFO, "Aucune ouverture mesurée", "la mesure commence à la prochaine ouverture par l'icône")]
    last = history[-1]
    out = [_item(INFO, f"Dernière ouverture, version {last['version']}", launcher.launch_text(last["steps"]))]
    comparison = launcher.compare_launches(history)
    if comparison is None:
        out.append(_item(INFO, "Pas encore de version précédente à comparer"))
        return out
    both = [k for k in launcher.LAUNCH_STEPS if k in comparison["now"] and k in comparison["before"]]
    detail = ", ".join(f"{launcher.LAUNCH_STEPS[k]} {comparison['before'][k]:.1f} à {comparison['now'][k]:.1f} s" for k in both)
    if not comparison["enough"]:
        detail += f" ; pas assez d'ouvertures pour juger ({launcher.COMPARE_MIN} par version)"
    out.append(_item(WARNING if comparison["slower"] else OK if comparison["enough"] else INFO, f"Médianes, version {comparison['previous']} à {comparison['current']}", detail))
    return out


def _git(*args: str) -> str | None:
    """Sortie d'une commande Git de lecture sur le dossier du code ; None si elle échoue ou si Git manque."""
    try:
        done = subprocess.run(["git", "-C", str(_project_dir()), *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=15, check=False, env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"})
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def _main_folder() -> str | None:
    """La copie de travail où `main` est ouvert, s'il y en a une."""
    for block in (_git("worktree", "list", "--porcelain") or "").split("\n\n"):
        lines = block.splitlines()
        if "branch refs/heads/main" in lines:
            return lines[0].removeprefix("worktree ")
    return None


def repository_items() -> list[dict]:
    """`main` local et code ouvert, comparés au dernier `origin/main` reçu (EF7) : une session peut raisonner sur du vieux code. Sans réseau."""
    if _git("rev-parse", "--verify", "-q", "origin/main") is None:
        return [_item(INFO, "Dépôt Git", "pas de copie d'origin/main ici : rien à comparer")]
    received = _git("rev-parse", "--path-format=absolute", "--git-common-dir")
    fetch = max((p.stat().st_mtime for p in (Path(received or "") / "FETCH_HEAD", Path(_git("rev-parse", "--absolute-git-dir") or "") / "FETCH_HEAD")
                 if p.is_file()), default=None)
    seen = "" if fetch is None else f", d'après le dernier `git fetch` (il y a {(time.time() - fetch) / 86400:.0f} jour(s))"
    out = []
    behind = _git("rev-list", "--count", "main..origin/main")
    if behind is None:
        out.append(_item(INFO, "Pas de branche main locale"))
    elif int(behind) == 0:
        out.append(_item(OK, "main local à jour", seen.removeprefix(", ")))
    else:
        folder = _main_folder()
        fix = f'git -C "{folder}" pull --ff-only' if folder else "git fetch origin main:main"
        out.append(_item(WARNING if int(behind) >= STALE_MAIN else INFO, f"main local en retard de {behind} commit(s) sur origin/main",
                         f"la référence est origin/main{seen} ; pour l'avancer : {fix}"))
    here = _git("rev-list", "--count", "HEAD..origin/main")
    if here is not None and int(here) >= STALE_MAIN:
        out.append(_item(WARNING, f"Le code ouvert ici est en retard de {here} commit(s) sur origin/main", str(_project_dir())))
    return out


SECTIONS = (("Python", python_items), ("Dépôt", repository_items), ("Dépendances", dependency_items), ("Clés et phrases secrètes", key_items), ("Disques", disk_items),
            ("Tâches Windows", task_items), ("Démarrage", launch_items), ("Base", database_items))


def report(sections=SECTIONS) -> list[tuple[str, list[dict]]]:
    out = []
    for title, read in sections:
        try:
            items = read()
        except Exception as exc:  # noqa: BLE001 -- un contrôle en panne ne masque jamais les autres
            items = [_item(WARNING, "Contrôle impossible", type(exc).__name__)]
        out.append((title, items))
    return out


def worst(found: list[tuple[str, list[dict]]]) -> str:
    states = {i["status"] for _, items in found for i in items}
    return next((level for level in (ERROR, WARNING) if level in states), OK)


def lines(found: list[tuple[str, list[dict]]]) -> list[str]:
    text = []
    for title, items in found:
        text.append(title)
        text += [f"  {MARKS[i['status']]:<4} {i['label']}" + (f" : {i['detail']}" if i["detail"] else "") for i in items]
    n = {level: sum(i["status"] == level for _, items in found for i in items) for level in (ERROR, WARNING)}
    text.append("Rien à signaler." if not any(n.values()) else f"À corriger : {n[ERROR]}. À surveiller : {n[WARNING]}.")
    return text
