"""Phase 7 (interface) -- READ-ONLY queries for browsing the history of runs
already persisted in the database: no new model computation, no influence on
a run in progress. Serves `webapp/app.py` (`/runs`, `/runs/{id}`,
`/targets/{ticker}`, `/universe`, `/` -- Phase 8 synthesis) -- the same
validity components (PBO, Diebold-Mariano, FDR, feature stability, holdout
diagnostic) as `tracking/report.py`/`tracking/stats.py`, never reimplemented:
recomputed on the fly on request (no cache), so always up to date with the
target's latest run -- unlike `report.py`, which can only display
holdout/DM/PBO for a run launched from the web interface (a limitation of
the `job.result_json` mechanism), these queries also work for a CLI
`patrick run`/`patrick resume`: `dm_result` (migration 0009) and
`fold_metric[split='holdout']` are written by `pipeline/engine.py`
independently of any `job_id`.
"""
from __future__ import annotations

import html
import json
import sqlite3
from datetime import UTC, date, datetime, timedelta

import numpy as np

from patrick.config import defaults as D
from patrick.config.target_label import is_value_label
from patrick.config.targets import is_withdrawn_target
from patrick.data import quality as quality_module
from patrick.selection import stability as stability_module
from patrick.tracking import champions as trackchampions
from patrick.tracking import class_balance, live_rows, method_tags
from patrick.tracking import db as trackdb
from patrick.tracking import holdout_diagnostic as trackholdout
from patrick.tracking import stats as trackstats
from patrick.tracking.prediction_archive import live_index_hint
from patrick.tracking.run_queries import dm_reading
from patrick.validation import metric_panel, suspicion
from patrick.validation.cpcv import n_paths as cpcv_n_paths
from patrick.validation.cpcv import path_performance_distribution

# Direction encoding of the 4-class (direction x amplitude) target scheme --
# same convention as `validation.metrics._DIR_MAP` (not imported: that name
# is underscore-private to that module, and this is a 4-entry labeling fact,
# not logic worth coupling two modules over).
_CLASS_DIRECTION = {0: "DOWN", 1: "DOWN", 2: "UP", 3: "UP"}
_CLASS_AMPLITUDE = {0: "FORT", 1: "FAIBLE", 2: "FAIBLE", 3: "FORT"}
_MIN_DIRECTION_SAMPLES = 10  # same threshold as metrics.py's own FORT/FAIBLE breakdown

# Phase 3 (suivi prediction -> realise). Window = number of most-recent
# `split='live'` predictions WITH A KNOWN OUTCOME (`y_true IS NOT NULL`)
# used per (target, horizon) -- not a calendar window, see
# `live_hit_rate_by_target_and_horizon`'s docstring for why. Warning
# threshold = worse than random chance on a binary directional call (a
# hit rate below 0.5 is exactly the point at which the model's live
# direction calls stop beating a coin flip); gated behind
# `_MIN_DIRECTION_SAMPLES` (reused from the direction-metrics functions
# above) so a handful of unlucky calls does not trip the badge.
LIVE_HIT_RATE_WINDOW = 30
LIVE_HIT_RATE_WARNING_THRESHOLD = 0.5
# Nombre de signaux jugés rappelés dans le journal de la bulle de /predictions (`live_class_tally_by_target_and_horizon`).
LIVE_JOURNAL_SIZE = 5

# flexibility-gaps Gap 2: single source for the Diebold-Mariano ok/warning
# significance threshold shown on `/predictions` and
# `/runs/{run_id}/detail` (`predictions.html`/`run_detail.html`) -- both
# templates used to hardcode the literal `0.05` independently; both now
# receive `dm_significance_alpha` from their route (`webapp/app.py`,
# overridable via `?dm_alpha=`) sourced from this one constant. Conventional
# 5% significance level for a single hypothesis test -- distinct from
# `fdr_alpha` (default 0.10) on `run_detail`/`target_detail`/
# `station_verdict` below: that one corrects the OVERALL false-discovery
# rate across many targets tested at once, this one is the per-(target,
# horizon) DM test's own uncorrected significance cutoff.
DM_SIGNIFICANCE_ALPHA = 0.05


def precision_recall_fscore_support(*args, **kwargs):
    """`sklearn.metrics.precision_recall_fscore_support`, importé à la première utilisation : sklearn coûte ~1 s à l'import
    et le serveur web ne s'en sert qu'à l'affichage des métriques par direction (démarrage de l'application)."""
    from sklearn.metrics import precision_recall_fscore_support as impl
    return impl(*args, **kwargs)


def _config_field(config_json: str | None, *path, default=None):
    if not config_json:
        return default
    try:
        node = json.loads(config_json)
    except (TypeError, ValueError):
        return default
    for key in path:
        if not isinstance(node, dict):
            return default
        node = node.get(key)
    return node if node is not None else default


def _run_scheme(config_json: str | None) -> str:
    return _config_field(config_json, "validation", "scheme", default="walkforward")


def _run_name(config_json: str | None) -> str | None:
    """Security (stored XSS) -- `name` comes straight from `config_json`,
    unsanitized for a run started via CLI (see `webapp/templates/
    _components.html::data_table`'s docstring): escaped here, the single
    place every caller (`list_runs`/`target_detail`/`run_detail`) reads it
    from, since those callers' own output feeds table cells rendered
    without escaping (`{{ cell | safe }}`)."""
    name = _config_field(config_json, "name")
    return html.escape(name) if isinstance(name, str) else name


def _best_trial_id(conn: sqlite3.Connection, run_id: str) -> int | None:
    row = conn.execute(
        "SELECT trial_id FROM trial WHERE run_id = ? AND is_best = 1 LIMIT 1", (run_id,)
    ).fetchone()
    return row[0] if row else None


def _avg_metric(conn: sqlite3.Connection, trial_id: int, splits: tuple[str, ...],
                 metric: str = "F1_dir") -> float | None:
    placeholders = ",".join("?" for _ in splits)
    row = conn.execute(
        f"SELECT AVG(value) FROM fold_metric WHERE trial_id = ? AND split IN ({placeholders}) "
        "AND metric = ?",
        (trial_id, *splits, metric),
    ).fetchone()
    return row[0] if row and row[0] is not None else None


# Display order of the fold-level metrics: the metric panel first (ADR 0023: AUC_dir, Brier_up, MCC_4cls, Acc_dir_p), then the rest by family.
METRIC_ORDER = (*metric_panel.PANEL_KEYS, "F1_dir_p", "ECE_up", "ECE_up_q", "RPS_4cls", "LogLoss_4cls", "AUC_ovr_4cls", "BalAcc_4cls", "Acc_dir", "F1_dir", "F1_4cls",
                "F1_DOWN_FORT", "F1_UP_FORT")
N_HEADLINE = len(metric_panel.PANEL_KEYS)
SPLIT_ORDER = ("test", "test_path", "holdout", "valid")


def evaluation_sizes(conn: sqlite3.Connection, trial_id: int, horizon: int) -> dict:
    """Combien de lignes et de plis soutiennent les métriques d'un essai, par échantillon (`test`, `holdout`) : `n` lignes évaluées, `n_eff` leur
    nombre effectif, `folds` plis. Des étiquettes à `horizon` jours se recouvrent (la ligne d et la ligne d+1 partagent h-1 jours de rendement) :
    n lignes valent à peu près n / h observations indépendantes ; un score sur 300 lignes à h = 20 repose sur ~15 observations."""
    out: dict = {}
    # `+split` : sans lui SQLite choisit `idx_pred_split` (toutes les lignes `test` de tous les essais, 190 s mesurées le 07/11/2026 sur 71 Go) au lieu
    # de la clé primaire (`trial_id = ?`, 0,03 s) ; ce run_detail est appelé pour chaque run par le conseiller de relancement (519 cibles).
    for split, n in conn.execute("SELECT split, COUNT(*) FROM prediction WHERE trial_id = ? AND +split IN ('test', 'holdout') GROUP BY split",
                                 (trial_id,)):
        out[split] = {"n": n, "n_eff": max(1, round(n / max(horizon, 1))), "folds": 0}
    if "test" in out:
        out["test"]["folds"] = conn.execute("SELECT COUNT(DISTINCT fold_index) FROM fold_metric WHERE trial_id = ? AND split = 'test' "
                                            "AND metric = 'F1_dir'", (trial_id,)).fetchone()[0]
    return out


def _headline_for_trial(conn: sqlite3.Connection, trial_id: int) -> dict:
    """`{"test": {metric: value}, "holdout": {...}}` of one trial for `trackdb.HEADLINE_METRICS` (the metric panel first) -- what every
    list and card shows first."""
    out: dict[str, dict[str, float]] = {}
    for split in ("test", "test_path", "holdout"):
        for metric in trackdb.HEADLINE_METRICS:
            value = _avg_metric(conn, trial_id, (split,), metric)
            if value is not None:
                out.setdefault("holdout" if split == "holdout" else "test", {})[metric] = value
    return out


def fold_metrics(conn: sqlite3.Connection, trial_id: int) -> list[dict]:
    """Every metric of one trial, fold by fold, one block per evaluation split (`test` walk-forward folds or `test_path`
    CPCV paths, then the terminal `holdout`, then the inner `valid` folds):
    `[{split, metrics: [names, AUC then F1 first], folds: [{fold, vals: {metric: v}}], mean: {metric: v}}]`."""
    by_split: dict[str, dict[int, dict[str, float]]] = {}
    for split, fold, metric, value in conn.execute(
            "SELECT split, fold_index, metric, value FROM fold_metric WHERE trial_id = ? "
            "AND split IN ('test', 'test_path', 'holdout', 'valid')", (trial_id,)):
        by_split.setdefault(split, {}).setdefault(int(fold), {})[metric] = value
    blocks = []
    for split in SPLIT_ORDER:
        folds = by_split.get(split)
        if not folds:
            continue
        names = sorted({m for v in folds.values() for m in v},
                       key=lambda m: (METRIC_ORDER.index(m) if m in METRIC_ORDER else len(METRIC_ORDER), m))
        mean = {m: sum(v[m] for v in folds.values() if m in v) / max(1, sum(1 for v in folds.values() if m in v))
                for m in names}
        blocks.append({"split": split, "metrics": names, "mean": mean,
                       "folds": [{"fold": k, "vals": folds[k]} for k in sorted(folds)]})
    return blocks


def _dm_result_for_run(conn: sqlite3.Connection, run_id: str, kind: str = "class_specific") -> dict | None:
    """Phase X5 (migration 0010): a walk-forward run now has TWO `dm_result`
    rows (class_specific + common) -- `kind` selects which one,
    `"class_specific"` by default (the MAIN result shown everywhere except
    on explicit request for the common comparison)."""
    row = conn.execute(
        "SELECT baseline, dm_stat, p_value, computed_at, sample, n_obs, gw_stat, gw_p_value, gw_slope FROM dm_result "
        "WHERE run_id = ? AND kind = ?",
        (run_id, kind),
    ).fetchone()
    if row is None:
        return None
    return dm_reading(baseline=row[0], dm_stat=row[1], p_value=row[2], computed_at=row[3], sample=row[4], n_obs=row[5],
                      gw_stat=row[6], gw_p_value=row[7], gw_slope=row[8])


def min_backtest_for_run(conn: sqlite3.Connection, trial_id: int, target: str, horizon: int, run_id: str) -> dict | None:
    """I39 : `{"n_trials", "effective", "years_needed", "years_tested", "short"}`. Le nombre d'essais est le compteur cumulé de la cible
    (ramené au nombre effectif, Li et Ji, quand il est mesuré) ; la période testée va de la première à la dernière prédiction de test
    de l'essai (plis walk-forward)."""
    from patrick.validation.history_length import minimum_backtest_length

    n = trackstats.count_cumulative_trials(conn, target, horizon)
    if not n:
        return None
    eff = trackstats.effective_cumulative_trials(conn, target, horizon, run_id)
    used = int(eff["effective"]) if eff and eff.get("ratio") is not None else int(n)
    first, last = conn.execute("SELECT MIN(ts), MAX(ts) FROM prediction INDEXED BY sqlite_autoindex_prediction_1 "
                               "WHERE trial_id = ? AND split = 'test'", (trial_id,)).fetchone()
    years = None
    if first and last:
        years = round((date.fromisoformat(str(last)[:10]) - date.fromisoformat(str(first)[:10])).days / 365.25, 2)
    needed = minimum_backtest_length(max(used, 1))
    return {"n_trials": int(n), "effective": used, "years_needed": needed, "years_tested": years,
            "short": years is not None and years < needed}


