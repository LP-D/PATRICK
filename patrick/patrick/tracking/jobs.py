"""Job queue (Phase 3.1) — persisted in the `job` table (see migration
`0002_jobs.sql`), consumed by a worker in a separate process
(`patrick/system/worker.py`) that polls this table in a loop, rather than a thread
internal to the web process (BackgroundTasks-like, the old `run_manager.py`):
killing the web process during a run no longer loses the run.
"""
from __future__ import annotations

import ctypes
import json
import os
import sqlite3
import uuid
from collections.abc import Collection
from datetime import UTC, datetime

from patrick.tracking.db import USER_STOPPED_ERROR

try:
    import psutil
except ImportError:                                           # sans psutil, seul `pid_alive` tranche
    psutil = None

# A heartbeat older than this -> worker considered dead (`ensure_worker_running`
# relaunches one). The worker refreshes its heartbeat from a dedicated thread
# every few seconds (`worker._HEARTBEAT_INTERVAL_S`), whatever the pipeline
# prints -- it used to depend on printed lines, and a silent phase of more
# than 30s made a live worker look dead (2026-09-27, GSPC_62). Importing its
# ML dependencies (xgboost/shap/arch/...) before the thread starts already
# takes ~5s cold -> generous margin to avoid confusing "worker starting up"
# with "worker dead" (which would spawn a duplicate second worker, see
# `ensure_worker_running`).
HEARTBEAT_STALE_S = 30.0

# Reprises automatiques d'un job dont le worker a disparu (PC éteint, plantage) avant d'abandonner : un job qui fait mourir le worker à
# chaque fois (mémoire, bibliothèque native) ne doit pas boucler.
MAX_AUTO_RESUMES = 2
INTERRUPTED_RUN_ERROR = "interrupted: the worker died before the end of the run (machine stopped or crash)"

_JOB_COLUMNS = [
    "job_id", "config_json", "status", "created_at", "started_at", "finished_at",
    "error", "result_json", "phase", "progress_done", "progress_total", "log_tail",
    "worker_pid", "pause_requested", "resume_count",
]


def enqueue_job(conn: sqlite3.Connection, config_json: str) -> str:
    job_id = uuid.uuid4().hex[:12]
    with conn:
        conn.execute(
            "INSERT INTO job (job_id, config_json, status) VALUES (?, ?, 'queued')",
            (job_id, config_json),
        )
    return job_id


# ------------------------------------------------------------------------------------------------ dépendances entre jobs (IM26, 23/12/2026)
#
# « B ne part que si A a réussi » : une ligne `job_dependency(job_id = B, parent_id = A)`. L'état se lit toujours dans la table `job`, il n'est
# jamais recopié : un parent remis en file après un plantage fait simplement attendre plus longtemps. Un parent en erreur, arrêté à la main ou
# retiré de la file ne lance JAMAIS son enfant, et ne le supprime pas non plus : l'enfant reste dans la file, marqué, et l'utilisateur choisit
# de le lancer quand même (`clear_dependencies`) ou de le retirer. Il n'empêche pas les jobs suivants de passer.

_UNMET = ("SELECT 1 FROM job_dependency d LEFT JOIN job p ON p.job_id = d.parent_id "
          "WHERE d.job_id = job.job_id AND COALESCE(p.status, '') != 'done'")


class DependencyError(ValueError):
    """Dépendance refusée. `reason` : `cycle` (les deux jobs s'attendraient), `unknown` (job absent), `started` (l'enfant est déjà parti)."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def set_dependency(conn: sqlite3.Connection, job_id: str, parent_id: str) -> None:
    """`job_id` (en file) ne partira qu'après la réussite de `parent_id`. `DependencyError` si c'est impossible ; rien n'est alors écrit."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        status = dict(conn.execute("SELECT job_id, status FROM job WHERE job_id IN (?, ?)", (job_id, parent_id)).fetchall())
        if job_id not in status or parent_id not in status:
            raise DependencyError("unknown")
        if status[job_id] != "queued":
            raise DependencyError("started")
        ancestors = {row[0] for row in conn.execute(
            "WITH RECURSIVE up(id) AS (SELECT ? UNION SELECT d.parent_id FROM job_dependency d JOIN up ON d.job_id = up.id) SELECT id FROM up",
            (parent_id,))}
        if job_id in ancestors:
            raise DependencyError("cycle")
        conn.execute("INSERT OR IGNORE INTO job_dependency (job_id, parent_id) VALUES (?, ?)", (job_id, parent_id))
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise


def clear_dependencies(conn: sqlite3.Connection, job_id: str) -> int:
    """`job_id` n'attend plus personne ; renvoie le nombre d'attentes levées."""
    with conn:
        return conn.execute("DELETE FROM job_dependency WHERE job_id = ?", (job_id,)).rowcount


def dependencies(conn: sqlite3.Connection) -> dict[str, list[dict]]:
    """`{job en file: [{"id", "state", "config_json"}]}` des parents pas (encore) réussis. `state` : `waiting` (en file ou en cours), `failed`
    (en erreur ou arrêté), `removed` (retiré de la file) ; les deux derniers ne se débloquent pas seuls."""
    out: dict[str, list[dict]] = {}
    for job_id, parent_id, status, config_json in conn.execute(
            "SELECT d.job_id, d.parent_id, p.status, p.config_json FROM job_dependency d JOIN job j ON j.job_id = d.job_id AND j.status = 'queued' "
            "LEFT JOIN job p ON p.job_id = d.parent_id WHERE COALESCE(p.status, '') != 'done' ORDER BY d.created_at, d.parent_id"):
        state = "removed" if status is None else "waiting" if status in ("queued", "running") else "failed"
        out.setdefault(job_id, []).append({"id": parent_id, "state": state, "config_json": config_json})
    return out


def _next_startable(conn: sqlite3.Connection, blocked: Collection[str]) -> tuple | None:
    """Le premier job de la file qui peut partir : ses parents ont réussi, et sa classe d'actifs n'a pas épuisé son budget (`blocked`)."""
    rows = conn.execute("SELECT job_id, config_json, resume_count, pause_requested FROM job WHERE status = 'queued' "
                        f"AND NOT EXISTS ({_UNMET}) ORDER BY created_at, rowid" + ("" if blocked else " LIMIT 1"))
    if not blocked:
        return rows.fetchone()
    from patrick.system import class_budget

    return next((row for row in rows if class_budget.job_class(row[1]) not in blocked), None)


def has_startable_job(conn: sqlite3.Connection, blocked: Collection[str] = ()) -> bool:
    return _next_startable(conn, blocked) is not None


def startable_later(conn: sqlite3.Connection, blocked: Collection[str]) -> bool:
    """Rien ne peut partir maintenant, mais un job n'attend que le budget de sa classe : il partira de lui-même lundi."""
    return bool(blocked) and has_startable_job(conn)


