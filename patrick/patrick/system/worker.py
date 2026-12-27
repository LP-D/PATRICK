"""`patrick` worker (Phase 3.1): a separate process that consumes the SQLite
job queue (`job`, see `tracking/jobs.py`) in a loop and runs `run_pipeline`.

Replaces execution in a thread internal to the web process (BackgroundTasks-
like, the old `webapp/run_manager.py`): killing the web process during a run
no longer loses the run, this worker (a separate process, sharing nothing
with the web process besides the SQLite database) finishes it. Automatically
relaunched by `run_manager.ensure_worker_running` on the next submission if
it's absent/dead; stops on its own after `idle_timeout` seconds with no job
to process (local single-user tool: no ghost process running forever for
nothing).
"""
from __future__ import annotations

import contextlib
import faulthandler
import json
import logging
import os
import re
import sqlite3
import sys
import threading
import time
import traceback
from collections.abc import Iterator

import numpy as np

from patrick.config.schema import RunConfig
from patrick.data.store import DataStore
from patrick.features import pool_stats
from patrick.pipeline import pause
from patrick.pipeline.engine import run_pipeline
from patrick.storage import cache_eviction
from patrick.system import awake_clock, interprocess_lock, priority, user_activity
from patrick.system.keep_awake import keep_awake
from patrick.tracking import db as trackdb
from patrick.tracking import jobs as jobs_db
from patrick.tracking import prediction_archive

logger = logging.getLogger(__name__)


class _JournalHandler(logging.Handler):
    """Le journal du worker : ses messages, et les avertissements de tout le paquet, datés, sur la sortie d'erreur du moment (`_Tee` la
    copie dans le fichier). Jamais sur la sortie standard : pendant un job elle est celle de `_ProgressCapture`, qui écrit dans la base avec
    la connexion du fil principal, alors que le fil du pouls journalise lui aussi."""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            if sys.stderr is not None:                  # None sous `pythonw`
                sys.stderr.write(self.format(record) + "\n")
        except Exception:  # noqa: BLE001 -- contrat de `logging` : une écriture ratée ne remonte pas
            self.handleError(record)


@contextlib.contextmanager
def _journal() -> Iterator[None]:
    package, level = logging.getLogger("patrick"), logger.level
    handler = _JournalHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S"))
    package.addHandler(handler)
    logger.setLevel(logging.INFO)
    try:
        yield
    finally:
        package.removeHandler(handler)
        logger.setLevel(level)


_FOLD_LINE_RE = re.compile(r"cumulative rows")
_FOLD_LINE_NUM_RE = re.compile(r":\s*(\d+)\s*cumulative")

_PHASE_MARKERS = [
    ("[FEATURES]", "features"),
    ("[SCAN]", "scan"),
    ("[BEST before Optuna]", "scan"),
    ("[OPTUNA]", "tuning"),
    ("[EXPORT]", "export"),
]

# Reinforcement learning (`rl/run.py`) : mêmes mécanismes, autres marqueurs. `[RL-PROGRESS] fait/total` compte les entraînements terminés.
_RL_PHASE_MARKERS = [
    ("[RL-DATA]", "rl_data"),
    ("[RL-TRAIN]", "rl_train"),
    ("[RL-EVAL]", "rl_eval"),
    ("[RL-SAVE]", "rl_save"),
]
_RL_PROGRESS_RE = re.compile(r"\[RL-PROGRESS\]\s*(\d+)/")

# Throttled DB writes: `run_pipeline` prints far more than one line per
# second (one per fold/trial), well beyond what's useful on the UI side, and
# every write is a SQLite transaction.
_FLUSH_THROTTLE_S = 1.0

# The web server spawns the worker with stdout/stderr on DEVNULL
# (`run_manager._spawn_worker`): without its own log file, a worker that dies
# takes its traceback with it (2026-09-27: job GSPC_61 left 'running' by a
# worker that vanished without a trace). One file per worker process, in
# `logs/` next to the tracking DB; only the most recent ones are kept.
_WORKER_LOGS_KEPT = 20