def holdout_statistics(conn: sqlite3.Connection, trial_id: int, horizon: int) -> dict[str, dict]:
    """I13 et I38 sur les prédictions du holdout (chemin principal) de l'essai, dans l'ordre du temps : `{"holdout_ci":
    metric_panel.bootstrap_intervals(...), "holdout_placebo": placebo.block_permutation(...)}` (dictionnaires vides sans holdout)."""
    from patrick.validation import metric_panel, placebo

    rows = conn.execute(
        "SELECT y_true, y_pred, p_up FROM prediction INDEXED BY sqlite_autoindex_prediction_1 "
        "WHERE trial_id = ? AND split = 'holdout' AND path_id = -1 AND y_true IS NOT NULL ORDER BY ts", (trial_id,)).fetchall()
    if not rows:
        return {"holdout_ci": {}, "holdout_placebo": {}}
    y_true = [r[0] for r in rows]
    y_pred = [r[1] for r in rows]
    p_up = None if all(r[2] is None for r in rows) else [np.nan if r[2] is None else r[2] for r in rows]
    return {"holdout_ci": metric_panel.bootstrap_intervals(y_true, y_pred, p_up, horizon=horizon),
            "holdout_placebo": placebo.block_permutation(y_true, y_pred, p_up, horizon=horizon)}


def phase_breakdown_for_run(conn: sqlite3.Connection, run_id: str) -> dict:
    """P8.2 perf instrumentation -- wall-time breakdown for one run_id from
    `run_phase_timing` (migration 0016), sourced by
    `pipeline/engine.py::run_pipeline`'s `db.record_phase_timing()` calls.
    Answers "where does the wall time go" directly from the database
    instead of a manual DB read-out after the fact (see the 2026-08-23
    performance investigation).

    `duration_s`/`occurrences` are summed per phase (a phase can occur more
    than once per run_id -- `tuning` runs once per top-config, see the
    migration's docstring), ordered by duration descending so the dominant
    phase reads first without client-side sorting.

    `unaccounted_s` = `run_total_s` (`run.finished_at` - `run.started_at`)
    minus the sum of all recorded phase durations: the 4 instrumented
    phases do NOT necessarily cover the whole run (model export, holdout
    diagnostic, and the walk-forward folds' lazy per-fold pool builds
    beyond the first are not separately instrumented, see the migration's
    "known limitation" note) -- reported explicitly rather than implying
    full coverage. `None` for a run still `running` (no `finished_at` yet)
    or unknown."""
    run_row = conn.execute(
        "SELECT started_at, finished_at, cpu_s, peak_rss_mb FROM run WHERE run_id = ?", (run_id,)
    ).fetchone()
    run_total_s = None
    if run_row and run_row[0] and run_row[1]:
        row = conn.execute(
            "SELECT strftime('%s', ?) - strftime('%s', ?)", (run_row[1], run_row[0])
        ).fetchone()
        run_total_s = row[0]

    rows = conn.execute(
        "SELECT phase, "
        "SUM(strftime('%s', finished_at) - strftime('%s', started_at)) AS duration_s, "
        "COUNT(*) AS occurrences "
        "FROM run_phase_timing WHERE run_id = ? "
        "GROUP BY phase ORDER BY duration_s DESC",
        (run_id,),
    ).fetchall()
    phases = [{"phase": phase, "duration_s": duration_s, "occurrences": occurrences}
              for phase, duration_s, occurrences in rows]

    unaccounted_s = None
    if run_total_s is not None:
        unaccounted_s = run_total_s - sum(p["duration_s"] for p in phases)

    # D48 : coût de calcul (migration 0069), NULL pour les runs antérieurs ; `cores` = CPU / durée murale (parallélisme moyen)
    cpu_s, peak_rss_mb = (run_row[2], run_row[3]) if run_row else (None, None)
    cores = round(cpu_s / run_total_s, 1) if cpu_s is not None and run_total_s else None
    return {"run_total_s": run_total_s, "unaccounted_s": unaccounted_s, "phases": phases,
            "cpu_s": cpu_s, "peak_rss_mb": peak_rss_mb, "cores": cores}


def phase_timing_drift_for_target(conn: sqlite3.Connection, target: str) -> list[dict]:
    """P9 -- drift of `run_phase_timing` (migration 0016/0017) sub-phase
    durations ACROSS a target's successive runs, in chronological order.
    `phase_breakdown_for_run` above answers "where does the wall time go"
    for ONE run; this answers "is a given sub-phase getting slower or
    faster over time" for one target across ALL its runs (any horizon or
    scheme -- same whole-history scope as `target_detail`), feeding the
    `/targets/{ticker}` drift trend chart.

    One point per (run, phase) OCCURRENCE-GROUP -- a phase summed across
    its occurrences within that run, same rule `phase_breakdown_for_run`
    already applies (`tuning` can run more than once per run_id, once per
    top-config): `{run_id, started_at, phase, duration_s}`.

    Ordered by `run.started_at` ascending (oldest run first -- a trend
    chart reads left-to-right as "over time"; `list_runs`/`target_detail`
    order DESC instead, because a history TABLE reads newest-first, a
    different concern), `run.rowid` as a tie-break for two runs sharing a
    same-second timestamp (same tie-break shape used elsewhere in this
    module, e.g. `list_runs`), then by phase name for a stable order within
    a run. Ready to plot without client-side re-sorting or re-grouping.

    Empty list for a target with no runs at all, or whose runs have no
    `run_phase_timing` row yet (a young run still `running`, or one
    launched before migration 0016)."""
    rows = conn.execute(
        "SELECT run.run_id, run.started_at, rpt.phase, "
        "SUM(strftime('%s', rpt.finished_at) - strftime('%s', rpt.started_at)) AS duration_s "
        "FROM run JOIN run_phase_timing rpt ON rpt.run_id = run.run_id "
        "WHERE run.target = ? "
        "GROUP BY run.run_id, rpt.phase "
        "ORDER BY run.started_at ASC, run.rowid ASC, rpt.phase",
        (target,),
    ).fetchall()
    return [{"run_id": run_id, "started_at": started_at, "phase": phase, "duration_s": duration_s}
            for run_id, started_at, phase, duration_s in rows]


def list_runs(conn: sqlite3.Connection, *, target: str | None = None,
              status: str | None = None, scheme: str | None = None,
              limit: int = 200) -> list[dict]:
    """P7.1 -- `/runs` browser: one row per run, most recent first. `scheme`
    filters after reading (not a `run` column, only present in
    `config_json`) -- acceptable, a single local user's history stays
    modestly sized.

    Performance (N+1 fix): used to call `_best_trial_id`/`_avg_metric`
    (2 queries) per row inside the loop below -- now one batched
    `trackdb.batch_best_f1_dir` call regardless of row count (`dm.p_value`
    was already resolved via the JOIN above, never part of the N+1).

    Security (stored XSS) -- `target` is escaped before being placed in the
    output dict, same rationale/source as `_run_name`'s own docstring
    (feeds `/runs`' and `/`'s `data_table` cells, rendered without
    escaping)."""
    clauses, params = [], []
    if target:
        clauses.append("run.target = ?")
        params.append(target)
    if status:
        clauses.append("run.status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT run.run_id, run.target, run.horizon, run.status, run.started_at, "
        f"run.finished_at, run.n_trials, run.config_json, dm.p_value, dm.sample, dm.dm_stat "
        f"FROM run LEFT JOIN dm_result dm ON dm.run_id = run.run_id AND dm.kind = 'class_specific' "
        f"{where} ORDER BY run.started_at DESC, run.rowid DESC LIMIT ?",
        (*params, limit),
    ).fetchall()

    best_f1_by_run = trackdb.batch_best_f1_dir(conn, [r[0] for r in rows])
    headline_by_run = trackdb.batch_best_metrics(conn, [r[0] for r in rows])

    out = []
    for run_id, tgt, horizon, status_, started_at, finished_at, n_trials, config_json, dm_p, dm_sample, dm_stat in rows:
        dm_p = dm_reading(dm_stat=dm_stat, p_value=dm_p)["p_value"]          # p unilatérale « le modèle fait mieux »
        run_scheme = _run_scheme(config_json)
        if scheme and run_scheme != scheme:
            continue
        out.append({
            "run_id": run_id, "target": html.escape(tgt) if isinstance(tgt, str) else tgt,
            "horizon": horizon, "status": status_,
            "started_at": started_at, "finished_at": finished_at, "n_trials": n_trials,
            "name": _run_name(config_json), "scheme": run_scheme,
            "best_f1_dir": best_f1_by_run.get(run_id), "dm_p_value": dm_p, "dm_sample": dm_sample,
            "panel": metric_panel.panel((headline_by_run.get(run_id) or {}).get("test")),
        })
    return out


def list_distinct_targets(conn: sqlite3.Connection) -> list[dict]:
    """Targets with at least one run in the database, with counts -- feeds
    the `/runs` filter and the `/universe` table (joined with
    `DEFAULT_TARGET_GROUPS`, see `universe_overview`)."""
    rows = conn.execute(
        "SELECT target, COUNT(*), SUM(CASE WHEN status = 'done' THEN 1 ELSE 0 END), "
        "MAX(started_at) FROM run GROUP BY target ORDER BY MAX(started_at) DESC"
    ).fetchall()
    return [{"target": t, "n_runs": n, "n_done": n_done, "last_started_at": last}
            for t, n, n_done, last in rows]


def _trials_for_run(conn: sqlite3.Connection, run_id: str) -> list[dict]:
    rows = conn.execute(
        "SELECT trial_id, regime, algo, sampler, n_features, selector, is_best "
        "FROM trial WHERE run_id = ? ORDER BY is_best DESC, trial_id", (run_id,),
    ).fetchall()
    # Une requête pour tous les essais du run (73 en moyenne, jusqu'à plusieurs centaines) : deux requêtes par essai faisaient 34 000 appels pour le
    # lot « runs conseillés ». AVG sur zéro ligne vaut NULL, comme l'ancien `_avg_metric` qui rendait alors `None`.
    averages: dict[int, tuple[float | None, float | None]] = {}
    ids = [r[0] for r in rows]
    for start in range(0, len(ids), 500):
        chunk = ids[start:start + 500]
        marks = ",".join("?" for _ in chunk)
        averages.update({tid: (test, holdout) for tid, test, holdout in conn.execute(
            f"SELECT trial_id, AVG(CASE WHEN split IN ('test', 'test_path') THEN value END), "
            f"AVG(CASE WHEN split = 'holdout' THEN value END) FROM fold_metric "
            f"WHERE trial_id IN ({marks}) AND metric = 'F1_dir' GROUP BY trial_id", chunk)})
    trials = []
    for trial_id, regime, algo, sampler, n_features, selector, is_best in rows:
        test, holdout = averages.get(trial_id, (None, None))
        trials.append({
            "trial_id": trial_id, "regime": regime, "algo": algo, "sampler": sampler,
            "n_features": n_features, "selector": selector, "is_best": bool(is_best),
            "test_f1_dir": test, "holdout_f1_dir": holdout,
        })
    return trials


def _baselines_for_run(conn: sqlite3.Connection, run_id: str) -> list[dict]:
    rows = conn.execute(
        "SELECT baseline, metric, value FROM baseline_metric "
        "WHERE run_id = ? AND split = 'test' ORDER BY baseline, metric", (run_id,),
    ).fetchall()
    out: dict[str, dict[str, float]] = {}
    for baseline, metric, value in rows:
        out.setdefault(baseline, {})[metric] = value
    return [{"baseline": b, "metrics": m} for b, m in out.items()]


def _path_distribution_for_trial(conn: sqlite3.Connection, trial_id: int) -> dict | None:
    rows = conn.execute(
        "SELECT value FROM fold_metric WHERE trial_id = ? AND split = 'test_path' AND metric = 'F1_dir'",
        (trial_id,),
    ).fetchall()
    if not rows:
        return None
    return path_performance_distribution({i: v for i, (v,) in enumerate(rows)})


def _outcome_class(y_true: float, split: str) -> int:
    """4-class outcome of a stored prediction: `split='live'` rows store the
    realised direction as BINARY (1.0 up / 0.0 down, predict.py), the other
    splits the 4-class index -- a live 1.0 is an UP (3), never class 1."""
    if split == "live":
        return 3 if float(y_true) >= 0.5 else 0
    return round(float(y_true))


