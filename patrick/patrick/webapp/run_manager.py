"""Lightweight job-queue client (Phase 3.1) on the web process side.

The pipeline's actual execution happens in a separate worker process
(`patrick worker`, see `patrick/system/worker.py`); this module now only reads and
writes the `job` table (see `tracking/jobs.py`) and ensures a worker is
running. Replaces the old web-process-internal `RunState`/thread
(BackgroundTasks-like): killing the web process during a run no longer
loses the run, a restart recovers the state by re-reading `job` rather than
a state lost in memory.
"""
from __future__ import annotations

import json
import os
import re
import signal
import sqlite3
import subprocess
import sys
import time
from datetime import UTC, datetime

from patrick.config import defaults as D
from patrick.config.schema import RunConfig
from patrick.config.targets import refuse_non_target
from patrick.desktop import update as app_update
from patrick.system import class_budget
from patrick.tracking import db as trackdb
from patrick.tracking import eta
from patrick.tracking import jobs as jobs_db
from patrick.webapp import forms

_IDLE_TIMEOUT_ENV = "PATRICK_WORKER_IDLE_TIMEOUT"
_DEFAULT_IDLE_TIMEOUT_S = 600.0


def _connect():
    return trackdb.connect(trackdb.default_db_path())



def next_run_name(target_symbol: str) -> str:
    """Generated run name = slug(target) + sequence number, which only ever goes UP.

    The number is 1 + the largest of: the runs already recorded for this target (`run` table) and the highest `slug_N` ever carried by
    a run OR a job (every status) of this target. The `job` table is what makes it monotonic: a challenger that loses its champion duel
    is pruned (`tracking/champions.py::prune_run`), and a run deleted from the history disappears too, but their job stays. Counting
    `run` rows alone made the number fall back and be handed out again (IRX_2 and MUB_2 each named four different jobs, all writing
    to the same `output.dir` and Optuna `study_name` -- silent artifact overwrite and involuntary resumption of a study, see
    pipeline/engine.py `load_if_exists=True`). A name held by a job still queued or running is covered by the same rule."""
    slug = forms.slug_target(target_symbol)
    numbered = re.compile(rf"^{re.escape(slug)}_(\d+)$")
    used: set[str] = set()
    highest = 0

    def note(config_json: str | None) -> None:
        nonlocal highest
        try:
            cfg = json.loads(config_json or "{}")
        except (TypeError, ValueError):
            return
        if not isinstance(cfg, dict):
            return
        name = cfg.get("name")
        if isinstance(name, str):
            used.add(name)
            match = numbered.match(name)
            if match:
                highest = max(highest, int(match.group(1)))

    conn = _connect()
    try:
        count = conn.execute("SELECT COUNT(*) FROM run WHERE target = ?", (target_symbol,)).fetchone()[0]
        # Préfiltre SQL : seuls les jobs dont un nom commence par « slug_ » (tolère les espaces du JSON) ; le contrôle exact est refait en Python.
        like = "%\"name\":%\"" + slug.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "\\_%"
        for (config_json,) in conn.execute("SELECT config_json FROM job WHERE config_json LIKE ? ESCAPE '\\'", (like,)).fetchall():
            try:
                same_target = (json.loads(config_json).get("objective") or {}).get("target_symbol") == target_symbol
            except (TypeError, ValueError, AttributeError):
                continue
            if same_target:
                note(config_json)
        for (config_json,) in conn.execute("SELECT config_json FROM run WHERE target = ?", (target_symbol,)).fetchall():
            note(config_json)
    finally:
        conn.close()
    n = max(count, highest) + 1
    name = f"{slug}_{n}"
    while name in used:
        n += 1
        name = f"{slug}_{n}"
    return name


def _parse_dt(s: str | None) -> datetime | None:
    if not s:
        return None
    return datetime.strptime(s, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)


def _elapsed_s(job: dict) -> float:
    start = _parse_dt(job["started_at"]) or _parse_dt(job["created_at"])
    if start is None:
        return 0.0
    end = _parse_dt(job["finished_at"]) or datetime.now(UTC)
    return (end - start).total_seconds()


