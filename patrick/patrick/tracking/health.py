"""Santé de la plateforme en une page (`/sante`) : ce qui doit tourner tout seul tourne-t-il ?

Chaque contrôle rend `{"key", "status", "value", "detail"}` avec `status` parmi `ok`, `warning`, `error`, `unknown`. Lecture seule ; un
contrôle en panne devient `unknown`, il n'empêche jamais les autres de s'afficher. Les libellés sont dans `webapp/i18n/health.py`
(`hl_<key>`), les valeurs sont des faits bruts (dates, nombres) mis en forme par le gabarit.
"""
from __future__ import annotations

import csv
import io
import shutil
import sqlite3
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

from patrick.config.targets import is_withdrawn_target
from patrick.core import paths
from patrick.tracking import backup, live_rows, pooled_signal, relaunch_stats, usage
from patrick.tracking import jobs as jobs_db

TASK_PREFIX = "Patrick"                 # tâches planifiées installées par `scripts/schtasks_*.ps1` et par l'installeur
BACKUP_WARN_HOURS, BACKUP_ERROR_HOURS = 36, 96
SIGNAL_WARN_HOURS, SIGNAL_ERROR_HOURS = 48, 120
POOLED_WARN_DAYS = 10
DRIFT_WARN_SHARE = 0.25
LOST_MODELS_ERROR_SHARE = 0.01          # part des champions sans fichier de modèle au-delà de laquelle c'est « à corriger »
FREE_WARN_GB, FREE_ERROR_GB = 50, 15
HEARTBEAT_WARN_MINUTES = 15


def _check(key: str, status: str, value=None, detail=None) -> dict:
    return {"key": key, "status": status, "value": value, "detail": detail}


def _hours_since(stamp: str | None, now: datetime) -> float | None:
    if not stamp:
        return None
    try:
        when = datetime.fromisoformat(str(stamp).replace(" ", "T"))
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return (now - when).total_seconds() / 3600.0


def _graded(hours: float | None, warn: float, error: float) -> str:
    if hours is None:
        return "error"
    return "ok" if hours < warn else ("warning" if hours < error else "error")


def _schtasks(run, *options: str) -> list[list[str]]:
    run = run or subprocess.run              # lu à l'appel : une valeur par défaut figerait la fonction du moment de l'import
    done = run(["schtasks", "/Query", "/FO", "CSV", "/NH", *options], capture_output=True, timeout=20, check=False)
    raw = done.stdout or b""
    text = raw if isinstance(raw, str) else raw.decode("cp850", errors="replace")      # page de codes de la console Windows
    return list(csv.reader(io.StringIO(text)))


# Les tâches que PATRICK installe (`scripts/schtasks_*.ps1`, installeur) : interrogées par leur nom, 0,1 s chacune.
KNOWN_TASKS = ("Patrick-Nightly", "PATRICK-Sync", "Patrick-NewsRefresh", "Patrick-Worker", "Patrick-DailyPredict", "Patrick-DailyDBBackup")
TASK_PATHS_TTL_SECONDS = 600.0
_task_paths: tuple[float, list[str]] | None = None
_discovery: threading.Thread | None = None


def _listed_task_paths(run) -> list[str]:
    names = (row[0].strip() for row in _schtasks(run) if row)
    return list(dict.fromkeys(n for n in names if n.lstrip("\\").lower().startswith(TASK_PREFIX.lower())))


def _discover() -> None:
    global _task_paths
    try:
        found = _listed_task_paths(None)
    except (OSError, subprocess.SubprocessError):
        found = [] if _task_paths is None else _task_paths[1]
    _task_paths = (time.monotonic(), found)


def _platform_task_paths(run) -> list[str]:
    """Chemins des tâches de la plateforme (`\\Patrick-Nightly`...). Lister les 304 tâches de Windows prend de 1 à plus de 40 s selon la charge
    (22/12/2026), presque tout le temps de `/sante` : les tâches connues sont demandées par leur nom, la liste (une tâche ajoutée à la main) est
    relue en arrière-plan toutes les dix minutes et complète l'affichage suivant."""
    global _discovery
    if run is not None:
        return _listed_task_paths(run)
    known = _task_paths
    if (known is None or time.monotonic() - known[0] >= TASK_PATHS_TTL_SECONDS) and (_discovery is None or not _discovery.is_alive()):
        _discovery = threading.Thread(target=_discover, name="health-tasks", daemon=True)
        _discovery.start()
    paths = {name.lower(): f"\\{name}" for name in KNOWN_TASKS}
    for path in known[1] if known else []:
        paths.setdefault(path.lstrip("\\").lower(), path)
    return list(paths.values())