def conformal_for_trial(conn: sqlite3.Connection, trial_id: int, alpha: float = 0.2,
                        min_predictions: int = 60) -> dict:
    """Roadmap bloc 3 -- conformal direction sets from the trial's stored
    OUT-OF-SAMPLE P(up) (walk-forward test folds, then holdout/live), in
    time order: split conformal and ACI (`validation/conformal.py`).
    `available=False` with the reason when there is not enough to say
    anything (runs before migration 0024 have no P(up))."""
    from patrick.validation import conformal

    rows = conn.execute(
        "SELECT ts, y_true, p_up, split FROM prediction WHERE trial_id = ? AND p_up IS NOT NULL "
        "AND y_true IS NOT NULL AND split IN ('test', 'holdout', 'live') ORDER BY ts, split",
        (trial_id,)).fetchall()
    if len(rows) < min_predictions:
        return {"available": False, "n": len(rows),
                "reason": ("aucune P(hausse) enregistrée (run antérieur à la migration 0024)" if not rows
                           else f"{len(rows)} prédictions hors échantillon < {min_predictions}")}
    y_up = np.isin([_outcome_class(r[1], r[3]) for r in rows], (2, 3)).astype(int)
    p_up = np.array([r[2] for r in rows], dtype=float)
    out = {"available": True, "n": len(rows), "alpha": alpha,
           "splits": {s: sum(1 for r in rows if r[3] == s) for s in ("test", "holdout", "live")}}
    for method in ("split", "aci"):
        res = conformal.direction_sets(p_up, y_up, alpha=alpha, method=method)
        out[method] = {k: res[k] for k in ("coverage", "nominal", "no_call_rate", "n_called", "called_accuracy")}
    out["base_rate_up"] = float(y_up.mean())
    out["classes"] = _mondrian_for_trial(conn, trial_id, alpha, min_predictions)
    return out


def _mondrian_for_trial(conn: sqlite3.Connection, trial_id: int, alpha: float, min_predictions: int) -> dict | None:
    """I18 : ensembles conformes Mondrian sur les 4 classes (`conformal.class_sets`), à partir des lignes qui gardent les 4 probabilités
    (`p_cls0..3`, migration 0066 : holdout, essai réglé). Le réel n'y entre pas : son issue n'est gardée qu'en direction (hausse /
    baisse), pas en classe. None sous `min_predictions` lignes (runs antérieurs, essai de scan)."""
    from patrick.validation import conformal

    try:
        rows = conn.execute(
            "SELECT y_true, split, p_cls0, p_cls1, p_cls2, p_cls3 FROM prediction WHERE trial_id = ? AND p_cls0 IS NOT NULL "
            "AND y_true IS NOT NULL AND split IN ('test', 'holdout') ORDER BY ts, split", (trial_id,)).fetchall()
    except sqlite3.OperationalError:          # base pas encore migrée (0066)
        return None
    if len(rows) < min_predictions:
        return None
    res = conformal.class_sets(np.array([r[2:] for r in rows], dtype=float),
                               np.array([_outcome_class(r[0], r[1]) for r in rows], dtype=int), alpha=alpha)
    return {"n": res["n"], "coverage": res["coverage"], "nominal": res["nominal"], "mean_size": res["mean_size"],
            "singleton_rate": res["singleton_rate"], "by_class": [res["by_class"][k]["coverage"] for k in range(4)],
            "by_class_text": " / ".join("—" if np.isnan(c) else f"{c * 100:.0f} %" for c in (res["by_class"][k]["coverage"] for k in range(4)))}


def meta_labeling_for_trial(conn: sqlite3.Connection, trial_id: int, horizon: int,
                            min_predictions: int = 150) -> dict:
    """Roadmap bloc 3 -- meta-labeling on the trial's stored out-of-sample
    predictions (`validation/meta_labeling.py`): does the primary's own
    confidence tell when it is right? Walk-forward, a call's meta model only
    sees calls resolved before it."""
    from patrick.validation import meta_labeling

    rows = conn.execute(
        "SELECT y_pred, y_true, p_up, y_proba, split FROM prediction WHERE trial_id = ? AND p_up IS NOT NULL "
        "AND y_true IS NOT NULL AND split IN ('test', 'holdout', 'live') ORDER BY ts, split",
        (trial_id,)).fetchall()
    if len(rows) < min_predictions:
        return {"available": False, "n": len(rows),
                "reason": ("aucune P(hausse) enregistrée (run antérieur à la migration 0024)" if not rows
                           else f"{len(rows)} prédictions hors échantillon < {min_predictions}")}
    arr = np.array([[r[0], _outcome_class(r[1], r[4]), r[2], r[3] if r[3] is not None else np.nan]
                    for r in rows], dtype=float)
    res = meta_labeling.meta_label_sequence(arr[:, 0], arr[:, 1], arr[:, 2], arr[:, 3], horizon=horizon)
    return {"available": res["n_evaluated"] > 0, "n": res["n"],
            "reason": None if res["n_evaluated"] else "pas assez d'appels résolus pour entraîner le méta-modèle",
            **{k: res[k] for k in ("n_evaluated", "n_kept", "accuracy_all", "accuracy_kept", "kept_share")}}


def run_detail(conn: sqlite3.Connection, run_id: str, fdr_alpha: float = 0.10, with_meta_labeling: bool = True,
               lite: bool = False) -> dict | None:
    """P7.2 -- `/runs/{id}` detail page: same components as `report.py`
    (never recomputed differently), but returned as a Python structure for
    a Jinja template rather than pre-formatted HTML.

    `with_meta_labeling=False` laisse `meta_labeling` à `None` : le méta-étiquetage ajuste ~170 régressions logistiques (2 à 4 s) ;
    la page d'un run le demande à part (`/fragments/run-meta/{run_id}`) pour s'ouvrir sans l'attendre.

    `lite=True` (le conseiller de relance, appelé pour des centaines de runs) saute ce que son diagnostic ne lit pas : intervalles conformes, tailles
    d'évaluation, équilibre des classes, FDR entre cibles, lectures du holdout, décisions de criblage, décompte des ajustements : environ un tiers du coût.
    Les clés restent présentes (vides) ; la page d'un run ne passe jamais `lite`."""
    run = trackdb.get_run(conn, run_id)
    if run is None:
        return None
    config = json.loads(run["config_json"]) if run.get("config_json") else {}
    val_cfg = config.get("validation", {})
    scheme = val_cfg.get("scheme", "walkforward")
    is_cpcv = scheme == "cpcv"

    trials = _trials_for_run(conn, run_id)
    best_trial = next((t for t in trials if t["is_best"]), None)
    path_distributions = ({t["trial_id"]: _path_distribution_for_trial(conn, t["trial_id"])
                            for t in trials} if is_cpcv and not lite else {})

    cpcv_info = None
    if is_cpcv:
        n_groups_cfg, k_test_cfg = val_cfg.get("n_groups"), val_cfg.get("k_test_groups")
        cpcv_info = {
            "n_groups": n_groups_cfg, "k_test_groups": k_test_cfg,
            "n_paths": cpcv_n_paths(n_groups_cfg, k_test_cfg) if n_groups_cfg and k_test_cfg else None,
        }

    regime = best_trial["regime"] if best_trial else (trials[0]["regime"] if trials else "GLOBAL")
    pbo = (trackstats.pbo_for_target_cpcv(conn, run["target"], run["horizon"], regime, with_logits=not lite)
           if is_cpcv else trackstats.pbo_for_target(conn, run["target"], run["horizon"], regime, with_logits=not lite))
    if pbo and "pbo" in pbo:
        pbo.setdefault("logit_hist", None)       # D5 : même forme dans la vue allégée (histogramme non calculé) que dans la complète

    dm_result = None if is_cpcv else _dm_result_for_run(conn, run_id)
    holdout_metrics = None if is_cpcv else (best_trial["holdout_f1_dir"] if best_trial else None)
    holdout_diag = trackholdout.spearman_test_vs_holdout(conn, run_id, metric="F1_dir")
    holdout_reads = None if lite else trackstats.holdout_reads(conn, run["target"], run["horizon"])

    fdr_result = None if lite else trackstats.fdr_across_targets(conn, alpha=fdr_alpha, family=trackstats.family_of(run["target"]))
    target_fdr = None if lite else fdr_result["results"].get(run["target"])

    # Les avis (série conservée : contrat à terme continu non ajusté) ne sont pas des exclusions.
    quality_issues = [i for i in trackdb.list_data_quality_issues(conn, run["snapshot_id"])
                      if i["reason"] != quality_module.CONTINUOUS_FUTURE_REASON]
    feature_stability = trackdb.get_feature_stability(conn, run_id)
    phase_breakdown = phase_breakdown_for_run(conn, run_id)
    if not lite:
        phase_breakdown["scan_model_fits"] = conn.execute(
            "SELECT COUNT(*) FROM (SELECT DISTINCT fm.trial_id, fm.fold_index FROM fold_metric fm "
            "JOIN trial t ON t.trial_id = fm.trial_id WHERE t.run_id = ? "
            "AND fm.split IN ('test', 'test_path', 'valid') AND fm.metric = 'F1_dir')", (run_id,)
        ).fetchone()[0]
        phase_breakdown["optuna_trials"] = conn.execute(
            "SELECT COALESCE(SUM(n_trials), 0) FROM trial_registry WHERE run_id = ? "
            "AND source IN ('optuna', 'backfill_optuna')", (run_id,)
        ).fetchone()[0]

    headline = _headline_for_trial(conn, best_trial["trial_id"]) if best_trial else {}
    return {
        "run": run,
        # valeur exacte (`__val`) : la page lit son propre panneau (IC, R² hors échantillon, bon signe, couverture ; ADR 0032)
        "kind": "value" if is_value_label(str(run.get("target") or "")) else "directional",
        "config": config,
        "method_tags": method_tags.tags(config),           # C34
        "scheme": scheme,
        "is_cpcv": is_cpcv,
        "cpcv_info": cpcv_info,
        "trials": trials,
        "best_trial": best_trial,
        "path_distributions": path_distributions,
        "baselines": _baselines_for_run(conn, run_id),
        "cumulative_trials": trackstats.count_cumulative_trials(conn, run["target"], run["horizon"]),
        # I40 : le même compteur ramené au nombre de paris distincts (essais du scan de ce run, Li et Ji)
        "effective_trials": None if lite else trackstats.effective_cumulative_trials(conn, run["target"], run["horizon"], run_id),
        "pbo": pbo,
        # I39 : longueur minimale de backtest pour le nombre d'essais (effectif quand il est mesuré), contre la période de test du run
        "min_backtest": None if lite or not best_trial else min_backtest_for_run(conn, best_trial["trial_id"], run["target"], run["horizon"], run_id),
        "pbo_label": "chemins CPCV" if is_cpcv else "blocs walk-forward",
        "dm_result": dm_result,
        # I13 : intervalles à 95 % (bootstrap stationnaire) de l'AUC, du Brier et du F1 du holdout du meilleur essai ;
        # I38 : placebo par permutation des étiquettes en blocs (loi nulle de l'AUC et du F1)
        **({"holdout_ci": None, "holdout_placebo": None} if lite or not best_trial
           else holdout_statistics(conn, best_trial["trial_id"], int(run["horizon"] or 1))),
        "holdout_f1_dir": holdout_metrics,
        "holdout_diag": holdout_diag,
        "holdout_reads": holdout_reads,
        # D2 : l'AUC du holdout corrigée du biais du gagnant (le run est l'un des lecteurs de ce holdout)
        "winner_bias": None if lite or not best_trial else trackchampions.winner_bias(
            conn, best_trial["trial_id"], run["target"], run["horizon"],
            ((headline or {}).get("holdout") or {}).get("AUC_dir"), int((holdout_reads or {}).get("n_runs") or 1)),
        # D8 : la frise des lectures du holdout de la cible (qui, quand, pourquoi)
        "holdout_access_log": None if lite else trackstats.holdout_access_log(conn, run["target"], run["horizon"]),
        "fdr_result": fdr_result,
        "target_fdr": target_fdr,
        "data_quality_enabled": config.get("data_quality", {}).get("enabled", True),
        "quality_issues": quality_issues,
        "stability_enabled": config.get("selection", {}).get("track_stability", True),
        "feature_stability": feature_stability,
        "min_mean_jaccard_warning": stability_module.MIN_MEAN_JACCARD_WARNING,
        "fold_metrics": fold_metrics(conn, best_trial["trial_id"]) if best_trial else [],
        "headline": headline,
        "sizes": evaluation_sizes(conn, best_trial["trial_id"], int(run["horizon"])) if best_trial and not lite else {},
        "class_balance": (class_balance.for_trials(conn, [best_trial["trial_id"]]).get(best_trial["trial_id"])
                          if best_trial and not lite else None),
        "suspect": (suspicion.suspect_reason(headline.get("holdout")) or suspicion.suspect_reason(headline.get("test"))),
        "holdout_one_direction": suspicion.one_direction(headline.get("holdout")),      # ADR 0044 : holdout non évaluable en direction
        "conformal": conformal_for_trial(conn, best_trial["trial_id"]) if best_trial and not lite else None,
        "meta_labeling": (meta_labeling_for_trial(conn, best_trial["trial_id"], int(run["horizon"]))
                          if best_trial and with_meta_labeling else None),
        "phase_breakdown": phase_breakdown,
        "screening_decisions": [] if lite else trackdb.list_screening_decisions(conn, run_id),
    }