def claim_next_job(conn: sqlite3.Connection, worker_pid: int, blocked: Collection[str] = ()) -> dict | None:
    """Claims the oldest queued job atomically: `BEGIN IMMEDIATE` takes the
    write lock even before reading, so two workers calling this at the same
    time can never claim the same job (the second one blocks until the first
    commits/rolls back, then finds no more 'queued' job in that spot).

    A job waiting for another one (`job_dependency`) is passed over, as is one whose asset class is in `blocked`
    (`system/class_budget.py`, read by the caller before the transaction)."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = _next_startable(conn, blocked)
        if row is None:
            conn.execute("ROLLBACK")
            return None
        job_id, config_json, resume_count, paused = row
        conn.execute(
            "UPDATE job SET status = 'running', started_at = datetime('now'), "
            "worker_pid = ? WHERE job_id = ?",
            (worker_pid, job_id),
        )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return {"job_id": job_id, "config_json": config_json, "resume_count": resume_count, "pause_requested": bool(paused)}


def update_job_progress(conn: sqlite3.Connection, job_id: str, phase: str | None = None,
                         progress_done: int | None = None, progress_total: int | None = None,
                         log_tail: list[str] | None = None) -> None:
    fields, params = [], []
    if phase is not None:
        fields.append("phase = ?")
        params.append(phase)
    if progress_done is not None:
        fields.append("progress_done = ?")
        params.append(progress_done)
    if progress_total is not None:
        fields.append("progress_total = ?")
        params.append(progress_total)
    if log_tail is not None:
        fields.append("log_tail = ?")
        params.append(json.dumps(log_tail[-200:]))
    if not fields:
        return
    params.append(job_id)
    with conn:
        conn.execute(f"UPDATE job SET {', '.join(fields)} WHERE job_id = ?", params)


def finish_job(conn: sqlite3.Connection, job_id: str, status: str,
                result_json: str | None = None, error: str | None = None) -> None:
    with conn:
        conn.execute(
            "UPDATE job SET status = ?, finished_at = datetime('now'), "
            "result_json = ?, error = ?, pause_requested = 0 WHERE job_id = ?",
            (status, result_json, error, job_id),
        )
        try:
            _close_pauses(conn, job_id)
        except sqlite3.OperationalError:
            pass
        if status == "error":
            # Une exception de pipeline laissait ses lignes `run` « running » : indélébiles (« Cannot delete a running run ») jusqu'au prochain
            # démarrage de worker et une heure d'âge.
            conn.execute(
                "UPDATE run SET status = 'failed', finished_at = datetime('now'), error = ? "
                "WHERE job_id = ? AND status = 'running'",
                (error or "failed", job_id),
            )


def _row_to_dict(row) -> dict:
    d = dict(zip(_JOB_COLUMNS, row, strict=False))
    d["log_tail"] = json.loads(d["log_tail"]) if d["log_tail"] else []
    return d


def get_job(conn: sqlite3.Connection, job_id: str) -> dict | None:
    row = conn.execute(
        f"SELECT {', '.join(_JOB_COLUMNS)} FROM job WHERE job_id = ?", (job_id,)
    ).fetchone()
    return _row_to_dict(row) if row else None


def list_queued_job_ids(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute(
        "SELECT job_id FROM job WHERE status = 'queued' ORDER BY created_at, rowid"
    ).fetchall()
    return [r[0] for r in rows]


def reorder_queued_jobs(conn: sqlite3.Connection, ordered_ids: list[str]) -> list[str]:
    """Rewrites the execution order of the still-queued jobs and returns it.

    The worker claims `ORDER BY created_at` (see `claim_next_job`), and a
    worker already alive keeps running the code it was started with -- a new
    `rank` column would be ignored by it for the whole remaining queue, which
    is precisely the queue being reordered. So the order is stored where every
    worker version already reads it: each queued job gets a distinct
    whole-second `created_at`, strictly increasing with its new rank, all
    earlier than the oldest queued job's previous value (so a job enqueued
    afterwards, stamped `datetime('now')`, still sorts last, and the
    `YYYY-MM-DD HH:MM:SS` shape `run_manager._parse_dt` expects is kept).

    `ordered_ids` need not match the queue exactly: ids no longer queued
    (claimed or deleted meanwhile) are ignored, queued jobs it omits (enqueued
    meanwhile) keep their relative order after the listed ones. `BEGIN
    IMMEDIATE` serialises against `claim_next_job` and `enqueue_job`."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        current = [r[0] for r in conn.execute(
            "SELECT job_id FROM job WHERE status = 'queued' ORDER BY created_at, rowid"
        )]
        listed = set(current)
        wanted: list[str] = []
        for job_id in ordered_ids:
            if job_id in listed:
                wanted.append(job_id)
                listed.discard(job_id)
        final = wanted + [job_id for job_id in current if job_id in listed]
        if final == current:
            conn.execute("ROLLBACK")
            return current
        oldest = conn.execute(
            "SELECT MIN(created_at) FROM job WHERE status = 'queued'"
        ).fetchone()[0]
        for rank, job_id in enumerate(final):
            conn.execute(
                "UPDATE job SET created_at = datetime(?, ?) "
                "WHERE job_id = ? AND status = 'queued'",
                (oldest, f"-{len(final) - rank} seconds", job_id),
            )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return final


def active_job(conn: sqlite3.Connection) -> dict | None:
    row = conn.execute(
        f"SELECT {', '.join(_JOB_COLUMNS)} FROM job WHERE status = 'running' "
        "ORDER BY started_at LIMIT 1"
    ).fetchone()
    return _row_to_dict(row) if row else None