def scheduled_tasks(run=None) -> list[dict]:
    """Tâches planifiées Windows dont le nom commence par `TASK_PREFIX` : `[{name, status, last_run, last_result, next_run}]`.
    `[]` hors de Windows ou si `schtasks` ne répond pas. Les colonnes sont lues par position (leurs titres sont traduits par Windows)."""
    try:
        rows = [row for path in _platform_task_paths(run) for row in _schtasks(run, "/V", "/TN", path)]
    except (OSError, subprocess.SubprocessError):
        return []
    out = []
    for row in rows:
        if len(row) < 8:
            continue
        name = row[1].strip().lstrip("\\")
        if name.lower().startswith(TASK_PREFIX.lower()):
            out.append({"name": name, "next_run": row[2].strip(), "status": row[3].strip(), "last_run": row[5].strip(),
                        "last_result": row[6].strip()})
    return out


TASK_OK_CODES = ("0", "267009", "267011")     # 0 = réussi ; 267009 = en cours ; 267011 = jamais lancée


def _is_recurring(task: dict) -> bool:
    """Une tâche a une prochaine exécution prévue (une date) : une tâche sans prochaine exécution (« N/A » : lancée une fois, désactivée)
    n'est pas suivie. Le 01/12/2026, deux tâches de diagnostic d'août (`PATRICK_EVZ_instrumented`, code 1, jamais reprogrammées) tenaient le
    contrôle « à surveiller » à elles seules."""
    return any(ch.isdigit() for ch in task.get("next_run") or "")


def _tasks(run) -> dict:
    tasks = scheduled_tasks(run)
    if not tasks:
        return _check("tasks", "unknown", 0, [])
    for t in tasks:
        t["followed"] = _is_recurring(t)
    failed = [t for t in tasks if t["followed"] and t["last_result"] not in TASK_OK_CODES]
    return _check("tasks", "warning" if failed else "ok", len(tasks), tasks)


def _backup(now: datetime) -> dict:
    age = backup.latest_backup_age(now=now.astimezone().replace(tzinfo=None))      # les noms de fichiers portent l'heure locale
    hours = age.total_seconds() / 3600.0 if age is not None else None
    return _check("backup", _graded(hours, BACKUP_WARN_HOURS, BACKUP_ERROR_HOURS), None if hours is None else round(hours, 1))


def _followed_champions(conn: sqlite3.Connection) -> list[tuple[int, str, int]]:
    """`(essai, cible, horizon)` des champions SUIVIS : ceux dont la cible n'est pas une série macro."""
    return [(int(t), target, int(h)) for t, target, h in conn.execute("SELECT trial_id, target, horizon FROM champion")
            if not is_withdrawn_target(target)]


def _signals(conn: sqlite3.Connection, now: datetime) -> dict:
    followed = _followed_champions(conn)
    if not followed:
        return _check("signals", "unknown", None, 0)
    latest = max(live_rows.latest_ts(conn, [t for t, _, _ in followed]).values(), default=None)
    hours = _hours_since(latest, now)
    # un signal porte la date de sa séance (minuit) : 48 h couvrent un week-end court sans alarme
    return _check("signals", _graded(hours, SIGNAL_WARN_HOURS + 48, SIGNAL_ERROR_HOURS + 48), str(latest)[:10] if latest else None, len(followed))


def _champion_models(conn: sqlite3.Connection) -> dict:
    """Champions suivis dont le fichier de modèle n'est pas sur ce PC : ils ne prédisent plus, et la passe les saute sans les compter en échec
    (`refresh.find_predictable_candidates`). 432 sur 5 601 le 22/12/2026, que rien ne montrait. `waiting` : champions d'un autre PC dont le run
    est ici sans son modèle ; ils attendent, et rien d'autre que `patrick champions restore-models` n'ira le chercher."""
    if problem := paths.data_root_problem():                 # disque des données débranché : aucun fichier n'est perdu
        return _check("champion_models", "unknown", None, problem)
    rows = [(target, h, path) for target, h, path in conn.execute(
        "SELECT c.target, c.horizon, t.artifact_path FROM champion c LEFT JOIN trial t USING (trial_id) ORDER BY c.target, c.horizon")
        if not is_withdrawn_target(target)]
    if not rows:
        return _check("champion_models", "unknown", None, 0)
    roots = usage.artifact_roots()
    with ThreadPoolExecutor(max_workers=8) as pool:          # des milliers de petites questions au disque, qui passe son temps à attendre
        found = list(pool.map(lambda row: usage.find_model(row[2], roots), rows, chunksize=100))
    lost = [{"series": target, "horizon": int(h)} for (target, h, _path), file in zip(rows, found, strict=True) if file is None]
    waiting = sum(usage.find_model(path, roots) is None for (path,) in conn.execute(
        "SELECT t.artifact_path FROM sync_champion_pending p JOIN trial t ON t.run_id = p.run_id AND t.is_best = 1"))
    status = "ok" if not lost and not waiting else ("error" if len(lost) >= LOST_MODELS_ERROR_SHARE * len(rows) else "warning")
    return _check("champion_models", status, len(lost), {"total": len(rows), "examples": lost[:5], "waiting": waiting})