def alpha_runs_for_asset(conn: sqlite3.Connection, symbol: str) -> list[dict]:
    """Runs alpha (rendement relatif à un benchmark) de `symbol`, du plus récent au plus ancien : la page d'un actif ne mélange pas
    ces modèles avec les directionnels, mais les signale à part avec leur panneau de métriques (ADR 0023) et le drapeau « suspect »."""
    from patrick.config.target_label import ALPHA_SEP, split_run_label

    prefix = symbol + ALPHA_SEP
    rows = conn.execute(
        "SELECT run_id, target, horizon, status, started_at, config_json FROM run WHERE substr(target, 1, ?) = ? "
        "ORDER BY started_at DESC, rowid DESC", (len(prefix), prefix)).fetchall()
    metrics = trackdb.batch_best_metrics(conn, [r[0] for r in rows])
    out = []
    for run_id, label, horizon, status_, started_at, config_json in rows:
        headline = metrics.get(run_id, {})
        test, holdout = headline.get("test") or {}, headline.get("holdout") or {}
        out.append({
            "run_id": run_id, "label": label, "benchmark": split_run_label(label)[2], "horizon": horizon, "status": status_,
            "started_at": started_at, "name": _run_name(config_json),
            "panel": metric_panel.panel(test), "holdout_panel": metric_panel.panel(holdout),
            "suspect": suspicion.suspect_reason(headline.get("holdout")) or suspicion.suspect_reason(headline.get("test")),
        })
    return out


def target_detail(conn: sqlite3.Connection, target: str, fdr_alpha: float = 0.10) -> dict | None:
    """P7.3 -- `/targets/{ticker}` page: aggregated view of the entire run
    history for ONE target (across all horizons/schemes).

    Performance (N+1 fix): used to call `_best_trial_id`/`_avg_metric`
    (2 queries) AND `_dm_result_for_run` (1 more query) per run inside the
    loop below -- now two batched lookups (`trackdb.batch_best_f1_dir`/
    `trackdb.batch_dm_results`, shared with `db.py::list_all_runs`'s own
    fix for the same N+1 shape) regardless of how many runs this target
    has."""
    runs = conn.execute(
        "SELECT run_id, horizon, status, started_at, finished_at, config_json, n_trials "
        "FROM run WHERE target = ? ORDER BY started_at DESC, rowid DESC", (target,),
    ).fetchall()
    if not runs:
        return None

    run_ids = [r[0] for r in runs]
    best_f1_by_run = trackdb.batch_best_f1_dir(conn, run_ids)
    dm_by_run = trackdb.batch_dm_results(conn, run_ids)
    benchmark_by_run = trackdb.batch_baseline_f1_dir(conn, run_ids)
    headline_by_run = trackdb.batch_best_metrics(conn, run_ids)
    benchmark_mcc_by_run = trackdb.batch_baseline_metric(conn, run_ids, "MCC_4cls")
    balance_by_run = class_balance.for_runs(conn, run_ids)

    run_rows = []
    horizons = set()
    for run_id, horizon, status_, started_at, finished_at, config_json, n_trials in runs:
        horizons.add(horizon)
        run_rows.append({
            "run_id": run_id, "horizon": horizon, "status": status_,
            "started_at": started_at, "finished_at": finished_at,
            "name": _run_name(config_json), "scheme": _run_scheme(config_json),
            "n_trials": n_trials,
            "best_f1_dir": best_f1_by_run.get(run_id), "dm_result": dm_by_run.get(run_id),
            "benchmark_f1_dir": benchmark_by_run.get(run_id),
            "panel": metric_panel.panel((headline_by_run.get(run_id) or {}).get("test")),
            "holdout_panel": metric_panel.panel((headline_by_run.get(run_id) or {}).get("holdout")),
            "value_panel": metric_panel.value_panel((headline_by_run.get(run_id) or {}).get("test")),
            "benchmark_mcc": benchmark_mcc_by_run.get(run_id),
            "class_balance": balance_by_run.get(run_id),
        })

    fdr_result = trackstats.fdr_across_targets(conn, alpha=fdr_alpha, family=trackstats.family_of(target))
    target_fdr = fdr_result["results"].get(target)

    pbo_by_horizon = {}
    for horizon in sorted(horizons):
        pbo_by_horizon[horizon] = {
            "walkforward": trackstats.pbo_for_target(conn, target, horizon, "GLOBAL"),
            "cpcv": trackstats.pbo_for_target_cpcv(conn, target, horizon, "GLOBAL"),
        }

    return {
        "target": target,
        "kind": "value" if is_value_label(target) else "directional",
        "runs": run_rows,
        "n_runs": len(run_rows),
        "cumulative_trials": trackstats.count_cumulative_trials(conn, target),
        "pbo_by_horizon": pbo_by_horizon,
        "fdr_result": fdr_result,
        "target_fdr": target_fdr,
    }


def station_verdict(conn: sqlite3.Connection, fdr_alpha: float = 0.10) -> dict:
    """The only two numbers the product can establish over the ENTIRE
    history: what holds up, and what it cost.

    "What holds up" = targets whose best Diebold-Mariano p-value survives
    the Benjamini-Hochberg correction ACROSS targets. That is the product's
    exit criterion, and also the only honest number at this scale: trying
    550 targets and keeping only the significant one is exactly the bias
    `fdr_across_targets` measures (section 4, METHODOLOGY.md).

    `survivors = None` when no target has a DM result. That is the NOMINAL
    state of a young database, not an edge case: `0 / 0` would read as a
    failure when the measure simply isn't computable yet, and the product
    refuses to print an uninterpretable measure. The caller must
    distinguish the two.

    No new computation: `fdr_across_targets` is the same one `/targets/{t}`
    uses, the counts are direct aggregates. Read-only."""
    fdr = trackstats.fdr_across_targets(conn, alpha=fdr_alpha)
    n_tested = fdr["n_tested"]
    trials = conn.execute("SELECT COUNT(*) FROM trial").fetchone()[0]
    runs, targets = conn.execute(
        "SELECT COUNT(*), COUNT(DISTINCT target) FROM run"
    ).fetchone()
    return {
        # F05: `n_tested` is now the whole BH family (CPCV-only targets
        # included, as untestable); the measure is computable only once at
        # least one target carries a DM p-value.
        "survivors": fdr["n_bh_significant"] if fdr["n_with_p_value"] else None,
        "n_tested": n_tested,
        "n_untestable": fdr["n_untestable"],
        "alpha": fdr["alpha"],
        "cumulative_trials": trials,
        "n_runs": runs,
        "n_targets": targets,
    }


def universe_overview(conn: sqlite3.Connection) -> list[dict]:
    """P7.5 -- `/universe`: joins the configurable target universe (every
    group of the launch form: `config.universe_extension.all_target_groups`
    -- reduced default universe, individual equities, verified extension)
    with the actual run history -- no new data, just the join of the two."""
    from patrick.config.universe_extension import all_target_groups

    history = {h["target"]: h for h in list_distinct_targets(conn)}
    groups = []
    for group_name, items in all_target_groups().items():
        if group_name in D.NON_TARGET_GROUPS:        # séries macro : variables seulement, plus des cibles (page Macro)
            continue
        source = "fred" if group_name == D.FRED_TARGET_GROUP else "yfinance"
        symbols = []
        for symbol, label in items:
            h = history.get(symbol)
            symbols.append({
                "symbol": symbol, "label": label, "source": source,
                "n_runs": h["n_runs"] if h else 0,
                "n_done": h["n_done"] if h else 0,
                "last_started_at": h["last_started_at"] if h else None,
            })
        groups.append({"group": group_name, "symbols": symbols})
    return groups


def universe_coverage(conn: sqlite3.Connection) -> dict:
    """P8.1 -- same total/touched/done counts `universe.html` already derives
    itself in a Jinja loop over `universe_overview()`, centralized here so
    the synthesis page doesn't re-derive the same three counters a second
    time (B1.5: reuse, not duplicate)."""
    total = touched = done = 0
    for group in universe_overview(conn):
        for s in group["symbols"]:
            total += 1
            if s["n_runs"]:
                touched += 1
            if s["n_done"]:
                done += 1
    return {"total": total, "touched": touched, "done": done}


def last_inference_at(conn: sqlite3.Connection) -> str | None:
    """P8.1 -- date of the most recent LIVE signal (`prediction.split = 'live'`), the "as of" marker of the coverage banner.
    Read on `idx_pred_split (split, ts)`: instantaneous, where `MAX(ts)` over the whole table scans ~24 million rows (1.3 s on
    the real database) and also picked up future-dated holdout rows of FRED targets. Falls back to every split on a database
    that has no live signal yet (young database or backtest only). `None` on an empty `prediction` table."""
    row = conn.execute("SELECT MAX(ts) FROM prediction WHERE split = 'live'").fetchone()
    if row and row[0] is not None:
        return row[0]
    row = conn.execute("SELECT MAX(ts) FROM prediction").fetchone()
    return row[0] if row else None


def latest_prediction_for_target(conn: sqlite3.Connection, target: str) -> dict | None:
    """P8.1 -- most recent prediction row for this target, across all its
    runs/trials. `split='live'` (Phase 4.6, `patrick predict --live`)
    preferred when present, since it is the only split representing an
    actual forward-looking call -- falls back to the most recent `test`/
    `holdout` row otherwise, never presented as live when it is not.
    `None` if the target has no prediction row at all yet."""
    row = conn.execute(
        "SELECT prediction.ts, prediction.split, prediction.y_pred, prediction.y_proba, "
        "trial.trial_id, run.run_id, run.horizon "
        "FROM prediction "
        "JOIN trial ON trial.trial_id = prediction.trial_id "
        "JOIN run ON run.run_id = trial.run_id "
        "WHERE run.target = ? AND prediction.split != 'shadow' "
        "ORDER BY (prediction.split = 'live') DESC, prediction.ts DESC LIMIT 1",
        (target,),
    ).fetchone()
    if row is None:
        return None
    ts, split, y_pred, y_proba, trial_id, run_id, horizon = row
    cls = round(y_pred)
    return {
        "ts": ts, "split": split, "trial_id": trial_id, "run_id": run_id, "horizon": horizon,
        "direction": _CLASS_DIRECTION.get(cls, "?"),
        "amplitude": _CLASS_AMPLITUDE.get(cls, "?"),
        "confidence": y_proba,
    }


GROUPED_LATEST_FROM = 20          # à partir de ce nombre de cibles, `_latest_rowids` ; en dessous (fiche d'un actif), une sous-requête par cible


def _latest_rowids(conn: sqlite3.Connection, targets: list[str], horizons: list[int] | None) -> list[int]:
    """Les lignes que `latest_predictions_by_target` (`horizons=None`) et `latest_predictions_by_target_and_horizon` retiennent, pour une
    longue liste de cibles : le dernier signal réel, sinon la dernière ligne de test ou de holdout. À date égale, le run le plus ancien
    (l'ordre dans lequel la sous-requête par cible rencontre les lignes : `idx_run_target`, puis l'essai, puis le chemin).

    La sous-requête relit et trie toutes les prédictions de tous les modèles de chaque cible (201 s sur la vraie base le 22/12/2026). Ici, les
    signaux réels viennent de leur seul index ; les autres cibles lisent la fin de la clé primaire de chaque essai, sans rien trier."""
    order = "run.horizon, run.started_at, run.rowid, trial.trial_id"
    scope = f"run.target IN ({','.join('?' for _ in targets)})"
    params: list = list(targets)
    if horizons is not None:
        scope += f" AND run.horizon IN ({','.join('?' for _ in horizons)})"
        params += horizons
    key = (lambda target, horizon: target) if horizons is None else (lambda target, horizon: (target, horizon))
    chosen: dict = {}
    for target, horizon, rowid in conn.execute(
            "WITH last AS MATERIALIZED (SELECT trial_id, MAX(ts) AS ts, rowid AS rid FROM prediction "
            f"INDEXED BY {live_index_hint(conn)} WHERE split = 'live' GROUP BY trial_id) "
            "SELECT run.target, run.horizon, last.rid FROM last "
            "CROSS JOIN trial ON trial.trial_id = last.trial_id CROSS JOIN run ON run.run_id = trial.run_id "
            f"WHERE {scope} ORDER BY last.ts DESC, {order}", params):
        chosen.setdefault(key(target, horizon), rowid)
    pairs = conn.execute(f"SELECT DISTINCT target, horizon FROM run WHERE {scope}", params).fetchall()
    missing = sorted({(t, h) for t, h in pairs if key(t, h) not in chosen})
    for start in range(0, len(missing), 400):
        chunk = missing[start:start + 400]
        for target, horizon, rowid in conn.execute(
                "WITH last AS MATERIALIZED (SELECT run.target, run.horizon, run.started_at, run.rowid AS run_rowid, trial.trial_id, "
                "  (SELECT p.rowid FROM prediction p INDEXED BY sqlite_autoindex_prediction_1 "
                "   WHERE p.trial_id = trial.trial_id AND p.split != 'shadow' ORDER BY p.ts DESC, p.path_id LIMIT 1) AS rid "
                "  FROM run JOIN trial ON trial.run_id = run.run_id "
                f" WHERE (run.target, run.horizon) IN (VALUES {','.join('(?, ?)' for _ in chunk)})) "
                "SELECT last.target, last.horizon, last.rid FROM last JOIN prediction p ON p.rowid = last.rid "
                "ORDER BY p.ts DESC, last.horizon, last.started_at, last.run_rowid, last.trial_id", [v for pair in chunk for v in pair]):
            chosen.setdefault(key(target, horizon), rowid)
    return list(chosen.values())


