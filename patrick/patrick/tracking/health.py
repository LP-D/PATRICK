"""Santé de la plateforme en une page (`/sante`) : ce qui doit tourner tout seul tourne-t-il ?

Chaque contrôle rend `{"key", "status", "value", "detail"}` avec `status` parmi `ok`, `warning`, `error`, `unknown`. Lecture seule ; un
contrôle en panne devient `unknown`, il n'empêche jamais les autres de s'afficher. Les libellés sont dans `webapp/i18n/health.py`
(`hl_<key>`), les valeurs sont des faits bruts (dates, nombres) mis en forme par le gabarit.
"""
from __future__ import annotations

import contextlib
import csv
import io
import os
import shutil
import sqlite3
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np

from patrick.config import defaults as D
from patrick.config.target_label import split_run_label
from patrick.config.targets import is_withdrawn_target
from patrick.core import paths
from patrick.data import alfred, exchange_holidays, option_chains
from patrick.data.session_calendar import classify_asset_class, last_closed_session
from patrick.data.sources import canary
from patrick.data.store import DataStore
from patrick.tracking import (
    backup,
    health_history,
    live_rows,
    pooled_signal,
    relaunch_stats,
    usage,
)
from patrick.tracking import jobs as jobs_db

TASK_PREFIX = "Patrick"                 # tâches planifiées installées par `scripts/schtasks_*.ps1` et par l'installeur
BACKUP_WARN_HOURS, BACKUP_ERROR_HOURS = 36, 96
# Un champion est en retard quand il lui manque PLUS de deux séances de son marché : la première est la passe qui n'a pas encore tourné, la
# seconde un jour férié que PATRICK n'a pas encore constaté. Au-delà d'un champion sur quatre, c'est la passe entière qui ne suit plus.
SIGNAL_LATE_SESSIONS = 2
SIGNAL_ERROR_SHARE = 0.25
POOLED_WARN_DAYS = 10
DRIFT_WARN_SHARE = 0.25
LOST_MODELS_ERROR_SHARE = 0.01          # part des champions sans fichier de modèle au-delà de laquelle c'est « à corriger »
PROVIDER_WARN_HOURS, PROVIDER_ERROR_HOURS = 48, 120      # la nuit télécharge tous les jours, week-end compris
AGE_BUCKETS = (0, 1, 2, 5, 10)           # âge des signaux en séances manquées : 0, 1, 2, 3 à 5, 6 à 10, plus de 10 (AF6)
HEARTBEAT_WARN_MINUTES = 15
CANARY_LATE_HOURS = 48
OPTIONS_RECENT = 5                       # séances manquées au-delà desquelles un trou de l'archive, qui ne se rattrape pas, n'alerte plus
HOLIDAYS_WARN_DAYS = 30


# Où agir quand un contrôle est en défaut (AM5) ; la phrase est `hl_<key>_fix` dans `webapp/i18n/health.py`.
REMEDIES = {"tasks": "/sante#nuit", "backup": "/reglages", "providers": "/data-quality", "signals": "/sante#nuit", "champion_models": "/modeles",
            "live_failures": "/", "job_errors": "/data-quality", "worker": "/ml", "pooled": "/sante#nuit", "drift": "/derive",
            "disk": "/reglages", "data_disk": "/reglages", "growth": "/reglages", "canary": "/data-quality", "options": "/volatilite",
            "holidays": "/data-quality"}


def _check(key: str, status: str, value=None, detail=None, **more) -> dict:
    """`more` : `gauge` (place d'un disque), `ages` (âge des signaux), `sizes` (octets de la base et des caches)."""
    return {"key": key, "status": status, "value": value, "detail": detail, **more}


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