def set_job_paused(conn: sqlite3.Connection, job_id: str, paused: bool) -> bool:
    """Pause / reprise d'un job en cours. La période de pause est consignée dans `machine_idle` (ouverte ici, refermée à la reprise ou à la
    fin du job) : le chronomètre du run et les durées moyennes par étape ne comptent pas le temps passé en pause."""
    with conn:
        cur = conn.execute(
            "UPDATE job SET pause_requested = ? WHERE job_id = ? AND status = 'running'",
            (int(paused), job_id),
        )
        if cur.rowcount == 1:
            try:
                if paused:
                    open_pause = conn.execute("SELECT 1 FROM machine_idle WHERE job_id = ? AND reason = 'pause' AND ended_at IS NULL",
                                              (job_id,)).fetchone()
                    if open_pause is None:
                        conn.execute("INSERT INTO machine_idle (started_at, reason, job_id) VALUES (datetime('now'), 'pause', ?)", (job_id,))
                else:
                    _close_pauses(conn, job_id)
            except sqlite3.OperationalError:
                pass                                         # base pas encore migrée (0054) : la pause marche, seul le décompte manque
    return cur.rowcount == 1


def _close_pauses(conn: sqlite3.Connection, job_id: str) -> None:
    conn.execute("UPDATE machine_idle SET ended_at = datetime('now') WHERE job_id = ? AND reason = 'pause' AND ended_at IS NULL", (job_id,))


def close_job_pauses(conn: sqlite3.Connection, job_id: str) -> None:
    """Referme une pause restée ouverte (job terminé, arrêté ou repris par un autre worker)."""
    try:
        with conn:
            _close_pauses(conn, job_id)
    except sqlite3.OperationalError:
        pass


def _utc(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, UTC).strftime("%Y-%m-%d %H:%M:%S")


def record_suspension(conn: sqlite3.Connection, started_at: float, ended_at: float, job_id: str | None = None) -> None:
    """Veille ou hibernation détectée par le fil de battement du worker (`system/awake_clock.py`), bornes en secondes epoch."""
    if ended_at <= started_at:
        return
    try:
        with conn:
            conn.execute("INSERT INTO machine_idle (started_at, ended_at, reason, job_id) VALUES (?, ?, 'sleep', ?)",
                         (_utc(started_at), _utc(ended_at), job_id))
    except sqlite3.OperationalError:
        pass


def record_job_phase(conn: sqlite3.Connection, job_id: str, phase: str, started_at: float, finished_at: float) -> None:
    """Une étape terminée d'un job (vocabulaire de `job.phase`), bornes en secondes epoch : alimente les moyennes par étape (`tracking/eta.py`)."""
    if not phase or finished_at < started_at:
        return
    try:
        with conn:
            conn.execute("INSERT INTO job_phase_timing (job_id, phase, started_at, finished_at) VALUES (?, ?, ?, ?)",
                         (job_id, phase, _utc(started_at), _utc(finished_at)))
    except sqlite3.OperationalError:
        pass


def _forget_unrun_relaunches(conn: sqlite3.Connection) -> None:
    """Un job retiré de la file n'a jamais tourné : la note « ce job vient de telle suggestion » (`relaunch_log`) n'a plus d'objet. Sans ce
    ménage elle restait pour toujours (1 248 notes orphelines sur 1 272 le 2026-11-13, deux lots conseillés vidés de la file). Les notes des
    jobs qui ont tourné restent, même quand le run battu au duel a été élagué : `duel_outcome` les référence. Mesure : jamais bloquant."""
    try:
        conn.execute("DELETE FROM relaunch_log WHERE job_id NOT IN (SELECT job_id FROM job) "
                     "AND job_id NOT IN (SELECT job_id FROM duel_outcome WHERE job_id IS NOT NULL)")
    except sqlite3.Error:            # table absente (base pas encore migrée)
        pass


def delete_queued_job(conn: sqlite3.Connection, job_id: str) -> bool:
    with conn:
        cur = conn.execute(
            "DELETE FROM job WHERE job_id = ? AND status = 'queued'", (job_id,)
        )
        if cur.rowcount:
            _forget_unrun_relaunches(conn)
            conn.execute("DELETE FROM job_dependency WHERE job_id = ?", (job_id,))       # ses enfants, eux, gardent la trace du retrait
    return cur.rowcount == 1