def latest_predictions_by_target(conn: sqlite3.Connection, targets: list[str]) -> dict[str, dict]:
    """P8.1 perf fix -- grouped equivalent of calling
    `latest_prediction_for_target()` once per target: same rule (prefer
    `split='live'`, else most recent `test`/`holdout` row), same per-target
    dict shape, but ONE query for the whole target list instead of one
    round trip each. `synthesis_overview()` was doing the latter -- fine on
    a small dev DB, but O(n_targets) round trips against the real ~2.2 GB /
    12M-row-`prediction` database made `/` hang (regression test:
    `test_synthesis_overview_latest_prediction_lookup_is_not_n_plus_1` in
    `tests/tracking/test_history.py`).

    A first version used `ROW_NUMBER() OVER (PARTITION BY run.target ORDER
    BY ...)` -- correct, and cheap on the test-scale DB, but MEASURABLY
    WORSE on the real one: ranking must sort every matching prediction row
    across every requested target before it can discard everything but
    rn=1, so it forces a full sort over a large slice of a 12M-row table
    instead of the cheap `ORDER BY ... LIMIT 1` per-target short-circuit
    the old per-target version got from `idx_run_target`. Below instead
    uses a correlated subquery per target (still ONE round trip: SQLite
    evaluates it as part of a single prepared statement) so each target
    keeps its own indexed `ORDER BY ... LIMIT 1` plan -- measured 3.3s for
    all targets with real predictions on the production DB, vs 50s+
    (timeout) for the old per-target loop. The outer join-back to
    `prediction`/`trial`/`run` via `rowid` reconstitutes the full row
    without repeating the ranking logic.

    Returns a dict keyed by target; a target with no prediction row at all
    is simply absent (same as the old function returning `None` for it)."""
    if not targets:
        return {}
    columns = ("prediction.ts, prediction.split, prediction.y_pred, prediction.y_proba, trial.trial_id, run.run_id, run.horizon")
    joins = "JOIN trial ON trial.trial_id = prediction.trial_id JOIN run ON run.run_id = trial.run_id"
    if len(targets) >= GROUPED_LATEST_FROM:
        rowids = _latest_rowids(conn, targets, None)
        rows = conn.execute(f"SELECT run.target, {columns} FROM prediction {joins} "
                            f"WHERE prediction.rowid IN ({','.join('?' for _ in rowids)})", rowids).fetchall()
    else:
        placeholders = ",".join("?" for _ in targets)
        rows = conn.execute(
            "WITH target_list AS (SELECT DISTINCT target FROM run "
            f"                    WHERE target IN ({placeholders})), "
            "winner AS ("
            "  SELECT tl.target, ("
            "    SELECT p.rowid FROM prediction p "
            "    JOIN trial t2 ON t2.trial_id = p.trial_id "
            "    JOIN run r2 ON r2.run_id = t2.run_id "
            "    WHERE r2.target = tl.target AND p.split != 'shadow' "
            "    ORDER BY (p.split = 'live') DESC, p.ts DESC LIMIT 1"
            "  ) AS pred_rowid "
            "  FROM target_list tl"
            ") "
            f"SELECT winner.target, {columns} FROM winner JOIN prediction ON prediction.rowid = winner.pred_rowid {joins}",
            tuple(targets),
        ).fetchall()
    out: dict[str, dict] = {}
    for target, ts, split, y_pred, y_proba, trial_id, run_id, horizon in rows:
        cls = round(y_pred)
        out[target] = {
            "ts": ts, "split": split, "trial_id": trial_id, "run_id": run_id, "horizon": horizon,
            "direction": _CLASS_DIRECTION.get(cls, "?"),
            "amplitude": _CLASS_AMPLITUDE.get(cls, "?"),
            "confidence": y_proba,
        }
    return out


def latest_predictions_by_target_and_horizon(conn: sqlite3.Connection, targets: list[str],
                                              horizons: list[int]) -> dict[tuple[str, int], dict]:
    """`/predictions` (universe-wide overview): same rule and same grouped-
    query discipline as `latest_predictions_by_target()` above (prefer
    `split='live'`, else most recent `test`/`holdout` row; ONE correlated
    subquery per partition key, not `ROW_NUMBER() OVER PARTITION` -- see
    that function's docstring for why the latter is measurably worse on
    the real ~12M-row `prediction` table), just partitioned by
    `(target, horizon)` instead of `target` alone: `run` is already scoped
    one row per horizon (Phase 1.2 schema), so a target's OWN h=5 and h=10
    runs must resolve independently, not have one silently shadow the
    other under a target-wide "most recent" comparison.

    Returns a dict keyed by `(target, horizon)` tuple; a pair with no
    prediction row at all is simply absent."""
    if not targets or not horizons:
        return {}
    columns = ("prediction.ts, prediction.split, prediction.y_pred, prediction.y_proba, trial.trial_id, run.run_id, "
               "prediction.live_bar_final, prediction.live_ref_price, prediction.live_extrapolation, prediction.live_conformal")
    joins = "JOIN trial ON trial.trial_id = prediction.trial_id JOIN run ON run.run_id = trial.run_id"
    if len(targets) >= GROUPED_LATEST_FROM:
        rowids = _latest_rowids(conn, targets, horizons)
        rows = conn.execute(f"SELECT run.target, run.horizon, {columns} FROM prediction {joins} "
                            f"WHERE prediction.rowid IN ({','.join('?' for _ in rowids)})", rowids).fetchall()
    else:
        target_placeholders = ",".join("?" for _ in targets)
        horizon_placeholders = ",".join("?" for _ in horizons)
        rows = conn.execute(
            "WITH target_horizon_list AS ("
            "  SELECT DISTINCT run.target, run.horizon FROM run "
            f"   WHERE run.target IN ({target_placeholders}) AND run.horizon IN ({horizon_placeholders})"
            "), "
            "winner AS ("
            "  SELECT thl.target, thl.horizon, ("
            "    SELECT p.rowid FROM prediction p "
            "    JOIN trial t2 ON t2.trial_id = p.trial_id "
            "    JOIN run r2 ON r2.run_id = t2.run_id "
            "    WHERE r2.target = thl.target AND r2.horizon = thl.horizon AND p.split != 'shadow' "
            "    ORDER BY (p.split = 'live') DESC, p.ts DESC LIMIT 1"
            "  ) AS pred_rowid "
            "  FROM target_horizon_list thl"
            ") "
            f"SELECT winner.target, winner.horizon, {columns} FROM winner "
            f"JOIN prediction ON prediction.rowid = winner.pred_rowid {joins}",
            tuple(targets) + tuple(horizons),
        ).fetchall()
    out: dict[tuple[str, int], dict] = {}
    for target, horizon, ts, split, y_pred, y_proba, trial_id, run_id, bar_final, ref_price, extrapolation, conformal_set in rows:
        cls = round(y_pred)
        out[(target, horizon)] = {
            "ts": ts, "split": split, "trial_id": trial_id, "run_id": run_id, "horizon": horizon,
            "direction": _CLASS_DIRECTION.get(cls, "?"),
            "amplitude": _CLASS_AMPLITUDE.get(cls, "?"),
            "confidence": y_proba,
            # 1 = signal calculé sur la clôture, 0 = sur un cours en séance, None = inconnu (migration 0032).
            "bar_final": None if bar_final is None else bool(bar_final),
            # Cours de départ du signal tel que le modèle l'a vu (migration 0034), None = inconnu.
            "ref_price": ref_price,
            # I24 / D12 : part des jours d'entraînement plus proches du centre que celui-ci ; au-delà de 0,99, extrapolation.
            "extrapolation": extrapolation,
            # I48 / D13 : ensemble conforme de direction ('up', 'down', 'both' = pas d'avis, 'none'), None = non calculé.
            "conformal": conformal_set,
        }
    skill = holdout_brier_skill(conn, [c["trial_id"] for c in out.values()])
    for cell in out.values():
        cell["reliability"] = skill.get(cell["trial_id"])          # D2 : fiabilité de P(hausse), à côté de la confiance
    return out


RELIABILITY_MIN_ROWS = 30


def holdout_brier_skill(conn: sqlite3.Connection, trial_ids: list[int]) -> dict[int, dict]:
    """D2 (24/11) : fiabilité des probabilités de chaque essai au holdout. Brier skill = 1 - Brier / (p(1 - p)), p = taux de hausse du
    holdout : > 0, les probabilités en disent plus que le taux de base ; < 0, moins (une P(hausse) affichée à lire avec prudence).
    `{trial_id: {"skill", "brier", "n"}}`, essais d'au moins `RELIABILITY_MIN_ROWS` lignes avec P(hausse) seulement."""
    out: dict[int, dict] = {}
    ids = sorted({int(t) for t in trial_ids if t is not None})
    for start in range(0, len(ids), 500):
        chunk = ids[start:start + 500]
        for trial_id, brier, base, n in conn.execute(
                "SELECT trial_id, AVG((p_up - (y_true >= 2)) * (p_up - (y_true >= 2))), AVG(y_true >= 2), COUNT(*) "
                "FROM prediction INDEXED BY sqlite_autoindex_prediction_1 "
                f"WHERE trial_id IN ({','.join('?' for _ in chunk)}) AND split = 'holdout' AND p_up IS NOT NULL AND y_true IS NOT NULL "
                "GROUP BY trial_id", chunk):
            if n < RELIABILITY_MIN_ROWS or base is None or not 0 < base < 1:
                continue
            out[int(trial_id)] = {"skill": round(1 - brier / (base * (1 - base)), 4), "brier": round(brier, 4), "n": int(n)}
    return out


def _direction_counts(conn: sqlite3.Connection, trial_ids: list[int]) -> dict[int, dict[str, tuple[int, int, int, int]]]:
    """`{essai: {"test" | "holdout": (n, n_hausse, n_prédit_hausse, n_hausse_bien_prédite)}}` des prédictions dont l'issue est connue ; un
    segment sans ligne est absent.

    SQLite compte lui-même, essai par essai dans l'ordre de la clé primaire. Rapporter chaque ligne à Python pour en tirer ces quatre nombres
    créait une vingtaine de millions de tuples sur la vraie base (plusieurs Go de mémoire, 142 s, le 22/12/2026)."""
    up_true, up_pred = "y_true >= 1.5", "y_pred >= 1.5"          # classe arrondie à 2 ou 3 (`_CLASS_DIRECTION`)
    sums = ", ".join(f"TOTAL(split = '{split}'), TOTAL(split = '{split}' AND {up_true}), TOTAL(split = '{split}' AND {up_pred}), "
                     f"TOTAL(split = '{split}' AND {up_true} AND {up_pred})" for split in ("test", "holdout"))
    out: dict[int, dict[str, tuple[int, int, int, int]]] = {}
    ids = sorted(set(trial_ids))
    for start in range(0, len(ids), 500):
        chunk = ids[start:start + 500]
        for trial_id, *values in conn.execute(
                f"SELECT trial_id, {sums} FROM prediction INDEXED BY sqlite_autoindex_prediction_1 "
                f"WHERE trial_id IN ({','.join('?' for _ in chunk)}) AND split IN ('test', 'holdout') AND y_true IS NOT NULL "
                "GROUP BY trial_id", chunk):
            test, holdout = tuple(int(v) for v in values[:4]), tuple(int(v) for v in values[4:])
            out[trial_id] = {name: c for name, c in (("test", test), ("holdout", holdout)) if c[0]}
    return out