# Heartbeat period of the dedicated thread, well under
# `jobs.HEARTBEAT_STALE_S` (30s). It used to be refreshed only when the
# pipeline printed a line: during a silent phase of more than 30s
# (holdout diagnostic), the web server took the live worker for dead and
# spawned a second one (2026-09-27, GSPC_62).
_HEARTBEAT_INTERVAL_S = 5.0


# Un seul worker par base : il tient ce verrou toute sa vie, et le système le libère s'il meurt. Le délai laisse à un worker qui s'arrête
# (redémarrage entre deux runs) le temps de le rendre.
_LOCK_WAIT_S = 10.0


def worker_lock_path(db_path: str) -> str:
    return db_path + ".worker.lock"


class _HeartbeatThread(threading.Thread):
    """Keeps the worker's heartbeat fresh whatever the pipeline is doing.
    Own SQLite connection: a connection is not shared across threads."""

    def __init__(self, db_path: str, pid: int):
        super().__init__(name="patrick-worker-heartbeat", daemon=True)
        self._db_path = db_path
        self._pid = pid
        self._stopped = threading.Event()

    def run(self) -> None:
        conn = trackdb.connect(self._db_path)
        # Veille du PC : entre deux battements, l'horloge murale a avancé bien plus que l'horloge « éveillée » (`system/awake_clock.py`).
        # La période est consignée dans `machine_idle` : le chronomètre du run et les moyennes par étape ne la comptent pas.
        wall, awake = time.time(), awake_clock.awake_seconds()
        try:
            while not self._stopped.wait(_HEARTBEAT_INTERVAL_S):
                now_wall, now_awake = time.time(), awake_clock.awake_seconds()
                slept = awake_clock.suspended_between(wall, awake, now_wall, now_awake)
                wall, awake = now_wall, now_awake
                try:
                    if slept:
                        jobs_db.record_suspension(conn, now_wall - slept, now_wall)
                    jobs_db.write_heartbeat(conn, self._pid)
                except sqlite3.Error as exc:
                    logger.warning(f"[WORKER] heartbeat not written: {exc}")
        finally:
            conn.close()

    def stop(self) -> None:
        self._stopped.set()
        self.join(timeout=10)


class _Tee:
    """Duplicates a stream into the worker log file. The original stream may
    be DEVNULL (spawned worker) or a real console (`patrick worker` run by
    hand): its failures never prevent writing the log."""

    def __init__(self, stream, log):
        self._stream = stream
        self._log = log

    def write(self, text: str) -> int:
        if self._stream is not None:
            try:
                self._stream.write(text)
            except (OSError, ValueError):
                pass
        self._log.write(text)
        self._log.flush()
        return len(text)

    def flush(self) -> None:
        if self._stream is not None:
            try:
                self._stream.flush()
            except (OSError, ValueError):
                pass
        self._log.flush()

    def __getattr__(self, name):
        return getattr(self._stream if self._stream is not None else self._log, name)


def _open_worker_log(db_path: str, pid: int):
    log_dir = os.path.join(os.path.dirname(os.path.abspath(db_path)), "logs")
    os.makedirs(log_dir, exist_ok=True)
    olds = sorted(n for n in os.listdir(log_dir) if n.startswith("worker-") and n.endswith(".log"))
    for name in olds[: max(len(olds) - (_WORKER_LOGS_KEPT - 1), 0)]:
        try:
            os.remove(os.path.join(log_dir, name))
        except OSError:
            pass
    path = os.path.join(log_dir, f"worker-{time.strftime('%Y%m%d-%H%M%S')}-{pid}.log")
    return open(path, "a", encoding="utf-8", buffering=1)  # closed in run_worker_loop's finally