class _SessionCount:
    """Séances de son marché qu'un signal n'a pas suivies. Le calendrier (`last_closed_session`) connaît les week-ends et les marchés ouverts
    7 j/7, pas les jours fériés : ils sont constatés. Une séance sans barre lors du dernier téléchargement de la série (`checked_at` après la
    clôture, `date_max` avant) n'a rien à prédire. L'excuse s'arrête à `DEFAULT_QUALITY_MAX_GAP_BDAYS` séances : au-delà, la série est arrêtée.
    Les séries macro, publiées lentement, n'arrivent jamais ici (`_followed_champions`)."""

    def __init__(self, now: datetime):
        self._now, self._venues = now, {}
        try:
            self._observed = DataStore()._read_series_index()
        except (paths.DataRootUnavailable, OSError):         # disque des données débranché : le calendrier seul
            self._observed = {}

    @staticmethod
    def _between(start: date, end: date, every_day: bool) -> int:
        return max(0, (end - start).days if every_day else int(np.busday_count(start, end)))

    def _venue(self, symbol: str) -> tuple[bool, date, date | None, date | None]:
        """`(coté 7 j/7, dernière séance due, dernière barre connue, dernière séance close au dernier téléchargement)`."""
        if symbol not in self._venues:
            seen = self._observed.get(symbol) or {}
            bar = checked = None
            if seen.get("date_max") and seen.get("checked_at"):
                at = datetime.fromisoformat(seen["checked_at"])
                bar = date.fromisoformat(seen["date_max"][:10])
                checked = last_closed_session(symbol, "yfinance", min(at if at.tzinfo else at.replace(tzinfo=UTC), self._now))
            self._venues[symbol] = (classify_asset_class(symbol) == "crypto", last_closed_session(symbol, "yfinance", self._now), bar, checked)
        return self._venues[symbol]

    def missed(self, symbol: str, day: date) -> int:
        every_day, due, bar, checked = self._venue(symbol)
        closed = 0 if bar is None or checked is None else self._between(max(bar, day), checked, every_day)
        return self._between(day, due, every_day) - (closed if closed <= D.DEFAULT_QUALITY_MAX_GAP_BDAYS else 0)


def _signals(conn: sqlite3.Connection, now: datetime) -> dict:
    followed = _followed_champions(conn)
    if not followed:
        return _check("signals", "unknown", None, 0)
    latest = live_rows.latest_ts(conn, [t for t, _, _ in followed])
    promoted = dict(conn.execute("SELECT trial_id, promoted_at FROM champion"))
    sessions = _SessionCount(now)
    late, never, new = [], 0, 0
    ages: dict[str, list[int]] = {}
    for trial_id, target, horizon in followed:
        symbol = split_run_label(target)[0]
        if trial_id in latest:
            day = str(latest[trial_id])[:10]
            missed = sessions.missed(symbol, date.fromisoformat(day))
            bucket = next((i for i, top in enumerate(AGE_BUCKETS) if missed <= top), len(AGE_BUCKETS))
            ages.setdefault(classify_asset_class(symbol), [0] * (len(AGE_BUCKETS) + 1))[bucket] += 1
            if missed > SIGNAL_LATE_SESSIONS:
                late.append({"series": target, "horizon": horizon, "day": day})
        elif sessions.missed(symbol, date.fromisoformat(str(promoted[trial_id])[:10])) > SIGNAL_LATE_SESSIONS:
            never += 1
        else:
            new += 1                                         # promu à l'instant : son premier signal vient avec la prochaine passe
    share = (len(late) + never) / len(followed)
    status = "ok" if not share else ("error" if share >= SIGNAL_ERROR_SHARE else "warning")
    late.sort(key=lambda c: (c["day"], c["series"], c["horizon"]))
    return _check("signals", status, max((str(ts)[:10] for ts in latest.values()), default=None),
                  {"total": len(followed), "late": len(late), "never": never, "new": new, "examples": late[:5]},
                  ages=[{"market": market, "counts": counts} for market, counts in sorted(ages.items(), key=lambda kv: -sum(kv[1]))])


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