def _direction_scores(n: int, n_up: int, n_pred_up: int, n_up_right: int) -> tuple[int, int, dict[str, dict | None]]:
    """`(n_hausse, n_baisse, par direction)` à partir des comptages : précision, rappel et F1 de
    `precision_recall_fscore_support(labels=["DOWN", "UP"], zero_division=0)`, arrondis à 4 décimales."""
    n_down, n_pred_down = n - n_up, n - n_pred_up
    n_down_right = n_pred_down - (n_up - n_up_right)
    by_direction: dict[str, dict | None] = {}
    for direction, real, predicted, right in (("DOWN", n_down, n_pred_down, n_down_right), ("UP", n_up, n_pred_up, n_up_right)):
        by_direction[direction] = None if real < _MIN_DIRECTION_SAMPLES else {
            "n": real, "precision": round(right / predicted, 4) if predicted else 0.0,
            "recall": round(right / real, 4), "f1": round(2 * right / (real + predicted), 4)}
    return n_up, n_down, by_direction


def direction_metrics_by_target_and_horizon(conn: sqlite3.Connection, targets: list[str],
                                             horizons: list[int]) -> dict[tuple[str, int], dict | None]:
    """`/predictions` (universe-wide overview): same grouping strategy and
    correlated-subquery discipline as `direction_metrics_by_target()`
    above, partitioned by `(target, horizon)` instead of `target` alone --
    see that function's docstring for the full performance rationale (one
    round trip resolving target->(run_id, trial_id), one flat IN-list for
    predictions, one flat GROUP BY for AUC).

    Also resolves each pair's Diebold-Mariano result (`dm_result`,
    `kind='class_specific'` -- same default `_dm_result_for_run()` uses,
    same value `run_detail.html`/`target_detail()` actually display)
    inline: `run_id` is already known per pair from step 1, so this is one
    more flat IN-list query, not a second N+1.
    This is what feeds `/predictions`' ok/warning badge -- same "ok" if
    `p_value < 0.05` semantics already used on `run_detail.html` (p UNILATÉRALE « le modèle fait mieux » depuis le 25/11, `run_queries.dm_reading`), not a
    new threshold invented for this page. `dm_result` is `None` when the
    resolved run has none yet (CPCV runs skip DM entirely, see
    `run_detail.html`)."""
    if not targets or not horizons:
        return {}
    target_placeholders = ",".join("?" for _ in targets)
    horizon_placeholders = ",".join("?" for _ in horizons)
    resolved = conn.execute(
        "WITH target_horizon_list AS ("
        "  SELECT DISTINCT run.target, run.horizon FROM run "
        f"   WHERE run.target IN ({target_placeholders}) AND run.horizon IN ({horizon_placeholders})"
        ") "
        "SELECT thl.target, thl.horizon, run.run_id, trial.trial_id "
        "FROM target_horizon_list thl "
        "JOIN run ON run.run_id = ("
        "  SELECT run_id FROM run WHERE run.target = thl.target AND run.horizon = thl.horizon "
        "  AND run.status = 'done' ORDER BY started_at DESC, rowid DESC LIMIT 1"
        ") "
        "JOIN trial ON trial.run_id = run.run_id AND trial.is_best = 1",
        tuple(targets) + tuple(horizons),
    ).fetchall()
    if not resolved:
        return {}

    pair_by_key = {(target, horizon): (run_id, trial_id) for target, horizon, run_id, trial_id in resolved}
    trial_ids = [trial_id for _, _, _, trial_id in resolved]
    run_ids = [run_id for _, _, run_id, _ in resolved]
    trial_placeholders = ",".join("?" for _ in trial_ids)
    run_placeholders = ",".join("?" for _ in run_ids)

    counts_by_trial = _direction_counts(conn, trial_ids)

    auc_rows = conn.execute(
        f"SELECT trial_id, AVG(value) FROM fold_metric "
        f"WHERE trial_id IN ({trial_placeholders}) AND split IN ('test', 'test_path') "
        "AND metric = 'AUC_ovr_4cls' GROUP BY trial_id",
        tuple(trial_ids),
    ).fetchall()
    auc_by_trial = dict(auc_rows)

    dm_rows = conn.execute(
        f"SELECT run_id, baseline, p_value, sample, dm_stat FROM dm_result "
        f"WHERE run_id IN ({run_placeholders}) AND kind = 'class_specific'",
        tuple(run_ids),
    ).fetchall()
    dm_by_run = {run_id: dm_reading(baseline=baseline, dm_stat=dm_stat, p_value=p_value, sample=sample)
                 for run_id, baseline, p_value, sample, dm_stat in dm_rows}

    out: dict[tuple[str, int], dict | None] = {}
    for key, (run_id, trial_id) in pair_by_key.items():
        splits = counts_by_trial.get(trial_id, {})
        split_used = "test" if "test" in splits else "holdout"
        if split_used not in splits:
            out[key] = None
            continue
        up, down, by_direction = _direction_scores(*splits[split_used])
        out[key] = {
            "run_id": run_id, "trial_id": trial_id, "split_used": split_used, "n": up + down,
            "n_up": up, "n_down": down,
            "by_direction": by_direction,
            "auc_overall": auc_by_trial.get(trial_id),
            "dm_result": dm_by_run.get(run_id),
        }
    return out


def drift_badges(conn: sqlite3.Connection, targets: list[str], horizons: list[int],
                 min_hits: int = 30) -> dict[tuple[str, int], dict]:
    """Roadmap bloc 3 -- drift badge per (target, horizon), from STORED data
    only (two queries, no feature rebuild -- the PSI itself is measured on
    demand, `explain.compute_drift_for_ticker_horizon`, POST
    /api/drift/{target}/{horizon}):

    - data drift: the feature PSIs of the latest measurement
      (`drift_psi_history`); the worst one is kept for the tooltip;
    - concept drift: Page-Hinkley on the resolved LIVE calls' hits, oldest
      first, thinned to independent calls.

    The action (`retrain` / `rupture` / `watch` / `ok` / `unmeasured`), levels and
    staleness follow `validation.drift_policy.assess` (policy of
    2026-09-26). `state`: `insufficient_data` (no PSI measured),
    `provisional` (PSI, concept drift not testable yet), `confirmed` (both)
    -- the three states of `validation.drift.DriftBadge`. `min_hits` is kept
    for callers; the policy's threshold applies to INDEPENDENT calls."""
    from patrick.core.clock import utc_today
    from patrick.validation import drift as drift_lib
    from patrick.validation import drift_policy

    if not targets or not horizons:
        return {}
    ph_t, ph_h = ",".join("?" for _ in targets), ",".join("?" for _ in horizons)
    latest = conn.execute(
        f"SELECT d.symbol, d.horizon, d.feature, d.psi, d.computed_at, d.threshold FROM drift_psi_history d "
        f"JOIN (SELECT symbol, horizon, MAX(computed_at) AS m FROM drift_psi_history "
        f"      WHERE symbol IN ({ph_t}) AND horizon IN ({ph_h}) GROUP BY symbol, horizon) x "
        f"ON d.symbol = x.symbol AND d.horizon = x.horizon AND d.computed_at = x.m",
        (*targets, *horizons)).fetchall()
    psi_by_pair: dict[tuple[str, int], list] = {}
    for sym, h, feature, psi, at, threshold in latest:
        psi_by_pair.setdefault((sym, int(h)), []).append((feature, float(psi), at, threshold))
    breaks = {(r[0], int(r[1])): {"break_date": r[2], "after_training": bool(r[3]), "level_before": r[4], "level_after": r[5],
                                  "trained_until": r[6]}
              for r in conn.execute(
                  f"SELECT symbol, horizon, break_date, after_training, level_before, level_after, trained_until FROM drift_break "
                  f"WHERE symbol IN ({ph_t}) AND horizon IN ({ph_h})", (*targets, *horizons))}
    live = conn.execute(
        f"SELECT run.target, run.horizon, p.ts, p.y_pred, p.y_true FROM prediction p "
        f"JOIN trial ON trial.trial_id = p.trial_id AND trial.is_best = 1 "
        f"JOIN run ON run.run_id = trial.run_id "
        f"WHERE p.split = 'live' AND p.y_true IS NOT NULL AND run.target IN ({ph_t}) AND run.horizon IN ({ph_h}) "
        f"ORDER BY p.ts", (*targets, *horizons)).fetchall()
    hits_by_pair: dict[tuple[str, int], list[int]] = {}
    for sym, h, _ts, y_pred, y_true in live:
        hits_by_pair.setdefault((sym, int(h)), []).append(int((y_pred >= 2) == (float(y_true) >= 0.5)))

    today = utc_today()
    out = {}
    for sym in targets:
        for h in horizons:
            psis, hits = psi_by_pair.get((sym, h)), hits_by_pair.get((sym, h), [])
            badge = {"psi": None, "status": "insufficient_data", "worst_feature": None, "measured_at": None,
                     "n_features": 0, "concept_drift": None, "n_hits": len(hits), "state": "insufficient_data"}
            if psis:
                feature, psi, at, _thr = max(psis, key=lambda x: x[1])
                badge.update(psi=psi, status=drift_lib.data_drift_status(psi), worst_feature=feature,
                             measured_at=at, n_features=len(psis), state="provisional")
            policy = drift_policy.assess([p for _, p, _, _ in psis] if psis else None, badge["measured_at"],
                                         hits, h, today, thresholds=[t for _, _, _, t in psis] if psis else None,
                                         rupture=breaks.get((sym, h)))
            badge.update(policy)
            if psis and policy["concept_drift"] is not None:
                badge["state"] = "confirmed"
            out[(sym, h)] = badge
    return out