def clear_queued_jobs(conn: sqlite3.Connection) -> int:
    with conn:
        cur = conn.execute("DELETE FROM job WHERE status = 'queued'")
        _forget_unrun_relaunches(conn)
        conn.execute("DELETE FROM job_dependency WHERE job_id NOT IN (SELECT job_id FROM job)")
    return cur.rowcount


def pause_requested(conn: sqlite3.Connection, job_id: str) -> bool:
    row = conn.execute(
        "SELECT pause_requested FROM job WHERE job_id = ? AND status = 'running'",
        (job_id,),
    ).fetchone()
    return bool(row and row[0])


def finish_user_stopped_job(conn: sqlite3.Connection, job_id: str) -> bool:
    """Arrêt manuel d'un job : ses runs sont refermés « failed » + `USER_STOPPED_ERROR` (l'Historique les affiche « stopped ») avec le nombre
    d'essais déjà évalués, pour que ce qui a été effectué avant l'arrêt reste lisible (essais et métriques sont déjà en base)."""
    with conn:
        cur = conn.execute(
            "UPDATE job SET status = 'error', finished_at = datetime('now'), error = ?, "
            "pause_requested = 0 WHERE job_id = ? AND status = 'running'",
            (USER_STOPPED_ERROR, job_id),
        )
        if cur.rowcount:
            try:
                _close_pauses(conn, job_id)
            except sqlite3.OperationalError:
                pass
            conn.execute(
                "UPDATE run SET status = 'failed', finished_at = datetime('now'), error = ?, "
                "n_trials = (SELECT COUNT(*) FROM trial WHERE trial.run_id = run.run_id) "
                "WHERE job_id = ? AND status = 'running'",
                (USER_STOPPED_ERROR, job_id),
            )
    return cur.rowcount == 1


def pid_alive(pid: int | None) -> bool:
    """True if a process with this pid currently exists. Never signals the
    process: on Windows `os.kill(pid, 0)` would TERMINATE it, hence the
    OpenProcess/GetExitCodeProcess query."""
    if not pid or pid <= 0:
        return False
    if os.name == "nt":
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ctypes.get_last_error() == 5  # ERROR_ACCESS_DENIED: exists, not ours
        try:
            code = wintypes.DWORD()
            ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
            return bool(ok) and code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


_CLOCK_MARGIN_S = 2.0


def worker_process_alive(pid: int | None, started_at: str | None = None) -> bool:
    """Le processus `pid` existe-t-il ET peut-il être le worker qui a pris un job à `started_at` (`YYYY-MM-DD HH:MM:SS`, UTC) ?

    `pid_alive` seul se trompe après un redémarrage du PC : le système redonne le même numéro de processus à un autre programme (un
    navigateur, par exemple), le job paraît alors vivant pour toujours, et « Arrêter » tuerait ce programme. Un worker réel est créé AVANT de
    prendre son job et pendant que la machine est allumée : une machine démarrée après la prise du job, ou un processus créé après elle,
    n'est pas lui. Sans `started_at`, retombe sur `pid_alive`."""
    if not pid_alive(pid):
        return False
    if not started_at:
        return True
    if psutil is None:
        return True
    try:
        claimed = datetime.strptime(started_at, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC).timestamp()
        if psutil.boot_time() - claimed > _CLOCK_MARGIN_S:
            return False
        return psutil.Process(pid).create_time() - claimed <= _CLOCK_MARGIN_S
    except psutil.NoSuchProcess:
        return False
    except (psutil.Error, OSError, ValueError):
        return True                                           # impossible de trancher : on ne touche à rien


def dead_running_jobs(conn: sqlite3.Connection, max_age_s: float = 3600.0) -> list[tuple[str, int]]:
    """`[(job_id, resume_count)]` des jobs « running » dont le worker n'existe plus. Sans `worker_pid` enregistré (anciennes lignes), seul l'âge
    (`max_age_s`) tranche."""
    rows = conn.execute(
        "SELECT job_id, worker_pid, started_at, resume_count, (julianday('now') - julianday(started_at)) * 86400 "
        "FROM job WHERE status = 'running'"
    ).fetchall()
    return [(job_id, resume_count or 0) for job_id, worker_pid, started_at, resume_count, age_s in rows
            if (not worker_process_alive(worker_pid, started_at) if worker_pid else (age_s or 0) > max_age_s)]