def _alfred_last() -> datetime | None:
    """Dernier téléchargement d'ALFRED : la date du fichier le plus récent de son cache."""
    newest = 0.0
    with contextlib.suppress(OSError), os.scandir(paths.cache_dir()) as entries:
        for e in entries:
            if e.name.startswith(alfred.CACHE_PREFIX) and not e.name.endswith((".meta.json", ".tmp")):
                with contextlib.suppress(OSError):
                    newest = max(newest, e.stat().st_mtime)
    return datetime.fromtimestamp(newest, UTC) if newest else None


def _providers(now: datetime) -> dict:
    """IM5 : dernier téléchargement réussi de Yahoo, FRED et ALFRED. Le plus en retard décide ; un fournisseur jamais lu sur ce PC (pas de clé
    d'API) est nommé sans alerter."""
    if problem := paths.data_root_problem():
        return _check("providers", "unknown", None, problem)
    last: dict[str, str] = {}
    for entry in DataStore()._read_series_index().values():
        name, seen = entry.get("source"), entry.get("checked_at") or ""
        last[name] = max(last.get(name, ""), seen)
    alfred_at = _alfred_last()
    stamps = {"Yahoo": last.get("yfinance"), "FRED": last.get("fred"), "ALFRED": alfred_at.isoformat() if alfred_at else None}
    rows = [{"name": name, "hours": None if (h := _hours_since(stamp, now)) is None else max(0.0, round(h, 1))} for name, stamp in stamps.items()]
    known = [r["hours"] for r in rows if r["hours"] is not None]
    if not known:
        return _check("providers", "unknown", None, rows)
    return _check("providers", _graded(max(known), PROVIDER_WARN_HOURS, PROVIDER_ERROR_HOURS), max(known), rows)


def _canary(now: datetime) -> dict:
    """DN24 : les cinq titres témoins de la dernière nuit. Un seul en défaut peut venir du titre ; plusieurs, du fournisseur."""
    if (seen := canary.last()) is None:
        return _check("canary", "unknown", None, [])
    bad = [t for t in seen["titles"] if t["problem"]]
    late = (_hours_since(seen["at"], now) or 0) > CANARY_LATE_HOURS
    return _check("canary", "error" if len(bad) > 1 else "warning" if bad or late else "ok", len(bad), {**seen, "late": late})


def _options(now: datetime) -> dict:
    """DN15 : séances et titres absents de l'archive d'options, que rien ne rattrapera. `value` : séances entièrement manquées."""
    due = option_chains.coverage(now)
    if not due and not option_chains.available():
        return _check("options", "warning", None, None)
    empty = [d["session"] for d in due if len(d["missing"]) == len(option_chains.DEFAULT_SYMBOLS)]
    partial = [d for d in due if d["missing"] and d["session"] not in empty]
    recent = {d["session"] for d in due[-OPTIONS_RECENT:]}
    status = "error" if len(due) >= 3 and all(d["session"] in empty for d in due[-3:]) else (
        "warning" if recent & {*empty, *(d["session"] for d in partial)} else "ok")
    return _check("options", status, len(empty), {"n": len(due), "nights": empty, "partial": partial})


def _holidays(now: datetime) -> dict:
    """DN22 : places dont le calendrier officiel recopié s'arrête bientôt, ou s'est déjà arrêté."""
    rows = exchange_holidays.last_days(now.date())
    ending = [r for r in rows if r["days"] < HOLIDAYS_WARN_DAYS]
    return _check("holidays", "warning" if ending else "ok", len(ending), {"ending": ending, "next": rows[len(ending)] if len(ending) < len(rows) else None})


def _growth(db_file: str | None) -> dict:
    """IM6 : la base ou un cache grossit-il beaucoup plus vite que d'habitude ?"""
    sizes = health_history.sizes(db_file)
    rows = health_history.growth(sizes, db_file)
    abnormal = sum(r["abnormal"] for r in rows)
    status = "warning" if abnormal else ("ok" if any(r["usual"] is not None for r in rows) else "unknown")
    return _check("growth", status, abnormal, rows, sizes=sizes)