def live_hit_rate_by_target_and_horizon(conn: sqlite3.Connection, targets: list[str],
                                         horizons: list[int],
                                         window: int = LIVE_HIT_RATE_WINDOW) -> dict[tuple[str, int], dict | None]:
    """Phase 3 (suivi prediction -> realise) -- rolling hit rate of
    `split='live'` predictions (Phase 4.6, `patrick predict --live`,
    `predict.py`) against their backfilled outcome. The backfill mechanism
    already exists and is NOT reimplemented here: `predict.py::predict_live`
    writes each live call with `y_true=None` (outcome unknown yet), then
    `predict.py::_update_live_outcomes` -> `tracking.db.update_prediction_outcome`
    fills it in once the horizon has elapsed (`tests/live/test_predict_live.py::
    test_predict_live_writes_then_backfills_outcome` covers that mechanism
    end to end) -- this function only ever READS rows where that backfill
    already happened (`y_true IS NOT NULL`).

    Window = the last `window` (default `LIVE_HIT_RATE_WINDOW` = 30) live
    predictions WITH A KNOWN OUTCOME per (target, horizon), most recent
    first by `ts` -- not a calendar window: `predict_live` is called on
    demand / by a scheduler with no guaranteed cadence, so "last N
    resolved observations" is the only definition that stays meaningful
    regardless of call frequency. A pair with fewer than `window` resolved
    live predictions uses all of it (reported via `n < window`).

    "Hit" definition -- THE UNIT MISMATCH THAT MAKES THIS DIFFERENT FROM
    `direction_metrics_by_target[_and_horizon]` ABOVE: those two read
    `split IN ('test', 'holdout')` rows, where `y_true` is the 4-class
    index (0..3, same units as `y_pred`), so `_CLASS_DIRECTION[int(round(t))]`
    applies to both sides symmetrically. `split='live'` rows are NOT
    symmetric: `predict.py`'s module docstring is explicit that `y_true`
    there is simplified to BINARY realized direction (1.0 UP / 0.0 DOWN),
    while `y_pred` stays the 4-class index written by the model
    (`predict.py::predict_live`: `y_pred=[pred_class]`). Reusing
    `_CLASS_DIRECTION[int(round(y_true))]` on a live row would crash or
    silently misclassify (`round(1.0)` collides with class index 1 =
    DOWN_FAIBLE) -- a hit here is instead `(y_pred >= 2) == bool(y_true)`,
    i.e. comparing y_pred's OWN direction (classes 2/3 = UP, 0/1 = DOWN,
    same split as `_CLASS_DIRECTION`) against y_true's already-binary UP/DOWN.

    Also reports `confidence_calibration_mse`: mean squared error between
    `prediction.y_proba` (confidence of the PREDICTED class) and the hit
    indicator (1.0/0.0). `direction_metrics_for_target`'s docstring warns
    that this same `y_proba` is NOT P(UP) and is therefore not a valid
    per-direction AUC ranking score -- that caveat does not apply here:
    this only ever compares the stored confidence against "was the
    prediction actually right", which is exactly the quantity
    `y_proba` estimates. This makes it a real (single-scalar) Brier score,
    just not one collapsed across 4 classes the way a textbook multiclass
    Brier score would be -- `None` when every windowed row has `y_proba
    IS NULL` (should not happen for rows written by `predict_live`, which
    always supplies a confidence, but is handled rather than assumed).

    Performance discipline (`prediction` ~12M rows in production, CLAUDE.md
    NON-NEGOCIABLE): two round trips, no `ROW_NUMBER() OVER (PARTITION BY
    ...)` anywhere.
      1. Resolve every (target, horizon) -> its best-trial id(s) via a flat
         join on `run`/`trial` -- `prediction` is not touched at all here,
         `run`/`trial` are tiny relative to `prediction`, and
         `trial.is_best = 1` narrows to exactly the trials `predict_live`
         ever writes to (non-best trials never get a `split='live'` row).
      2. ONE flat `trial_id IN (...) AND split = 'live' AND y_true IS NOT
         NULL` fetch for the WHOLE resolved trial_id set -- same
         `INDEXED BY sqlite_autoindex_prediction_1` hint and same
         reasoning as `direction_metrics_by_target[_and_horizon]`'s own
         second query (the planner otherwise drives the scan from
         `idx_pred_split` on `split` and re-checks `trial_id` as a residual
         filter): that shape is the one measured fast for exactly this
         "many known trial_ids, small `split='live'` slice of a 12M-row
         table" access pattern, so it is reused as-is rather than
         reinvented as a per-key correlated subquery, which does not
         generalize to "last N rows" the way it does to "the single latest
         row" (`latest_predictions_by_target_and_horizon`'s own case).
      The "last N per (target, horizon)" cut and the hit-rate/calibration
      arithmetic both happen in Python afterwards, over an already-small,
      already-live-filtered, already-fetched-once row set -- never a SQL
      window function ranking the full table (the anti-pattern
      `latest_predictions_by_target_and_horizon`'s docstring measured at
      50s+ vs 3.3s on the real production database).

    Returns a dict keyed by `(target, horizon)`. A pair with at least one
    resolved (target, horizon, best trial) but zero live+backfilled
    prediction rows maps to `None` (present, not absent -- distinguishes
    "checked, nothing yet" from the next case); a pair with no run at all
    for that (target, horizon) is simply absent from the dict, same
    convention as `direction_metrics_by_target_and_horizon`."""
    if not targets or not horizons:
        return {}
    target_placeholders = ",".join("?" for _ in targets)
    horizon_placeholders = ",".join("?" for _ in horizons)
    resolved = conn.execute(
        "SELECT DISTINCT run.target, run.horizon, trial.trial_id "
        "FROM run JOIN trial ON trial.run_id = run.run_id AND trial.is_best = 1 "
        f"WHERE run.target IN ({target_placeholders}) AND run.horizon IN ({horizon_placeholders})",
        tuple(targets) + tuple(horizons),
    ).fetchall()
    if not resolved:
        return {}

    trial_ids_by_key: dict[tuple[str, int], list[int]] = {}
    all_trial_ids: set[int] = set()
    for target, horizon, trial_id in resolved:
        trial_ids_by_key.setdefault((target, horizon), []).append(trial_id)
        all_trial_ids.add(trial_id)

    pred_rows = live_rows.fetch(conn, "ts, y_true, y_pred, y_proba", all_trial_ids, "y_true IS NOT NULL")
    rows_by_trial: dict[int, list[tuple]] = {}
    for trial_id, ts, y_true, y_pred, y_proba in pred_rows:
        rows_by_trial.setdefault(trial_id, []).append((ts, y_true, y_pred, y_proba))

    out: dict[tuple[str, int], dict | None] = {}
    for key, trial_ids in trial_ids_by_key.items():
        rows = [row for tid in trial_ids for row in rows_by_trial.get(tid, [])]
        if not rows:
            out[key] = None
            continue
        rows.sort(key=lambda r: r[0], reverse=True)
        windowed = rows[:window]
        n = len(windowed)
        n_hits = 0
        sq_errors = []
        for _ts, y_true, y_pred, y_proba in windowed:
            predicted_up = round(y_pred) >= 2
            hit = predicted_up == bool(y_true)
            n_hits += int(hit)
            if y_proba is not None:
                sq_errors.append((y_proba - (1.0 if hit else 0.0)) ** 2)
        out[key] = {
            "n": n,
            "window": window,
            "n_hits": n_hits,
            "hit_rate": round(n_hits / n, 4),
            "oldest_ts": windowed[-1][0],
            "latest_ts": windowed[0][0],
            "confidence_calibration_mse": round(sum(sq_errors) / len(sq_errors), 4) if sq_errors else None,
        }
    return out


def live_class_tally_by_target_and_horizon(conn: sqlite3.Connection, targets: list[str],
                                            horizons: list[int]) -> dict[tuple[str, int], dict]:
    """Suivi live depuis le lancement du modele, sur les 4 mouvements.

    Pour chaque (cible, horizon) : toutes les predictions `split='live'` des
    trials gagnants (une par barre, ecrites par `predict.py::predict_live`,
    y compris les barres reconstituees `live_backfill=1`), et pour chaque
    classe PREDITE (3 = hausse forte, 2 = hausse faible, 1 = baisse faible,
    0 = baisse forte) : `n` predictions deja jugees, `hits` bonnes (classe
    realisee `y_class` == classe predite), `direction_hits` (bon sens, via
    `y_true` binaire). Une prediction non resolue (horizon pas ecoule) compte
    dans `pending`, jamais dans `n`. Une ligne resolue sans `y_class`
    (anterieure a la migration 0028, seuils inconnus) ne compte que dans
    `direction_n`/`direction_hits` : jamais de « fort/faible » invente.

    `since` = date de la plus ancienne prediction live (debut du suivi),
    `latest_ts` = la plus recente. Meme resolution run -> trial gagnant et meme
    lecture a plat que `live_hit_rate_by_target_and_horizon` (pas de fenetre
    SQL sur la table `prediction`, ~12M lignes). Une paire sans aucune
    prediction live est absente du resultat."""
    if not targets or not horizons:
        return {}
    target_placeholders = ",".join("?" for _ in targets)
    horizon_placeholders = ",".join("?" for _ in horizons)
    resolved = conn.execute(
        "SELECT DISTINCT run.target, run.horizon, trial.trial_id "
        "FROM run JOIN trial ON trial.run_id = run.run_id AND trial.is_best = 1 "
        f"WHERE run.target IN ({target_placeholders}) AND run.horizon IN ({horizon_placeholders})",
        tuple(targets) + tuple(horizons),
    ).fetchall()
    if not resolved:
        return {}
    trial_ids_by_key: dict[tuple[str, int], list[int]] = {}
    for target, horizon, trial_id in resolved:
        trial_ids_by_key.setdefault((target, horizon), []).append(trial_id)
    all_trial_ids = {t for ids in trial_ids_by_key.values() for t in ids}
    pred_rows = live_rows.fetch(conn, "ts, y_true, y_pred, y_class", all_trial_ids)
    rows_by_trial: dict[int, list[tuple]] = {}
    for row in pred_rows:
        rows_by_trial.setdefault(row[0], []).append(row[1:])

    out: dict[tuple[str, int], dict] = {}
    for key, trial_ids in trial_ids_by_key.items():
        rows = [r for tid in trial_ids for r in rows_by_trial.get(tid, [])]
        if not rows:
            continue
        # Verdict contradictoire (« pas de hausse » mais classe réalisée haussière) : rendement nul jugé avant que
        # `predict.py::_realised_outcome` ne les écarte. Compté en attente, pour que les deux tableaux disent la même chose.
        rows = [(ts, None, yp, None) if yt is not None and yc is not None and (int(yc) >= 2) != bool(yt)
                else (ts, yt, yp, yc) for ts, yt, yp, yc in rows]
        classes = {c: {"n": 0, "hits": 0} for c in (3, 2, 1, 0)}
        # matrix[predicted][realised] over the 4 moves; direction[predicted side][realised side] over UP / DOWN only
        # (the latter also counts rows older than migration 0028, which have no 4-class outcome).
        matrix = {p: {a: 0 for a in (3, 2, 1, 0)} for p in (3, 2, 1, 0)}
        direction = {"up": {"up": 0, "down": 0}, "down": {"up": 0, "down": 0}}
        pending = direction_n = direction_hits = 0
        for _ts, y_true, y_pred, y_class in rows:
            if y_true is None:
                pending += 1
                continue
            pred = round(y_pred)
            direction_n += 1
            direction_hits += int((pred >= 2) == bool(y_true))
            direction["up" if pred >= 2 else "down"]["up" if y_true else "down"] += 1
            if y_class is not None and pred in classes:
                classes[pred]["n"] += 1
                classes[pred]["hits"] += int(int(y_class) == pred)
                if int(y_class) in matrix[pred]:
                    matrix[pred][int(y_class)] += 1
        stamps = sorted(r[0] for r in rows)
        # Journal : les dernieres predictions jugees (la plus recente d'abord), pour dire jour par jour si c'etait juste.
        judged = sorted((r for r in rows if r[1] is not None), key=lambda r: r[0], reverse=True)
        recent = [{"ts": ts, "pred": round(yp), "up": bool(yt), "y_class": None if yc is None else int(yc)}
                  for ts, yt, yp, yc in judged[:LIVE_JOURNAL_SIZE]]
        out[key] = {"classes": classes, "matrix": matrix, "direction": direction, "pending": pending,
                    "direction_n": direction_n, "direction_hits": direction_hits, "recent": recent,
                    "since": stamps[0], "latest_ts": stamps[-1]}
    return out


LIVE_PRICE_TRAIL_SESSIONS = 63          # ~ trois mois de séances : la mini-courbe des cours de /predictions (VI15)