def recover_interrupted_jobs(conn: sqlite3.Connection, max_resumes: int = MAX_AUTO_RESUMES, *,
                             voluntary: bool = False) -> dict[str, list[str]]:
    """Jobs laissés « running » par un worker disparu (PC éteint, plantage, kill -9) : REMIS EN FILE pour reprise, au lieu d'être marqués en
    erreur et abandonnés. `{"requeued": [ids], "failed": [ids]}`.

    - le job repasse « queued » avec son rang d'origine (`created_at` inchangé : il repart avant les jobs créés après lui), sans pause
      demandée, `resume_count` + 1 ; son lancement suivant rejoue le même instantané de données (`worker._resume_snapshot`) et les essais Optuna
      déjà faits (`optuna.db`, étude de même nom) ;
    - ses lignes `run` encore « running » passent « failed » (`INTERRUPTED_RUN_ERROR`) : la reprise en crée de nouvelles ;
    - au-delà de `max_resumes` le job passe en erreur : un job qui tue le worker à chaque fois ne boucle pas.
    Un job dont le worker est vivant n'est jamais touché, quel que soit son âge. Idempotent : deux appels simultanés (serveur et worker) ne
    reprennent pas deux fois le même job (chaque mise à jour exige encore `status = 'running'`).

    `voluntary` : le worker a été arrêté exprès (« Arrêter PATRICK », mise à jour). Ce n'est pas un plantage : le quota `max_resumes` n'est pas
    entamé (`resume_count` vaut au moins 1, pour que la reprise rejoue le même instantané), et un run mis en pause RESTE en pause : le
    worker suivant le reprend et attend « Reprendre »."""
    out: dict[str, list[str]] = {"requeued": [], "failed": []}
    for job_id, resume_count in dead_running_jobs(conn):
        with conn:
            if voluntary:
                note = json.dumps(["[REPRISE] run interrompu par l'arrêt ou la mise à jour de PATRICK : il reprend où il en était."])
                changed = conn.execute(
                    "UPDATE job SET status = 'queued', started_at = NULL, worker_pid = NULL, phase = 'queued', progress_done = 0, "
                    "resume_count = MAX(resume_count, 1), error = NULL, log_tail = ? WHERE job_id = ? AND status = 'running'",
                    (note, job_id),
                ).rowcount
                bucket = "requeued"
            elif resume_count < max_resumes:
                note = json.dumps([f"[REPRISE] le worker précédent a disparu (arrêt du PC ou plantage) : reprise automatique n°{resume_count + 1}."])
                changed = conn.execute(
                    "UPDATE job SET status = 'queued', started_at = NULL, worker_pid = NULL, pause_requested = 0, phase = 'queued', "
                    "progress_done = 0, resume_count = ?, error = NULL, log_tail = ? WHERE job_id = ? AND status = 'running'",
                    (resume_count + 1, note, job_id),
                ).rowcount
                bucket = "requeued"
            else:
                changed = conn.execute(
                    "UPDATE job SET status = 'error', finished_at = datetime('now'), pause_requested = 0, "
                    "error = ? WHERE job_id = ? AND status = 'running'",
                    (f"worker interrupted (process died) {resume_count + 1} times: automatic resumption abandoned", job_id),
                ).rowcount
                bucket = "failed"
            if changed:
                conn.execute(
                    "UPDATE run SET status = 'failed', finished_at = datetime('now'), error = ? WHERE job_id = ? AND status = 'running'",
                    (INTERRUPTED_RUN_ERROR, job_id),
                )
                try:
                    _close_pauses(conn, job_id)
                except sqlite3.OperationalError:
                    pass
                out[bucket].append(job_id)
    return out