def _free_space(key: str, folder: Path, detail, holds: tuple[str, ...], db_file: str | None) -> dict:
    """Espace libre du disque de `folder`. Disque débranché ou qui redémarre : `error` sans valeur, jamais l'espace d'un autre disque.
    Les seuils sont réglables (`health_history.thresholds`), en Go et en jours restants au rythme des dernières semaines."""
    try:
        usage_ = shutil.disk_usage(folder)
    except OSError:
        return _check(key, "error", None, detail)
    free_gb, limits = usage_.free / 1e9, health_history.thresholds()
    days = health_history.days_left(key, free_gb, db_file)
    status = ("error" if free_gb < limits[health_history.KEY_ERROR_GB] else
              "warning" if free_gb < limits[health_history.KEY_WARN_GB] or (days is not None and days < limits[health_history.KEY_WARN_DAYS]) else "ok")
    return _check(key, status, round(free_gb, 1), detail,
                  gauge={"free": round(free_gb, 1), "total": round(usage_.total / 1e9, 1), "days": days, "holds": list(holds)})


def _disk(db_file: str | None) -> dict:
    db = Path(db_file or paths.db_path())
    holds = ("db",) if _own_data_disk(db_file) else ("db", "data")
    return _free_space("disk", db.parent, round(db.stat().st_size / 1e9, 1) if db.exists() else 0.0, holds, db_file)


def _volume(path: Path) -> int | None:
    """Identifiant du disque qui porte `path` (numéro de série du volume sous Windows) ; `None` s'il ne répond pas."""
    try:
        return os.stat(path).st_dev
    except OSError:
        return None


def _own_data_disk(db_file: str | None) -> bool:
    """Les données ont-elles leur propre disque ? Vrai aussi quand la racine de données manque : ce n'est pas le disque de la base."""
    try:
        volume = _volume(paths.data_root())
    except paths.DataRootUnavailable:
        return True
    return volume is None or volume != _volume(Path(db_file or paths.db_path()).parent)


def _data_disk(db_file: str | None) -> dict | None:
    """Disque de la racine de données ; `None` quand c'est celui de la base, déjà mesuré par `_disk`."""
    try:
        root = paths.data_root()
    except paths.DataRootUnavailable:
        return _check("data_disk", "error", None, paths.data_root_missing())
    return _free_space("data_disk", root, str(root), ("data",), db_file) if _own_data_disk(db_file) else None


KEYS = ("tasks", "backup", "providers", "signals", "champion_models", "live_failures", "job_errors", "worker", "pooled", "drift", "disk", "data_disk",
        "growth", "canary", "options", "holidays")


def checks(conn: sqlite3.Connection, now: datetime | None = None, run=None, db_file: str | None = None, only: tuple[str, ...] = KEYS) -> list[dict]:
    """Les contrôles `only` (tous par défaut), dans l'ordre de `KEYS` (la page met les défauts en tête). `data_disk` n'y est que si les données
    ont leur propre disque."""
    now = now or datetime.now(UTC)
    readers = {"tasks": lambda: _tasks(run), "backup": lambda: _backup(now), "providers": lambda: _providers(now),
               "signals": lambda: _signals(conn, now), "champion_models": lambda: _champion_models(conn),
               "live_failures": lambda: _live_failures(conn), "job_errors": lambda: _job_errors(conn),
               "worker": lambda: _worker(conn, now), "pooled": lambda: _pooled(conn, now), "drift": lambda: _drift(conn),
               "disk": lambda: _disk(db_file), "data_disk": lambda: _data_disk(db_file), "growth": lambda: _growth(db_file),
               "canary": lambda: _canary(now), "options": lambda: _options(now), "holidays": lambda: _holidays(now)}
    out = []
    for key in (k for k in KEYS if k in only):
        try:
            if (item := readers[key]()) is not None:
                out.append(item)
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