def live_price_trail(conn: sqlite3.Connection, targets: list[str], sessions: int = LIVE_PRICE_TRAIL_SESSIONS,
                     today: date | None = None) -> dict[str, dict]:
    """VI15 : le cours des dernières séances de chaque cible, tel que ses signaux live l'ont vu (`prediction.live_ref_price`, migration
    0034) : `{target: {"prices": [...], "first": "AAAA-MM-JJ", "last": "AAAA-MM-JJ"}}`, dans l'ordre du temps, au plus `sessions` dates.

    Aucune lecture du magasin de cours : la page des prédictions reste instantanée et ne dépend que de la base. Tous les horizons d'une
    cible voient le même cours à la même date ; si l'un l'a lu en séance et un autre à la clôture, la clôture l'emporte (l'agrégat trie
    « clôture, puis heure »). UNE requête, bornée par la date (index des lignes live) et limitée aux essais retenus (`is_best`, les
    seuls qu'écrit `predict_live`). Une cible avec moins de deux dates est absente."""
    if not targets:
        return {}
    since = ((today or datetime.now(UTC).date()) - timedelta(days=sessions * 7 // 5 + 21)).isoformat()
    placeholders = ",".join("?" for _ in targets)
    rows = conn.execute(
        "SELECT run.target, substr(p.ts, 1, 10) AS d, MAX(COALESCE(p.live_bar_final, 0) || ' ' || p.ts), p.live_ref_price "
        "FROM prediction p JOIN trial ON trial.trial_id = p.trial_id AND trial.is_best = 1 "
        "JOIN run ON run.run_id = trial.run_id "
        f"WHERE p.split = 'live' AND p.ts >= ? AND p.live_ref_price IS NOT NULL AND run.target IN ({placeholders}) "
        "GROUP BY run.target, d ORDER BY run.target, d",
        (since, *targets)).fetchall()
    by_target: dict[str, list[tuple[str, float]]] = {}
    for target, day, _, price in rows:
        if price is not None and np.isfinite(price) and price > 0:
            by_target.setdefault(target, []).append((day, float(price)))
    out = {}
    for target, points in by_target.items():
        points = points[-sessions:]
        if len(points) >= 2:
            out[target] = {"prices": [p for _, p in points], "first": points[0][0], "last": points[-1][0]}
    return out


def direction_metrics_by_target(conn: sqlite3.Connection, targets: list[str]) -> dict[str, dict | None]:
    """P8.1 perf fix -- grouped equivalent of calling
    `direction_metrics_for_target()` once per target. Same result shape
    and same rules, but O(1) round trips instead of O(n_targets) --
    confirmed as the query still blocking `/` end-to-end once
    `latest_prediction_for_target()`'s own N+1 was fixed separately
    (faulthandler dump landed here; regression test:
    `test_synthesis_overview_direction_metrics_lookup_is_not_n_plus_1`).

    WORSE shape than the other N+1: `direction_metrics_for_target()` did
    THREE sequential queries per target (latest done run, its best trial,
    then test predictions -- with a conditional 4th for the holdout
    fallback), not one. Grouping strategy:

    1. One correlated-subquery-per-target lookup (same winning pattern as
       `latest_predictions_by_target()`, for the same reason: window
       functions would force a full sort, this keeps each target's own
       indexed `ORDER BY started_at DESC LIMIT 1` plan) resolves
       target -> (run_id, trial_id) in a single round trip.
    2. ALL test+holdout prediction rows for every resolved trial_id in one
       IN-list query (no correlation needed here: trial_id is already
       known, it's a flat filter) -- the per-trial test-vs-holdout choice
       moves to a `groupby` in Python, same fallback rule as before (use
       test rows if any exist, else holdout), just no longer one query
       per decision.
    3. ALL AUC_ovr_4cls averages for those trial_ids in one GROUP BY query
       instead of one `_avg_metric()` call per target.

    Precision, recall and F1 come from counts SQLite makes itself
    (`_direction_counts`): the rows never reach Python."""
    if not targets:
        return {}
    placeholders = ",".join("?" for _ in targets)
    resolved = conn.execute(
        "WITH target_list AS (SELECT DISTINCT target FROM run "
        f"                    WHERE target IN ({placeholders})) "
        "SELECT tl.target, run.run_id, trial.trial_id "
        "FROM target_list tl "
        "JOIN run ON run.run_id = ("
        "  SELECT run_id FROM run WHERE run.target = tl.target AND run.status = 'done' "
        "  ORDER BY started_at DESC, rowid DESC LIMIT 1"
        ") "
        "JOIN trial ON trial.run_id = run.run_id AND trial.is_best = 1",
        tuple(targets),
    ).fetchall()
    if not resolved:
        return {}

    trial_by_target = {target: (run_id, trial_id) for target, run_id, trial_id in resolved}
    trial_ids = [trial_id for _, _, trial_id in resolved]
    trial_placeholders = ",".join("?" for _ in trial_ids)

    # INDEXED BY: without it, the query planner picks idx_pred_split
    # (`split IN (...)`) over the trial_id-leading primary key -- driving
    # from `split` scans most of the table (test/holdout together are the
    # bulk of 12M rows) and filters trial_id as a residual check, instead
    # of the other way around. Measured on the real DB: unindexed forced a
    # 15s+ hang (same query, no LIMIT to bail out early unlike the
    # single-row lookups in latest_predictions_by_target); forcing the PK
    # index -- the same fix a human DBA would reach for first, short of the
    # ANALYZE this database has never had (`sqlite_stat1` absent, out of
    # scope for this pass, see "/" build report) -- brought it to 0.01s.
    # `sqlite_autoindex_prediction_1` is SQLite's own name for `prediction`'s
    # first (only) auto-generated index, backing the `(trial_id, ts)`
    # PRIMARY KEY declared in migrations/0001_initial.sql -- stable as long
    # as that PK's column order doesn't change.
    counts_by_trial = _direction_counts(conn, trial_ids)

    auc_rows = conn.execute(
        f"SELECT trial_id, AVG(value) FROM fold_metric "
        f"WHERE trial_id IN ({trial_placeholders}) AND split IN ('test', 'test_path') "
        "AND metric = 'AUC_ovr_4cls' GROUP BY trial_id",
        tuple(trial_ids),
    ).fetchall()
    auc_by_trial = dict(auc_rows)

    out: dict[str, dict | None] = {}
    for target, (run_id, trial_id) in trial_by_target.items():
        splits = counts_by_trial.get(trial_id, {})
        split_used = "test" if "test" in splits else "holdout"
        if split_used not in splits:
            out[target] = None
            continue
        up, down, by_direction = _direction_scores(*splits[split_used])
        out[target] = {
            "run_id": run_id, "trial_id": trial_id, "split_used": split_used, "n": up + down,
            "n_up": up, "n_down": down,
            "by_direction": by_direction,
            "auc_overall": auc_by_trial.get(trial_id),
            "auc_note": ("non calculable par direction : la probabilité stockée est celle de la classe "
                         "prédite, pas P(hausse) -- pas une valeur de classement valide pour un AUC "
                         "par direction."),
        }
    return out


def direction_metrics_for_target(conn: sqlite3.Connection, target: str) -> dict | None:
    """P8.1 -- precision/recall/F1 split by direction (DOWN vs UP, not
    collapsed to a macro average) for the most recent completed run's best
    trial, recomputed live from the `prediction` table (`split='test'`,
    falling back to `'holdout'`) -- same read-only-on-request philosophy as
    the rest of this module. Not stored anywhere: `fold_metric` only ever
    persisted the DOWN/UP-collapsed macro average (`F1_dir`/`Acc_dir`),
    never the two classes separately.

    AUC per direction is deliberately NOT computed: `prediction.y_proba`
    holds the confidence of the PREDICTED class (`pipeline/engine.py`:
    `confidence = y_proba[arange(n), y_pred]`), not P(UP) -- not a valid
    ranking score for a fixed positive class, and a fabricated per-direction
    AUC from it would be a wrong number presented as a real one. `auc_note`
    carries this explanation instead; `auc_overall` returns the real
    aggregate `AUC_ovr_4cls` (computed correctly at training time, on the
    full probability matrix, before it collapses to per-row confidence for
    storage) for context, unsplit.

    Returns `None` if no completed run exists for this target yet, or if
    neither split has any labeled row. A direction with fewer than
    `_MIN_DIRECTION_SAMPLES` rows reports `None` for that direction rather
    than an unstable F1 on a handful of points (same threshold already used
    by `validation.metrics.metrics()` for its own FORT/FAIBLE breakdown)."""
    run_row = conn.execute(
        "SELECT run_id FROM run WHERE target = ? AND status = 'done' "
        "ORDER BY started_at DESC, rowid DESC LIMIT 1", (target,),
    ).fetchone()
    if run_row is None:
        return None
    run_id = run_row[0]
    trial_id = _best_trial_id(conn, run_id)
    if trial_id is None:
        return None

    rows = conn.execute(
        "SELECT y_true, y_pred FROM prediction WHERE trial_id = ? AND split = 'test' AND y_true IS NOT NULL",
        (trial_id,),
    ).fetchall()
    split_used = "test"
    if not rows:
        rows = conn.execute(
            "SELECT y_true, y_pred FROM prediction WHERE trial_id = ? AND split = 'holdout' AND y_true IS NOT NULL",
            (trial_id,),
        ).fetchall()
        split_used = "holdout"
    if not rows:
        return None

    y_true = [_CLASS_DIRECTION[round(t)] for t, _ in rows]
    y_pred = [_CLASS_DIRECTION[round(p)] for _, p in rows]

    counts = {"UP": y_true.count("UP"), "DOWN": y_true.count("DOWN")}
    # Each direction's threshold is independent: AAPL with 10 UP / 8 DOWN
    # rows must still show UP's real F1, not blank out both because DOWN
    # alone is thin. `precision_recall_fscore_support` is computed once
    # (needs both labels present to be meaningful either way) and then
    # gated into `by_direction` per direction below.
    precision, recall, f1, support = precision_recall_fscore_support(
        y_true, y_pred, labels=["DOWN", "UP"], average=None, zero_division=0,
    )
    by_direction: dict[str, dict | None] = {}
    for i, direction in enumerate(["DOWN", "UP"]):
        if counts[direction] < _MIN_DIRECTION_SAMPLES:
            by_direction[direction] = None
            continue
        by_direction[direction] = {
            "n": int(support[i]), "precision": round(float(precision[i]), 4),
            "recall": round(float(recall[i]), 4), "f1": round(float(f1[i]), 4),
        }

    return {
        "run_id": run_id, "trial_id": trial_id, "split_used": split_used, "n": len(rows),
        "n_up": counts["UP"], "n_down": counts["DOWN"],
        "by_direction": by_direction,
        "auc_overall": _avg_metric(conn, trial_id, ("test", "test_path"), metric="AUC_ovr_4cls"),
        "auc_note": ("non calculable par direction : la probabilité stockée est celle de la classe "
                     "prédite, pas P(hausse) -- pas une valeur de classement valide pour un AUC "
                     "par direction."),
    }


def synthesis_overview(conn: sqlite3.Connection, alpha: float = 0.10) -> dict:
    """P8 -- `/` (synthesis dashboard): assembles the five sections from
    already-existing, already-tested queries (`station_verdict`,
    `universe_coverage`, `trackstats.fdr_across_targets`, `list_runs`) plus
    the two new per-target ones above -- no page cache, called fresh on
    every request like every other page in this module.

    Per-target label comes from `DEFAULT_TARGET_GROUPS` (same source as
    `universe_overview`/the launch form), falling back to the raw symbol for
    a target no longer in the configured universe (a run can outlive a
    config edit).

    Regime classification (`phase9.classify_regime_daily`) is deliberately
    ABSENT from this structure: confirmed by exhaustive search to never run
    in production (no caller anywhere outside `research/phase9.py`'s own tests, no
    table stores a regime label) -- the template renders its own explicit
    empty state rather than this function simulating a value that does not
    exist. See docs/historique/rapports-de-chantier.md."""
    symbol_labels = {s["symbol"]: s["label"] for g in universe_overview(conn) for s in g["symbols"]}

    targets = list_distinct_targets(conn)
    fdr = trackstats.fdr_across_targets(conn, alpha=alpha)
    fdr_results = fdr["results"]

    # Security (stored XSS) -- `target`/`label` are escaped only when placed
    # into these three OUTPUT row dicts, never in the local `target`/`label`
    # variables used as dict-lookup keys above/below (`fdr_results.get`,
    # `latest_preds.get`, `direction_metrics.get`): those must stay the raw
    # value the SQL queries were keyed on, since `list_distinct_targets`'s
    # own `target` column is left unescaped (it also feeds `latest_predictions_by_target`/
    # `direction_metrics_by_target` as a query parameter, where escaping
    # would break the match against `run.target` in the database -- unlike
    # `db.py::list_all_runs`/`list_runs` above, which are terminal, display-
    # only lookups). `synthesis.html`'s three tables render `r.target`/
    # `r.label` inside a raw `<a href=...>` cell (`data_table`, `{{ cell |
    # safe }}`), same reason `_run_name`/`list_runs`'s `target` are escaped.
    quality_rows = []
    for t in targets:
        target = t["target"]
        q = fdr_results.get(target)
        testable = q is not None and not q.get("untestable", False)
        quality_rows.append({
            "target": html.escape(target), "label": html.escape(symbol_labels.get(target, target)),
            "p_value": q["p_value"] if testable else None,
            "adjusted_p_value": q["adjusted_p_value"] if q else None,
            "significant": q["significant"] if testable else None,
            "testable": testable,
            "selection_biased": bool(q and q.get("selection_biased")),
            # série macro ou actif rétrogradé : testé (il reste dans la famille de Benjamini-Hochberg, `fdr_n_tested`), mais plus une
            # cible, donc aucun verdict affiché (`config/targets.py`)
            "withdrawn": is_withdrawn_target(target),
        })

    prediction_rows = []
    metric_rows = []
    # Grouped lookups (one query each, not one per target) -- see
    # latest_predictions_by_target()/direction_metrics_by_target()'s
    # docstrings and the two test_synthesis_overview_*_is_not_n_plus_1
    # regression tests. Both used to be called once per target inside this
    # loop.
    # Les cibles dont on ne suit plus les signaux (macro, rétrogradées) n'ont ni prédiction du jour ni métrique ici.
    targets = [t for t in targets if not is_withdrawn_target(t["target"])]
    target_names = [t["target"] for t in targets]
    latest_preds = latest_predictions_by_target(conn, target_names)
    direction_metrics = direction_metrics_by_target(conn, target_names)
    for t in targets:
        target = t["target"]
        label = symbol_labels.get(target, target)
        pred = latest_preds.get(target)
        prediction_rows.append({"target": html.escape(target), "label": html.escape(label), "prediction": pred})
        dm = direction_metrics.get(target)
        metric_rows.append({"target": html.escape(target), "label": html.escape(label), "metrics": dm})

    return {
        "coverage": {
            **universe_coverage(conn),
            "last_inference_at": last_inference_at(conn),
        },
        "verdict": station_verdict(conn, fdr_alpha=alpha),
        "quality_rows": quality_rows,
        "fdr_alpha": alpha,
        "fdr_n_tested": fdr["n_tested"],
        "fdr_n_descriptive_runs": fdr.get("n_descriptive_runs", 0),
        "prediction_rows": prediction_rows,
        "metric_rows": metric_rows,
        "recent_runs": list_runs(conn, limit=8),
    }