def _live_failures(conn: sqlite3.Connection) -> dict:
    # les notes des modèles supprimés depuis (champion remplacé pendant la passe) ne comptent plus : 46 des 55 « échecs » du 01/12/2026
    n = relaunch_stats.recent_failure_count(conn)
    lost = relaunch_stats.lost_series(conn)
    return _check("live_failures", "ok" if not n else ("error" if lost else "warning"), int(n), lost[:5])


def _job_errors(conn: sqlite3.Connection) -> dict:
    n = conn.execute("SELECT COUNT(*) FROM job WHERE status = 'error' AND finished_at >= datetime('now', '-7 days') "
                     "AND COALESCE(error, '') NOT LIKE 'Stopped by user%'").fetchone()[0]
    return _check("job_errors", "ok" if not n else "warning", int(n))


def _pooled(conn: sqlite3.Connection, now: datetime) -> dict:
    summary = pooled_signal.summary(conn)
    if summary is None:
        return _check("pooled", "warning", None)
    hours = _hours_since(summary["computed_at"], now)
    days = None if hours is None else hours / 24.0
    return _check("pooled", "ok" if days is not None and days < POOLED_WARN_DAYS else "warning", None if days is None else round(days, 1),
                  {"n_tested": summary["n_tested"], "n_significant": summary["n_significant"]})


def _drift(conn: sqlite3.Connection) -> dict:
    champions = len(_followed_champions(conn))
    measured = sum(1 for symbol, _h in conn.execute("SELECT DISTINCT symbol, horizon FROM drift_psi_history") if not is_withdrawn_target(symbol))
    if not champions:
        return _check("drift", "unknown", 0, 0)
    share = measured / champions
    return _check("drift", "ok" if share >= DRIFT_WARN_SHARE else "warning", int(measured), int(champions))


def _worker(conn: sqlite3.Connection, now: datetime) -> dict:
    busy = conn.execute("SELECT COUNT(*) FROM job WHERE status IN ('queued', 'running')").fetchone()[0]
    row = conn.execute("SELECT updated_at FROM worker_heartbeat WHERE id = 1").fetchone()
    hours = _hours_since(row[0], now) if row else None
    # `now` est pris au début de la page : un battement écrit pendant les autres contrôles est plus récent que lui (« il y a -0,4 min »)
    minutes = None if hours is None else max(0.0, round(hours * 60, 1))
    if not busy:
        return _check("worker", "ok", minutes, 0)
    if not jobs_db.worker_is_alive(conn):
        return _check("worker", "error", minutes, int(busy))
    status = "warning" if minutes is None or minutes >= HEARTBEAT_WARN_MINUTES else "ok"
    return _check("worker", status, minutes, int(busy))


def _disk(db_file: str | None) -> dict:
    db = Path(db_file or paths.db_path())
    size_gb = db.stat().st_size / 1e9 if db.exists() else 0.0
    free_gb = shutil.disk_usage(db.parent if db.parent.exists() else Path.home()).free / 1e9
    status = "ok" if free_gb >= FREE_WARN_GB else ("warning" if free_gb >= FREE_ERROR_GB else "error")
    return _check("disk", status, round(free_gb, 1), round(size_gb, 1))


def checks(conn: sqlite3.Connection, now: datetime | None = None, run=None, db_file: str | None = None) -> list[dict]:
    """Tous les contrôles, dans l'ordre de la page."""
    now = now or datetime.now(UTC)
    readers = (("tasks", lambda: _tasks(run)), ("backup", lambda: _backup(now)), ("signals", lambda: _signals(conn, now)),
               ("champion_models", lambda: _champion_models(conn)),
               ("live_failures", lambda: _live_failures(conn)), ("job_errors", lambda: _job_errors(conn)),
               ("worker", lambda: _worker(conn, now)), ("pooled", lambda: _pooled(conn, now)), ("drift", lambda: _drift(conn)),
               ("disk", lambda: _disk(db_file)))
    out = []
    for key, read in readers:
        try:
            out.append(read())
        except Exception as exc:  # noqa: BLE001 -- un contrôle en panne ne masque jamais les autres
            out.append(_check(key, "unknown", None, f"{type(exc).__name__}: {exc}"))
    return out


def overall(items: list[dict]) -> str:
    """Le pire état de la page; sans aucun contrôle fiable, l'état global reste inconnu."""
    for level in ("error", "warning"):
        if any(i["status"] == level for i in items):
            return level
    if not any(i["status"] == "ok" for i in items):
        return "unknown"
    return "ok"