def _estimate_total(config: RunConfig) -> int:
    """Scan fits the progress bar and the ETA divide by. Exhaustive: every
    candidate on every fold. Staged screening: every candidate on fold 1,
    then only the finalists (per horizon and regime) on the other folds.
    Total-window screening: every candidate once on the whole out-of-sample
    window, then only the finalists on every fold."""
    candidates = (len(config.selection.n_features_grid) * len(config.sampler.candidates)
                  * (len(config.models.algos) + (1 if config.models.stacking else 0)))      # « Stacking » : un algorithme de plus
    folds = config.validation.n_wf_folds
    finalists = min(config.selection.screening_finalists_per_group, candidates)
    if config.selection.screening_mode == "total_window":
        per_group = candidates + finalists * folds        # one fit per candidate, then the finalists on every fold
    elif config.selection.screening_mode == "staged" and folds > 1:
        per_group = candidates + finalists * (folds - 1)
    else:
        per_group = candidates * folds
    return max(len(config.objective.horizons) * len(config.objective.regimes) * per_group, 1)


class _ProgressCapture:
    """Redirects stdout to the worker's output + persists progress/logs to
    the database. It also refreshes the heartbeat, but only when the
    pipeline prints: silent phases are covered by `_HeartbeatThread`."""

    def __init__(self, conn, job_id: str, pid: int, phase_markers=None, progress_pattern=None, first_phase: str = "ingestion"):
        self._conn = conn
        self._job_id = job_id
        self._pid = pid
        self._markers = phase_markers or _PHASE_MARKERS
        self._progress_re = progress_pattern
        # The stream in place before the capture (the worker log's tee), not
        # `sys.__stdout__`, so that the pipeline output also reaches the log.
        self._out = sys.stdout
        self._buffer = ""
        self._log_lines: list[str] = []
        self._phase = first_phase
        self._phase_started = time.time()      # début de l'étape en cours (epoch) : `job_phase_timing` au changement d'étape
        self._progress_done = 0
        self._last_flush = 0.0

    def write(self, text: str) -> int:
        self._out.write(text)
        self._buffer += text
        while "\n" in self._buffer:
            line, self._buffer = self._buffer.split("\n", 1)
            if line.strip():
                self._handle_line(line)
        return len(text)

    def flush(self) -> None:
        self._out.flush()

    def _handle_line(self, line: str) -> None:
        while jobs_db.pause_requested(self._conn, self._job_id):
            time.sleep(0.5)
        self._log_lines.append(line)
        for marker, phase in self._markers:
            if marker in line:
                if phase != self._phase:
                    self._close_phase()
                    self._phase = phase
                break
        if self._progress_re is not None:
            m = self._progress_re.search(line)
            if m:
                self._progress_done = max(self._progress_done, int(m.group(1)))
        elif _FOLD_LINE_RE.search(line):
            m = _FOLD_LINE_NUM_RE.search(line)
            if m:
                self._progress_done = max(self._progress_done, int(m.group(1)))
        now = time.monotonic()
        if now - self._last_flush >= _FLUSH_THROTTLE_S:
            self._flush(now)

    def _flush(self, now: float) -> None:
        self._last_flush = now
        try:
            jobs_db.update_job_progress(
                self._conn, self._job_id, phase=self._phase,
                progress_done=self._progress_done, log_tail=self._log_lines[-200:],
            )
            jobs_db.write_heartbeat(self._conn, self._pid)
        except sqlite3.Error as exc:
            # Progress display only: a busy database must not abort a
            # multi-hour run (2026-09-27: a "database is locked" here killed
            # two workers mid-run). The next flush retries.
            self._out.write(f"[WORKER] progress not saved ({exc}), will retry\n")

    def _close_phase(self) -> None:
        """Consigne l'étape qui se termine (moyennes par étape de `tracking/eta.py`) ; une base occupée n'interrompt jamais le calcul."""
        now = time.time()
        try:
            jobs_db.record_job_phase(self._conn, self._job_id, self._phase, self._phase_started, now)
        except sqlite3.Error as exc:
            self._out.write(f"[WORKER] phase timing not saved ({exc})\n")
        self._phase_started = now

    def final_flush(self) -> None:
        self._close_phase()
        self._flush(time.monotonic())