# Lignes d'évaluation du pipeline (`engine.py` : « h= 1d fold1: 11 cumulative rows [745s] ») : le nombre fait l'avancement, les secondes
# (depuis le début du run) disent QUAND la dernière évaluation est tombée.
_EVAL_SECONDS_RE = re.compile(r"cumulative rows \[(\d+(?:\.\d+)?)s\]")


def _seconds_at_last_evaluation(log_tail) -> float | None:
    for line in reversed(log_tail or []):
        m = _EVAL_SECONDS_RE.search(str(line))
        if m:
            return float(m.group(1))
    return None


def _estimated_remaining_s(elapsed_s: float, progress_done: int, progress_total: int, at_last: float | None = None) -> int | None:
    """Estimate remaining time from scan progress once a useful sample exists.

    Avec `at_last` (secondes du run à la dernière évaluation) : le rythme est celui des évaluations faites, et le temps passé depuis la
    dernière se retranche du reste. Le reste fond alors seconde après seconde entre deux évaluations, et `écoulé / (écoulé + reste)` avance
    au même pas que l'horloge. Sans lui (`écoulé / faites × restantes`), le reste grandissait avec le temps écoulé tant qu'aucune évaluation
    ne tombait : la jauge tirée du temps restait figée sur la part des évaluations, puis sautait (constaté le 01/12/2026)."""
    if elapsed_s <= 0 or progress_total <= 0 or progress_done <= 0 or progress_done >= progress_total:
        return None
    min_sample = max(2, (progress_total + 9) // 10)
    if progress_done < min_sample:
        return None
    if at_last is not None and 0 < at_last <= elapsed_s + 60:
        rate = at_last / progress_done
        return max(round(0.05 * rate), round(rate * (progress_total - progress_done) - max(0.0, elapsed_s - at_last)))
    return max(0, round(elapsed_s / progress_done * (progress_total - progress_done)))


def _eta_confidence(progress_done: int, progress_total: int) -> str | None:
    """Describe sample size, not statistical certainty, for the rough ETA."""
    if progress_total <= 0 or progress_done <= 0 or progress_done >= progress_total:
        return None
    if progress_done < max(5, (progress_total + 3) // 4):
        return "low"
    return "moderate"


def _job_identity(config_json: str | None) -> tuple[str | None, str | None, str]:
    """(nom, cible, famille) d'un job d'après sa configuration brute -- sans validation Pydantic : la file entière est relue toutes
    les quelques secondes par la carte « en cours et file d'attente ». Famille : « rl » (`"kind": "rl"`), « dl » (tous les algorithmes
    sont des réseaux, comme `RunConfig.family`) ou « ml »."""
    try:
        cfg = json.loads(config_json)
    except (TypeError, ValueError):
        return None, None, "ml"
    if not isinstance(cfg, dict):
        return None, None, "ml"
    objective = cfg.get("objective")
    target = objective.get("target_symbol") if isinstance(objective, dict) else None
    if cfg.get("kind") == "rl":
        kind = "rl"
    else:
        models = cfg.get("models")
        algos = models.get("algos") if isinstance(models, dict) else None
        kind = "dl" if algos and all(a in D.ALL_DL_ALGOS for a in algos) else "ml"
    return cfg.get("name"), target, kind


# Confiance affichée de l'estimation tirée de l'historique : « moderate » à partir de quelques runs aux réglages identiques.
_ETA_SOLID_N = 3


def _eta_context(conn) -> tuple:
    """(historique, périodes sans calcul, instant) lus UNE fois pour toute une file : la carte est relue toutes les 4 s."""
    now = time.time()
    try:
        idle = eta.load_idle(conn, now)
        return eta.history_now(conn) or eta.quick_history(conn, idle), idle, now
    except sqlite3.Error:
        return None, [], now


def _timing(job: dict, conn, ctx: tuple | None = None) -> dict:
    """Chronomètre et estimation d'un job, en temps ACTIF (hors veille du PC et hors pause, `tracking/eta.py`).

    - run en cours : `elapsed_s` actif, `estimated_remaining_s` d'après la moyenne par étape des runs aux réglages identiques (sinon proches,
      sinon de la même famille) ; à défaut d'historique, l'ancienne extrapolation sur l'avancement du balayage ;
    - run en file : `estimated_duration_s`, la durée attendue du run entier ;
    - `eta_basis` (exact | near | family | progress), `eta_n` (runs passés comparables), `eta_overdue` (plus long que d'habitude)."""
    out = {"elapsed_s": _elapsed_s(job), "estimated_remaining_s": None, "eta_confidence": None, "estimated_duration_s": None,
           "eta_basis": None, "eta_n": None, "eta_overdue": False}
    if conn is None:
        return out
    hist, idle, now = ctx if ctx is not None else _eta_context(conn)
    try:
        cfg = json.loads(job["config_json"])
    except (TypeError, ValueError):
        return out
    if not isinstance(cfg, dict) or hist is None:
        return out
    estimate = hist.estimate(cfg)
    if estimate is not None:
        out.update(eta_basis=estimate.basis, eta_n=estimate.n)
    if job["status"] == "queued":
        out["estimated_duration_s"] = round(estimate.total_s) if estimate is not None else None
        return out
    start = eta.parse_utc(job["started_at"]) or eta.parse_utc(job["created_at"])
    end = eta.parse_utc(job["finished_at"]) or now
    if start is None:
        return out
    active = eta.active_seconds(start, end, idle)
    out["elapsed_s"] = active
    if job["status"] != "running":
        return out
    if estimate is not None:
        spent = eta.phase_elapsed(conn, job["job_id"], start, job["phase"], now, idle)
        remaining, overdue = eta.remaining_seconds(estimate, job["phase"], active, spent)
        out.update(estimated_remaining_s=round(remaining), eta_overdue=overdue,
                   eta_confidence="moderate" if estimate.basis == "exact" and estimate.n >= _ETA_SOLID_N else "low")
        if estimate.low_ratio is not None and estimate.high_ratio is not None and not overdue:
            # D26 : intervalle à 80 % du reste, d'après la dispersion des durées des runs comparables
            out.update(estimated_remaining_lo_s=round(remaining * estimate.low_ratio), estimated_remaining_hi_s=round(remaining * estimate.high_ratio))
    return out


def _job_view(job: dict, queue_position: int | None, conn=None, ctx: tuple | None = None) -> dict:
    name, target, kind = _job_identity(job["config_json"])
    paused = job["status"] == "running" and bool(job.get("pause_requested"))
    progress_total = max(0, int(job["progress_total"] or 0))
    progress_done = max(0, int(job["progress_done"] or 0))
    if progress_total:
        progress_done = min(progress_done, progress_total)
    timing = _timing(job, conn, ctx)
    elapsed_s = timing["elapsed_s"]
    if job["status"] == "running":
        # L'extrapolation sur le balayage remplace l'historique quand celui-ci est faible : moyenne de toute la famille (des runs aux réglages
        # sans rapport) ou déjà dépassée. Constat du 01/12/2026 : FCHI_11, 13 min écoulées, « 2 min restantes » (moyenne de 2 436 runs ML)
        # alors que 11 évaluations sur 78 seulement étaient faites.
        from_progress = _estimated_remaining_s(elapsed_s, progress_done, progress_total, _seconds_at_last_evaluation(job["log_tail"]))
        weak = timing["eta_basis"] in (None, "family") or timing["eta_overdue"] or timing["estimated_remaining_s"] is None
        if from_progress is not None and weak:
            timing.update(estimated_remaining_s=from_progress, eta_basis="progress", eta_overdue=False,
                          eta_confidence=_eta_confidence(progress_done, progress_total))
            timing.pop("estimated_remaining_lo_s", None)          # l'intervalle venait de l'historique, pas de l'extrapolation
            timing.pop("estimated_remaining_hi_s", None)
    return {
        "id": job["job_id"],
        "name": name,
        "target": target,
        "kind": kind,                                     # ml | dl | rl
        "status": "paused" if paused else job["status"],  # queued | running | paused | done | error
        "paused": paused,
        "phase": job["phase"],
        "progress": {"done": progress_done, "total": progress_total},
        "log_tail": job["log_tail"],
        "error": job["error"],
        **timing,
        **progress_percent(job["status"], elapsed_s, timing["estimated_remaining_s"], progress_done, progress_total),
        "queue_position": queue_position,
    }


# Plafond de la jauge tant que le run tourne : « 100 % » ne s'affiche qu'à la fin réelle, jamais sur une estimation.
PROGRESS_RUNNING_CAP = 99.0


def progress_percent(status: str, elapsed_s: float | None, remaining_s: float | None, done: int, total: int) -> dict:
    """Pourcentage de la jauge « Avancement » : `{"progress_pct", "progress_basis"}`.

    Tiré du TEMPS dès qu'un reste est estimé (`écoulé / (écoulé + reste)`) : la jauge avance au même rythme que le compte à rebours affiché à
    côté, au lieu de sauter d'un pli à l'autre (le balayage compte des évaluations de durées très inégales, et rien après lui : la jauge restait
    à 100 % pendant le réglage et l'export). À défaut d'estimation, la part des évaluations faites ; `None` quand rien ne se mesure encore
    (ingestion, variables : la page fait alors balayer la jauge). Plafonné à `PROGRESS_RUNNING_CAP` tant que le run tourne."""
    if status == "done":
        return {"progress_pct": 100.0, "progress_basis": "done"}
    if status not in ("running", "paused"):
        return {"progress_pct": None, "progress_basis": None}
    if remaining_s is not None and elapsed_s is not None and elapsed_s + remaining_s > 0:
        pct = 100.0 * max(0.0, elapsed_s) / (max(0.0, elapsed_s) + max(0.0, remaining_s))
        return {"progress_pct": round(min(PROGRESS_RUNNING_CAP, pct), 2), "progress_basis": "time"}
    if total > 0 and done > 0:
        return {"progress_pct": round(min(PROGRESS_RUNNING_CAP, 100.0 * done / total), 2), "progress_basis": "evaluations"}
    return {"progress_pct": None, "progress_basis": None}


def start_run(config: RunConfig) -> dict:
    """Enqueues the config as a new job and ensures a worker exists to
    consume it. No longer launches anything "right away" in memory: the
    queued -> running transition is decided by the worker (separate
    process), so immediately after this call the job is still 'queued' even
    if there is no other active run (the worker generally claims it in
    under a second, see `poll_interval`)."""
    refuse_non_target(config, resumed=False)
    conn = _connect()
    try:
        job_id = jobs_db.enqueue_job(conn, config.model_dump_json())
        queue_ids = jobs_db.list_queued_job_ids(conn)
        queue_position = queue_ids.index(job_id) + 1 if job_id in queue_ids else None
        job = jobs_db.get_job(conn, job_id)
        view = _job_view(job, queue_position, conn)
    finally:
        conn.close()
    ensure_worker_running()
    return view


def get_run(run_id: str) -> dict | None:
    conn = _connect()
    try:
        job = jobs_db.get_job(conn, run_id)
        if job is None:
            return None
        queue_position = None
        if job["status"] == "queued":
            queue_ids = jobs_db.list_queued_job_ids(conn)
            queue_position = queue_ids.index(run_id) + 1 if run_id in queue_ids else None
        return _job_view(job, queue_position, conn)
    finally:
        conn.close()


def get_job_config_dict(run_id: str) -> dict | None:
    """Configuration brute d'un job (ML, DL ou RL : `kind`, `models.deep`...), `None` si le job n'existe pas."""
    conn = _connect()
    try:
        job = jobs_db.get_job(conn, run_id)
    finally:
        conn.close()
    if job is None:
        return None
    try:
        return json.loads(job["config_json"])
    except (TypeError, ValueError):
        return None


def get_run_kind(run_id: str) -> str | None:
    """« rl » pour un job de reinforcement learning, « ml » sinon (arbres ou réseaux), `None` si le job n'existe pas."""
    raw = get_job_config_dict(run_id)
    return None if raw is None else ("rl" if raw.get("kind") == "rl" else "ml")


def get_run_config(run_id: str) -> RunConfig | None:
    """Configuration d'un job de classification (ML ou DL). Un job RL n'a pas de `RunConfig` : `None` (voir `get_job_config_dict`)."""
    if get_run_kind(run_id) in (None, "rl"):
        return None
    conn = _connect()
    try:
        job = jobs_db.get_job(conn, run_id)
        return RunConfig.model_validate_json(job["config_json"]) if job else None
    finally:
        conn.close()


def next_rl_run_name(target_symbol: str) -> str:
    """Nom d'un run RL : `<cible>_rl_<n>`, n = premier numéro libre parmi les jobs RL déjà créés (quel que soit leur état)."""
    conn = _connect()
    try:
        rows = conn.execute("SELECT config_json FROM job WHERE config_json LIKE ?", ('%"kind":"rl"%',)).fetchall()
    finally:
        conn.close()
    taken = set()
    for (config_json,) in rows:
        try:
            taken.add(json.loads(config_json).get("name"))
        except (TypeError, ValueError):
            continue
    slug = forms.slug_target(target_symbol)
    n = 1
    while f"{slug}_rl_{n}" in taken:
        n += 1
    return f"{slug}_rl_{n}"


def get_run_result(run_id: str) -> dict | None:
    conn = _connect()
    try:
        job = jobs_db.get_job(conn, run_id)
        if job is None or job["status"] != "done" or not job["result_json"]:
            return None
        return json.loads(job["result_json"])
    finally:
        conn.close()


def active_run() -> dict | None:
    conn = _connect()
    try:
        job = jobs_db.active_job(conn)
        return _job_view(job, None, conn) if job else None
    finally:
        conn.close()


def queued_runs() -> list[dict]:
    conn = _connect()
    try:
        ids = jobs_db.list_queued_job_ids(conn)
        ctx = _eta_context(conn) if ids else None
        views = []
        running = jobs_db.active_job(conn) if ids else None
        waits, blocked = (jobs_db.dependencies(conn), class_budget.exhausted(conn)) if ids else ({}, frozenset())
        wait = (_job_view(running, None, conn, ctx).get("estimated_remaining_s") or 0) if running else 0
        for pos, job_id in enumerate(ids, start=1):
            job = jobs_db.get_job(conn, job_id)
            if job is not None:
                asset_class = class_budget.job_class(job["config_json"]) if blocked else None
                views.append({**_job_view(job, pos, conn, ctx), "queue_wait_s": wait,      # attente avant son départ (RA28)
                              "after": [{"id": p["id"], "name": _job_identity(p["config_json"])[0] or p["id"], "state": p["state"]}
                                        for p in waits.get(job_id, [])],
                              "over_budget": asset_class if asset_class in blocked else None})
                wait += views[-1]["estimated_duration_s"] or 0
        return views
    finally:
        conn.close()


def night_queue(active: dict | None, queue: list[dict], auto_ids: set[str] | None = None) -> dict:
    """D27 (200 idées, 2026-12-08) : la file posée sur une frise, à partir de maintenant -- le run en cours pour son reste, puis chaque run
    en file pour sa durée attendue, l'un après l'autre (la file passe un run à la fois). Un run sans run comparable terminé reçoit la
    médiane des durées connues (`guessed`) pour garder sa place. `{items: [{id, name, kind, start_s, dur_s, guessed, auto, running}],
    total_s}` ; `auto` : mis en file par le réentraînement automatique."""
    auto_ids = auto_ids or set()
    rows = ([(active, True, active.get("estimated_remaining_s"))] if active is not None else []) + \
           [(job, False, job.get("estimated_duration_s")) for job in queue]
    known = sorted(float(d) for _, _, d in rows if d is not None)
    fallback = known[len(known) // 2] if known else 1800.0
    items, t = [], 0.0
    for job, running, dur in rows:
        d = float(dur) if dur is not None else fallback
        items.append({"id": job["id"], "name": job.get("name") or job["id"], "kind": job.get("kind"), "start_s": t, "dur_s": d,
                      "guessed": dur is None, "auto": job["id"] in auto_ids, "running": running})
        t += d
    return {"items": items, "total_s": t}


def queue_eta(active: dict | None, queue: list[dict]) -> dict:
    """Temps pour vider toute la file : reste du run en cours + durée attendue de chaque run en file (vues de `_job_view`). `unknown` :
    runs sans aucun run comparable terminé (non comptés dans `total_s`)."""
    total, unknown, known = 0.0, 0, 0
    if active is not None:
        if active.get("estimated_remaining_s") is not None:
            total += active["estimated_remaining_s"]
            known += 1
        else:
            unknown += 1
    for job in queue:
        if job.get("estimated_duration_s") is not None:
            total += job["estimated_duration_s"]
            known += 1
        else:
            unknown += 1
    return {"total_s": round(total) if known else None, "unknown": unknown, "n": known + unknown}


def set_active_run_paused(job_id: str, paused: bool) -> dict | None:
    """`None` si le run n'est plus actif -- y compris quand son worker a disparu (PC éteint, plantage) : le job est alors remis en file pour
    reprise au lieu d'afficher « en pause » un calcul qui ne tourne plus."""
    conn = _connect()
    try:
        job = jobs_db.get_job(conn, job_id)
        orphan = bool(job and job["status"] == "running" and job.get("worker_pid")
                      and not jobs_db.worker_process_alive(job["worker_pid"], job["started_at"]))
        if not orphan and jobs_db.set_job_paused(conn, job_id, paused):
            job = jobs_db.get_job(conn, job_id)
            return _job_view(job, None, conn) if job else None
    finally:
        conn.close()
    if orphan:
        recover_interrupted_runs(force=True)
    return None


def remove_queued_run(job_id: str) -> bool:
    conn = _connect()
    try:
        return jobs_db.delete_queued_job(conn, job_id)
    finally:
        conn.close()


def reorder_queued_runs(order: list[str]) -> list[dict]:
    conn = _connect()
    try:
        jobs_db.reorder_queued_jobs(conn, order)
    finally:
        conn.close()
    return queued_runs()


def run_after(job_id: str, parent_id: str | None) -> list[dict]:
    """IM26 : `job_id` attend la réussite de `parent_id`, ou plus personne (None) ; renvoie la file. `jobs.DependencyError` si refusé."""
    conn = _connect()
    try:
        if parent_id is None:
            jobs_db.clear_dependencies(conn, job_id)
        else:
            jobs_db.set_dependency(conn, job_id, parent_id)
    finally:
        conn.close()
    return queued_runs()


def clear_queued_runs() -> int:
    conn = _connect()
    try:
        return jobs_db.clear_queued_jobs(conn)
    finally:
        conn.close()


def _terminate_worker(pid: int) -> None:
    if os.name == "nt":
        try:
            result = subprocess.run(
                ["taskkill.exe", "/PID", str(pid), "/T", "/F"],
                capture_output=True, text=True, timeout=15, check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(f"Expiration du délai d'arrêt du worker {pid}.") from exc
        if result.returncode and jobs_db.pid_alive(pid):
            detail = result.stderr.strip() or result.stdout.strip() or "taskkill failed"
            raise RuntimeError(f"Impossible d'arrêter le worker {pid} : {detail}")
    elif jobs_db.pid_alive(pid):
        try:
            if os.getpgid(pid) == pid:
                os.killpg(pid, signal.SIGTERM)
            else:
                os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            return

    deadline = time.monotonic() + 10
    while jobs_db.pid_alive(pid) and time.monotonic() < deadline:
        time.sleep(0.1)
    if jobs_db.pid_alive(pid):
        raise RuntimeError(f"Le worker {pid} ne s'est pas arrêté après le signal.")


def stop_active_run(job_id: str) -> bool:
    conn = _connect()
    try:
        job = jobs_db.get_job(conn, job_id)
        if job is None or job["status"] != "running":
            return False
        pid = job.get("worker_pid")
        if not pid or pid <= 0:
            raise RuntimeError("Le PID du worker actif est indisponible.")
        # Un numéro de processus survit à un redémarrage du PC en changeant de propriétaire : ne tuer que si c'est bien le worker de ce job.
        if jobs_db.worker_process_alive(pid, job["started_at"]):
            _terminate_worker(pid)
        jobs_db.clear_heartbeat(conn, pid)       # le worker est mort : son pouls ne doit plus empêcher d'en relancer un
        stopped = jobs_db.finish_user_stopped_job(conn, job_id)
    finally:
        conn.close()
    if queued_runs():
        ensure_worker_running()
    return stopped


_RECOVERY_MIN_INTERVAL_S = 5.0
_NO_AUTO_WORKER_ENV = "PATRICK_NO_AUTO_WORKER"          # posée par la suite de tests : la reprise automatique ne lance alors aucun processus
_last_recovery = 0.0


def recover_interrupted_runs(force: bool = False) -> dict:
    """Reprend ce qu'un arrêt brutal (PC éteint, plantage, worker tué) a laissé en cours : les jobs « running » dont le worker n'existe plus
    sont REMIS EN FILE (`jobs.recover_interrupted_jobs`), leurs runs orphelins refermés (donc supprimables), et un worker est relancé s'il y a
    du travail. Avant, rien ne le faisait tant qu'un nouveau job n'était pas soumis à la main, et le job était alors marqué en erreur au
    lieu d'être repris. Appelée au démarrage du serveur et par l'interface (au plus toutes les 5 s sauf `force`)."""
    global _last_recovery
    now = time.monotonic()
    if not force and now - _last_recovery < _RECOVERY_MIN_INTERVAL_S:
        return {"requeued": [], "failed": []}
    _last_recovery = now
    conn = _connect()
    try:
        out = jobs_db.recover_interrupted_jobs(conn)
        try:
            trackdb.reap_orphaned_runs(conn)
        except sqlite3.OperationalError:
            # base verrouillée par le worker ou les prédictions du jour : le ménage attend le prochain passage (5 s). Avant, l'erreur remontait
            # et faisait échouer `/api/run-state`, donc la carte de la file (journal du serveur, 01/12/2026).
            conn.rollback()
        # Des jobs qui attendent tous un run échoué ne sont pas du travail : un worker relancé pour eux tournerait à vide, sans fin.
        has_work = jobs_db.has_startable_job(conn)
    finally:
        conn.close()
    if has_work and not os.environ.get(_NO_AUTO_WORKER_ENV):
        ensure_worker_running()
    return out


def ensure_worker_running() -> None:
    """Lance `patrick worker` (processus séparé, détaché) si aucun worker ne tient la file.

    La place est réservée d'un seul geste (`jobs.reserve_worker`) avant de lancer le processus, qui met plusieurs secondes à importer ses
    bibliothèques : deux appels simultanés n'en lancent qu'un. Si un second partait quand même (tâche planifiée, commande à la main), le
    verrou tenu par le worker en place (`worker.worker_lock_path`) l'arrête aussitôt. Rien non plus pendant qu'une mise à jour s'installe
    entre deux runs : l'assistant relance la file avec le nouveau code."""
    if app_update.handover_running():
        return
    conn = _connect()
    try:
        if not jobs_db.reserve_worker(conn):
            return
    finally:
        conn.close()
    idle_timeout = float(os.environ.get(_IDLE_TIMEOUT_ENV, _DEFAULT_IDLE_TIMEOUT_S))
    try:
        _spawn_worker(idle_timeout)
    except OSError as spawn_error:
        try:
            conn = _connect()
            try:
                jobs_db.clear_heartbeat(conn, 0)
            finally:
                conn.close()
        except (OSError, sqlite3.Error) as cleanup_error:
            spawn_error.add_note(f"Impossible de libérer la réservation du worker : {cleanup_error}")
        raise


def _spawn_worker(idle_timeout: float) -> None:
    cmd = [sys.executable, "-m", "patrick.cli", "worker", "--idle-timeout", str(idle_timeout)]
    kwargs: dict = {}
    if os.name == "posix":
        kwargs["start_new_session"] = True  # survives the web process's death (new process group)
    else:
        kwargs["creationflags"] = (
            subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS  # type: ignore[attr-defined]
        )
    subprocess.Popen(
        cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        **kwargs,
    )