def reap_stale_running_jobs(conn: sqlite3.Connection, max_age_s: float = 3600.0) -> int:
    """Jobs left 'running' whose worker process no longer exists (kill -9,
    crash, power loss) are switched to error rather than left blocking the
    queue indefinitely -- as soon as the worker is gone, however recent the
    job. A job whose worker is still alive is never touched, however old: a
    reference run lasts hours, and the former "older than `max_age_s`" rule
    alone marked a live job as dead (2026-09-27, GSPC_62). `max_age_s` only
    still applies to legacy rows without a recorded `worker_pid`.
    Called at `run_worker_loop` startup, never during an ongoing execution."""
    dead = [job_id for job_id, _resume_count in dead_running_jobs(conn, max_age_s)]
    with conn:
        for job_id in dead:
            conn.execute(
                "UPDATE job SET status = 'error', finished_at = datetime('now'), "
                "error = 'worker interrupted (process died)' "
                "WHERE job_id = ? AND status = 'running'",
                (job_id,),
            )
    return len(dead)


def write_heartbeat(conn: sqlite3.Connection, pid: int) -> None:
    """Millisecond timestamp: `datetime('now')` truncates to the second while
    `worker_is_alive` reads `julianday('now')` with milliseconds, so the age
    it saw could exceed the real one by up to 1 s (a write at hh:mm:ss.95
    read 0.2 s later looked 1.15 s old) -- the source of the intermittent
    `test_heartbeat_stays_fresh_during_a_silent_phase` failure (1 s threshold)."""
    with conn:
        conn.execute(
            "INSERT INTO worker_heartbeat (id, pid, updated_at) "
            "VALUES (1, ?, strftime('%Y-%m-%d %H:%M:%f', 'now')) "
            "ON CONFLICT(id) DO UPDATE SET pid = excluded.pid, updated_at = excluded.updated_at",
            (pid,),
        )


def clear_heartbeat(conn: sqlite3.Connection, pid: int) -> bool:
    """Efface le pouls laissé par un worker qu'on vient de tuer, s'il est bien le sien (le pouls est une ligne unique : celui d'un autre
    worker vivant n'est pas touché). Sans cela il reste « frais » jusqu'à `HEARTBEAT_STALE_S` et `worker_is_alive` répond oui pour un
    processus mort : personne ne relance alors la file d'attente."""
    with conn:
        cur = conn.execute("DELETE FROM worker_heartbeat WHERE id = 1 AND pid = ?", (pid,))
    return cur.rowcount == 1


def worker_is_alive(conn: sqlite3.Connection) -> bool:
    """Un worker tient-il la file ? C'est l'existence du processus qui tranche, pas l'âge du pouls : après une veille du PC, ou quand la base
    reste verrouillée plus de 30 s, le pouls est périmé alors que le worker calcule. Le serveur en lançait alors un second (2 à 4 workers
    en même temps chaque jour du 29/11 au 11/12/2026), invisible dans l'interface. L'âge ne sert que pour une place réservée (pid 0,
    `reserve_worker`) : le worker qui démarre met quelques secondes à écrire son pouls."""
    row = conn.execute(
        "SELECT pid, updated_at, (julianday('now') - julianday(updated_at)) * 86400 "
        "FROM worker_heartbeat WHERE id = 1"
    ).fetchone()
    if row is None or row[2] is None:
        return False
    pid, updated_at, age_s = row
    if not pid or pid <= 0:
        return age_s < HEARTBEAT_STALE_S
    if age_s < HEARTBEAT_STALE_S:
        return pid_alive(pid)
    return worker_process_alive(pid, str(updated_at)[:19])          # pouls ancien : le même numéro peut être passé à un autre programme


def reserve_worker(conn: sqlite3.Connection) -> bool:
    """Réserve la place du worker (pouls au pid 0) ; False si un worker vit déjà ou si un autre appel vient de la réserver. Lecture et
    écriture dans la même transaction : plusieurs pages qui interrogent le serveur en même temps n'en lancent qu'un (le 02/12/2026, trois
    workers étaient partis dans la même seconde)."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        free = not worker_is_alive(conn)
        if free:
            conn.execute(
                "INSERT INTO worker_heartbeat (id, pid, updated_at) VALUES (1, 0, strftime('%Y-%m-%d %H:%M:%f', 'now')) "
                "ON CONFLICT(id) DO UPDATE SET pid = excluded.pid, updated_at = excluded.updated_at")
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return free