def _to_native(obj):
    """Recursively converts numpy.int64/float64/bool_/NaN/±inf (from pandas
    DataFrames) into native, STRICT-JSON-serializable Python types: ±inf
    (e.g. a Diebold-Mariano statistic on a constant nonzero loss
    differential) would otherwise be written as `Infinity`, which the
    browser's `JSON.parse` rejects."""
    if isinstance(obj, dict):
        return {k: _to_native(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_to_native(v) for v in obj]
    if isinstance(obj, np.generic):
        obj = obj.item()
    if isinstance(obj, float) and not np.isfinite(obj):
        return None
    return obj


def _summarize_result(config: RunConfig, result: dict) -> dict:
    """Builds a JSON-serializable summary + the list of exported artifacts
    (found by naming convention, `run_pipeline` does not return these paths
    directly, except `model_path`)."""
    out_dir = config.output.dir
    name = config.name

    leaderboard_df = result["leaderboard"]
    tuned_df = result["tuned"]

    artifacts = {}

    def _add(key: str, path: str) -> None:
        if path and os.path.exists(path):
            artifacts[key] = path

    _add("leaderboard_csv", os.path.join(out_dir, f"{name}_leaderboard.csv"))
    _add("leaderboard_xlsx", os.path.join(out_dir, f"{name}_leaderboard.xlsx"))
    _add("tuned_csv", os.path.join(out_dir, f"{name}_tuned.csv"))
    model_path = result.get("model_path")
    if model_path:
        _add("best_model", model_path)
        _add("best_model_meta", model_path[: -len(".joblib")] + "_meta.json")
    # Fix report [per-horizon export]: `run_pipeline` now exports one model
    # per horizon with a valid result (`result["model_paths"]`), not just
    # `model_path` (kept above, unchanged, for backward compatibility --
    # still the global winner's own file). Exposed here under per-horizon
    # keys so a multi-horizon run's OTHER horizons are downloadable too,
    # through the same generic `/runs/{run_id}/download/{artifact}` route
    # (no new route needed, `download_artifact` already looks artifacts up
    # by key).
    for horizon, h_model_path in (result.get("model_paths") or {}).items():
        if h_model_path == model_path:
            continue  # already exposed as "best_model" above, avoid a duplicate download link
        _add(f"best_model_h{horizon}", h_model_path)
        _add(f"best_model_meta_h{horizon}", h_model_path[: -len(".joblib")] + "_meta.json")

    top_rows = []
    if len(leaderboard_df):
        top_rows = (
            leaderboard_df.sort_values("F1_dir", ascending=False, kind="mergesort")
            .head(100)
            .to_dict(orient="records")
        )

    return _to_native({
        "n_evaluations": len(leaderboard_df),
        "n_tuned_evaluations": len(tuned_df),
        "top_rows": top_rows,
        "leaderboard_columns": list(leaderboard_df.columns) if len(leaderboard_df) else [],
        "best_before_tuning": result.get("best_before_tuning"),
        "final_best": result.get("final_best"),
        "elapsed_s": result.get("elapsed_s"),
        "artifacts": artifacts,
        "holdout": result.get("holdout"),
        "diebold_mariano": result.get("diebold_mariano"),
        "cumulative_trials": result.get("cumulative_trials"),
        "pbo": result.get("pbo"),
        "champions": {str(h): d for h, d in (result.get("champions") or {}).items()},
        "kpi_summary": result.get("kpi_summary"),
    })


def _run_one_rl_job(conn, job: dict, pid: int, raw_config: dict) -> None:
    """Job de reinforcement learning : même file, même suivi d'avancement, autre moteur (`rl/run.py`)."""
    from patrick.rl.config import RLRunConfig
    from patrick.rl.run import run_rl

    job_id = job["job_id"]
    config = RLRunConfig.model_validate(raw_config)
    jobs_db.update_job_progress(conn, job_id, phase="rl_data", progress_done=0,
                                progress_total=max(config.rl.n_folds * config.rl.n_seeds, 1), log_tail=[])
    capture = _ProgressCapture(conn, job_id, pid, phase_markers=_RL_PHASE_MARKERS, progress_pattern=_RL_PROGRESS_RE, first_phase="rl_data")
    old_stdout = sys.stdout
    sys.stdout = capture
    try:
        with keep_awake():
            result = run_rl(config, store=DataStore(), db_path=trackdb.default_db_path(), job_id=job_id)
    except Exception as exc:  # noqa: BLE001 -- job boundary: any failure is recorded on the job, the worker keeps running
        sys.stdout = old_stdout
        traceback.print_exc()
        capture.final_flush()
        jobs_db.finish_job(conn, job_id, "error", error=f"{type(exc).__name__}: {exc}")
        return
    sys.stdout = old_stdout
    capture.final_flush()
    jobs_db.finish_job(conn, job_id, "done", result_json=json.dumps(_to_native(result)))


def _pause_gate(conn, job_id: str):
    """Porte de `pipeline.pause` : attend tant que la pause du job est demandée (consultée au plus toutes les 0,5 s, une erreur de base
    n'interrompt jamais un calcul)."""
    last = [0.0]

    def gate() -> None:
        if time.monotonic() - last[0] < 0.5:
            return
        try:
            while jobs_db.pause_requested(conn, job_id):
                time.sleep(0.5)
            user_activity.wait_until_quiet(conn, job_id)      # OP16 : quelqu'un se sert du PC (réglage, désactivé par défaut)
        except sqlite3.Error:
            pass
        last[0] = time.monotonic()

    return gate


def _resume_snapshot(conn, job_id: str, resume_count: int) -> str | None:
    """Instantané de données du dernier lancement interrompu d'un job repris : la reprise rejoue EXACTEMENT les mêmes données (comme
    `patrick resume`), jamais un millésime FRED ou une révision Yahoo plus récents que les essais déjà faits."""
    if not resume_count:
        return None
    row = conn.execute("SELECT snapshot_id FROM run WHERE job_id = ? AND error = ? ORDER BY started_at DESC, rowid DESC LIMIT 1",
                       (job_id, jobs_db.INTERRUPTED_RUN_ERROR)).fetchone()
    return row[0] if row else None


def _resume_config(conn, job_id: str, snapshot_id: str | None) -> str | None:
    """Configuration ENREGISTRÉE du lancement interrompu (celle que `run_pipeline` a complétée : règle de séance, version de méthode...),
    comme `patrick resume` : la reprise garde la même empreinte, donc ses études Optuna et ses points de reprise du scan (A14)."""
    if snapshot_id is None:
        return None
    row = conn.execute("SELECT config_json FROM run WHERE job_id = ? AND snapshot_id = ? AND error = ? ORDER BY started_at DESC, rowid DESC "
                       "LIMIT 1", (job_id, snapshot_id, jobs_db.INTERRUPTED_RUN_ERROR)).fetchone()
    return row[0] if row and row[0] else None


def _run_pipeline_for_job(config: RunConfig, job_id: str, snapshot_id: str | None) -> dict:
    """`run_pipeline` d'un job ; une reprise dont l'instantané a disparu du magasin (cache purgé) repart sur les données du jour plutôt
    que d'échouer : les essais Optuna déjà faits sont repris dans les deux cas."""
    try:
        return run_pipeline(config, store=DataStore(), db_path=trackdb.default_db_path(), job_id=job_id, snapshot_id=snapshot_id)
    except FileNotFoundError:
        if snapshot_id is None:
            raise
        # `print` voulu : le job est en cours, la ligne doit aller dans son suivi à l'écran (`_ProgressCapture`)
        print(f"[REPRISE] instantané {snapshot_id} introuvable : reprise sur les données du jour (essais Optuna déjà faits conservés).")
        return run_pipeline(config, store=DataStore(), db_path=trackdb.default_db_path(), job_id=job_id, snapshot_id=None)


def _run_one_job(conn, job: dict, pid: int) -> None:
    job_id = job["job_id"]
    raw_config = json.loads(job["config_json"])
    gate = _pause_gate(conn, job_id)
    pause.set_hook(gate)
    try:
        if job.get("pause_requested"):                    # run en pause repris après un arrêt voulu : il attend « Reprendre » avant tout calcul
            jobs_db.set_job_paused(conn, job_id, True)    # rouvre la période de pause : elle n'entre pas dans la durée du run
            gate()
        _run_claimed_job(conn, job, pid, raw_config)
    except Exception as exc:  # noqa: BLE001 -- job boundary: a config that no longer validates fails THIS job, never the worker (it would die on it, again after each resumption)
        traceback.print_exc()
        jobs_db.finish_job(conn, job_id, "error", error=f"{type(exc).__name__}: {exc}")
    finally:
        pause.set_hook(None)


def _run_claimed_job(conn, job: dict, pid: int, raw_config: dict) -> None:
    job_id = job["job_id"]
    if raw_config.get("kind") == "rl":
        _run_one_rl_job(conn, job, pid, raw_config)
        return
    config = RunConfig.model_validate(raw_config)
    snapshot_id = _resume_snapshot(conn, job_id, int(job.get("resume_count") or 0))
    stored = _resume_config(conn, job_id, snapshot_id)
    if stored is not None:
        config = RunConfig.from_stored_json(stored)
    if job.get("resume_count"):
        on_snapshot = f" sur l'instantané {snapshot_id}" if snapshot_id else ""
        logger.info(f"[REPRISE] job {job_id}, reprise automatique n°{job['resume_count']}{on_snapshot}.")
    jobs_db.update_job_progress(
        conn, job_id, phase="ingestion", progress_done=0,
        progress_total=_estimate_total(config), log_tail=[],
    )
    capture = _ProgressCapture(conn, job_id, pid)
    old_stdout = sys.stdout
    sys.stdout = capture
    try:
        with keep_awake():
            result = _run_pipeline_for_job(config, job_id, snapshot_id)
    except Exception as exc:  # noqa: BLE001 -- job boundary: any pipeline failure is recorded on the job, the worker keeps running
        sys.stdout = old_stdout
        traceback.print_exc()  # full traceback in the worker log; the job only keeps the message
        capture.final_flush()
        jobs_db.finish_job(conn, job_id, "error", error=f"{type(exc).__name__}: {exc}")
        return
    sys.stdout = old_stdout
    capture.final_flush()
    summary = _summarize_result(config, result)
    jobs_db.finish_job(conn, job_id, "done", result_json=json.dumps(summary))
    _tidy_storage(conn, job_id)


def _tidy_storage(conn, job_id: str) -> None:
    """Entretien de fin de job (ADR 0009), après que le job est marqué terminé : prédictions de scan des essais hors tête archivées en
    Parquet, cache de variables ramené sous son plafond, entrées anciennes du cache de volatilité retirées. Ne fait jamais échouer le worker."""
    results = prediction_archive.archive_job_runs(conn, job_id)
    rows = sum(r["rows"] for r in results)
    if rows:
        logger.info(f"[ARCHIVE] {rows} lignes de prédictions de scan archivées ({sum(r['trials'] for r in results)} essais hors tête).")
    try:
        line = pool_stats.take_and_record("worker")
        if line:
            logger.info(f"[CACHE] {line}")
    except Exception as exc:  # noqa: BLE001 -- mesure : jamais bloquante
        logger.warning(f"[CACHE] mesure des pools non écrite : {type(exc).__name__}: {exc}")
    try:
        evicted = cache_eviction.evict_feature_cache()
        if evicted["removed_files"]:
            logger.info(f"[CACHE] cache de variables ramené sous son plafond : {evicted['removed_files']} fichiers retirés.")
    except Exception as exc:  # noqa: BLE001 -- l'éviction est de l'entretien : elle ne doit jamais faire échouer un worker
        logger.warning(f"[CACHE] éviction non faite : {type(exc).__name__}: {exc}")
    try:
        removed = cache_eviction.evict_vol_cache(conn)
        if removed:
            logger.info(f"[CACHE] cache de volatilité : {removed} entrées de snapshots de plus de {cache_eviction.vol_cache_keep_days()} jours retirées "
                  "(le fichier de la base ne rétrécit que par `patrick storage vacuum`).")
    except Exception as exc:  # noqa: BLE001 -- idem : jamais d'échec du worker pour de l'entretien
        logger.warning(f"[CACHE] éviction du cache de volatilité non faite : {type(exc).__name__}: {exc}")
    refresh_planner_stats(conn)


PLANNER_ANALYSIS_LIMIT = 400


def refresh_planner_stats(conn) -> bool:
    """Statistiques du planificateur SQLite tenues à jour à chaque fin de job : `ensure_planner_stats` ne les calcule qu'une fois (base
    sans `sqlite_stat1`), mais un job ajoute des dizaines de milliers de lignes et des statistiques périmées ramènent les mauvais plans
    (190 s au lieu de 0,03 s le 07/11). `PRAGMA optimize` ne ré-analyse que les tables qui ont beaucoup changé, échantillonnées à
    `PLANNER_ANALYSIS_LIMIT` lignes par index : une fraction de seconde, jamais un VACUUM ni une suppression. Ne fait jamais échouer le worker."""
    try:
        conn.execute(f"PRAGMA analysis_limit = {PLANNER_ANALYSIS_LIMIT}")
        conn.execute("PRAGMA optimize")
        conn.execute("PRAGMA analysis_limit = 0")
        trackdb.realistic_split_stat(conn)          # l'échantillonnage replafonne `idx_pred_split` à ~1 000 lignes par échantillon
        return True
    except sqlite3.Error as exc:
        logger.warning(f"[DB] statistiques du planificateur non rafraîchies : {type(exc).__name__}: {exc}")
        return False


def run_worker_loop(poll_interval: float = 1.0, idle_timeout: float = 600.0) -> None:
    """Main loop: claims the next queued job and runs it, in a loop, until
    `idle_timeout` seconds pass with no job available (the worker then
    stops on its own; `run_manager.ensure_worker_running` relaunches one on
    the next submission).

    Everything the worker prints -- and its traceback if it dies -- also goes
    to its own log file (`logs/` next to the DB, see `_open_worker_log`). An
    abrupt end of that file, without the final `[WORKER] exit` line, means
    the process was killed from outside.

    Un seul worker par base (`worker_lock_path`) : un second s'arrête aussitôt, au lieu de prendre des jobs à côté du premier."""
    db_path = trackdb.default_db_path()
    with _journal():
        try:
            with interprocess_lock.file_lock(worker_lock_path(db_path), timeout_s=_LOCK_WAIT_S):
                _run_only_worker(db_path, poll_interval, idle_timeout)
        except interprocess_lock.LockTimeout:
            logger.info("[WORKER] un autre worker tient déjà la file : arrêt.")


def _run_only_worker(db_path: str, poll_interval: float, idle_timeout: float) -> None:
    pid = os.getpid()
    # L'entraînement passe après la navigation dans l'app : priorité basse (processeur et disque), héritée par les processus de calcul qu'il lance.
    priority_set = priority.lower_for_training()
    log = _open_worker_log(db_path, pid)
    old_stdout, old_stderr = sys.stdout, sys.stderr
    faulthandler_was_enabled = faulthandler.is_enabled()
    sys.stdout, sys.stderr = _Tee(old_stdout, log), _Tee(old_stderr, log)
    faulthandler.enable(file=log, all_threads=True)  # native crashes (C extensions) too
    heartbeat = _HeartbeatThread(db_path, pid)
    heartbeat.start()
    logger.info(f"[WORKER] priority: {priority_set or 'unchanged'}")
    try:
        _worker_loop(pid, db_path, poll_interval, idle_timeout)
    except BaseException:
        log.write(f"[WORKER] died (pid={pid}):\n{traceback.format_exc()}")
        raise
    finally:
        heartbeat.stop()
        _give_up_heartbeat(db_path, pid)
        log.write(f"[WORKER] exit (pid={pid}) {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
        sys.stdout, sys.stderr = old_stdout, old_stderr
        faulthandler.disable()
        if faulthandler_was_enabled:
            try:
                faulthandler.enable(file=sys.__stderr__)
            except (AttributeError, OSError, ValueError):
                pass
        log.close()


def _give_up_heartbeat(db_path: str, pid: int) -> None:
    """Le worker s'en va : son pouls ne doit pas retenir la file (best-effort, une base occupée n'empêche pas de partir)."""
    try:
        conn = trackdb.connect(db_path)
        try:
            jobs_db.clear_heartbeat(conn, pid)
        finally:
            conn.close()
    except (sqlite3.Error, OSError) as exc:
        logger.warning(f"[WORKER] heartbeat not cleared: {exc}")


def _leaves_for_update(conn, pid: int, watch) -> bool:
    """Entre deux runs : une nouvelle version attend-elle ? Alors l'assistant de relance est lancé et le worker doit s'arrêter : l'assistant
    attend sa fin, met à jour et relance le serveur (ou un worker seul si PATRICK est fermé), et la file reprend avec le nouveau code.

    Deux origines : une demande (« à la fin du run en cours », Réglages ou lancement de PATRICK pendant un run), ou `watch`, qui
    surveille la version validée. Sans demande, une file vide avec PATRICK ouvert est laissée au serveur (`webapp/auto_update.py`) :
    quelqu'un regarde peut-être le résultat du run qui vient de finir."""
    from patrick.desktop import prefs, runtime
    from patrick.desktop import update as app_update
    try:
        requested = app_update.pending() is not None
        if not requested:
            found = watch.due()
            if found is None or app_update.auto_blocker():
                return False
            if not jobs_db.list_queued_job_ids(conn) and runtime.port_open(prefs.get_port()):
                return False
        app_update.clear_pending()
        logger.info(f"[WORKER] mise à jour {'demandée' if requested else 'disponible'} : arrêt du worker pour l'appliquer ; la file reprend ensuite.")
        app_update.spawn_after_worker(pid)
        return True
    except (OSError, sqlite3.Error) as exc:
        logger.warning(f"[WORKER] mise à jour non lancée : {exc}")
        return False


def _worker_loop(pid: int, db_path: str, poll_interval: float, idle_timeout: float) -> None:
    conn = trackdb.connect(db_path)
    recovered = jobs_db.recover_interrupted_jobs(conn)
    if recovered["requeued"]:
        logger.warning(f"[WORKER] {len(recovered['requeued'])} 'running' job(s) left by a dead worker -> requeued for resumption.")
    if recovered["failed"]:
        logger.warning(f"[WORKER] {len(recovered['failed'])} 'running' job(s) abandoned after too many interruptions -> error.")
    n_reaped_runs = trackdb.reap_orphaned_runs(conn)
    if n_reaped_runs:
        logger.warning(f"[WORKER] {n_reaped_runs} 'running' run(s) orphaned by a previous worker -> failed.")
    jobs_db.write_heartbeat(conn, pid)
    idle_since = time.monotonic()
    logger.info(f"[WORKER] started (pid={pid}, db={db_path})")
    from patrick.desktop import update as app_update
    from patrick.system import class_budget, queue_hold
    watch = app_update.RestartWatch()
    gate = class_budget.Gate(time.monotonic)
    while True:
        if queue_hold.held():                         # FO26 : file retenue jusqu'à l'heure choisie ; l'inactivité ne compte pas
            if _leaves_for_update(conn, pid, watch):
                return
            jobs_db.write_heartbeat(conn, pid)
            idle_since = time.monotonic()
            time.sleep(max(poll_interval, 5.0))
            continue
        blocked = gate.blocked(conn)                  # IM25 : classes d'actifs qui ont consommé leurs heures de la semaine
        job = jobs_db.claim_next_job(conn, pid, blocked)
        if job is None:
            jobs_db.write_heartbeat(conn, pid)
            if jobs_db.startable_later(conn, blocked):          # même attente qu'une file retenue : la suite part lundi, ou budget relevé
                if _leaves_for_update(conn, pid, watch):
                    return
                idle_since = time.monotonic()
                time.sleep(max(poll_interval, 5.0))
                continue
            if time.monotonic() - idle_since > idle_timeout:
                logger.info(f"[WORKER] idle for {idle_timeout:.0f}s, stopping (pid={pid}).")
                return
            time.sleep(poll_interval)
            continue
        idle_since = time.monotonic()
        logger.info(f"[WORKER] job {job['job_id']} claimed")
        _run_one_job(conn, job, pid)
        gate.refresh()
        finished = jobs_db.get_job(conn, job["job_id"]) or {}
        logger.info(f"[WORKER] job {job['job_id']} finished: {finished.get('status')}")
        if _leaves_for_update(conn, pid, watch):      # ce run a fini sur la version qui l'a commencé
            return
