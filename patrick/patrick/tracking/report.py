"""HTML export of a run (Phase 3.3) — reads only the SQLite database (never
the model/data), so available even long after a run, on a machine that no
longer has the original CSV/joblib artifacts.

Self-contained (inline CSS, no network dependency), generated once as a static file:
this report is never re-served by the web process. This module reads the numbers,
`templates/run_report.html` holds the page (labels in French, like the web interface).
"""
from __future__ import annotations

import functools
import json
import os
import sqlite3
from datetime import UTC, datetime

from patrick.core import paths
from patrick.core.numeric import is_nan
from patrick.selection import stability as stability_module
from patrick.tracking import db as trackdb
from patrick.tracking import history
from patrick.tracking import holdout_diagnostic as trackholdout
from patrick.tracking import jobs as jobs_db
from patrick.tracking import stats as trackstats
from patrick.validation.cpcv import n_paths as cpcv_n_paths


def default_reports_dir() -> str:
    """Dossier des rapports HTML : `reports` de la racine de données (relu à chaque appel)."""
    return str(paths.reports_dir())


def _fold_metrics_summary(conn: sqlite3.Connection, trial_id: int, split: str) -> dict[str, float]:
    rows = conn.execute(
        "SELECT metric, AVG(value) FROM fold_metric WHERE trial_id = ? AND split = ? GROUP BY metric",
        (trial_id, split),
    ).fetchall()
    return {metric: value for metric, value in rows}


def _trials_for_run(conn: sqlite3.Connection, run_id: str) -> list[dict]:
    rows = conn.execute(
        "SELECT trial_id, regime, algo, sampler, n_features, selector, params_json, is_best "
        "FROM trial WHERE run_id = ? ORDER BY trial_id", (run_id,),
    ).fetchall()
    trials = []
    for trial_id, regime, algo, sampler, n_features, selector, params_json, is_best in rows:
        trials.append({
            "trial_id": trial_id, "regime": regime, "algo": algo, "sampler": sampler,
            "n_features": n_features, "selector": selector,
            "params": json.loads(params_json) if params_json else {},
            "is_best": bool(is_best),
            "test_metrics": _fold_metrics_summary(conn, trial_id, "test"),
            "holdout_metrics": _fold_metrics_summary(conn, trial_id, "holdout"),
        })
    return trials


def _job_stats_for_run(conn: sqlite3.Connection, job_id: str | None) -> dict | None:
    """Holdout/DM/PBO/cumulative-trial-count (Phase 2) are only persisted in
    `job.result_json` (computed once for the winning config of the whole
    `run_pipeline` call, not per run/horizon individually) — only runs
    launched from the web interface have a `job_id`; a CLI `patrick run`/
    `patrick resume` has none and therefore cannot display them here (known
    limitation, see phase report — no new dedicated table for this, out of
    scope for Phase 3)."""
    if not job_id:
        return None
    job = jobs_db.get_job(conn, job_id)
    if job is None or not job.get("result_json"):
        return None
    result = json.loads(job["result_json"])
    return {
        "holdout": result.get("holdout"),
        "diebold_mariano": result.get("diebold_mariano"),
        "pbo": result.get("pbo"),
        "cumulative_trials": result.get("cumulative_trials"),
    }


@functools.cache
def _template():
    """Gabarit du rapport. Jinja n'est chargé qu'à l'écriture d'un rapport : c'est une dépendance de l'interface, pas du calcul."""
    from jinja2 import Environment, PackageLoader

    return Environment(loader=PackageLoader("patrick.tracking"), autoescape=True).get_template("run_report.html")


def generate_report_html(run_id: str, db_path: str | None = None, fdr_alpha: float = 0.10) -> str:
    conn = trackdb.connect(db_path)
    try:
        run = trackdb.get_run(conn, run_id)
        if run is None:
            raise ValueError(f"Run not found: {run_id}")
        trials = _trials_for_run(conn, run_id)
        # Phase 6.1 (P6.1) -- per-CPCV-path distribution, read while the
        # connection is still open (used below only if THIS run's scheme is
        # "cpcv", see `config` extracted after closing).
        path_distributions = {t["trial_id"]: history._path_distribution_for_trial(conn, t["trial_id"])
                               for t in trials}
        baselines = history._baselines_for_run(conn, run_id)
        job_stats = _job_stats_for_run(conn, run.get("job_id"))
        # Audit report, C4 -- READ-ONLY diagnostic (never used to choose a
        # config, see patrick/tracking/holdout_diagnostic.py): read directly
        # from the database (unlike holdout/DM/PBO above, persisted per run,
        # also available for a CLI `patrick run`/`resume` with no associated
        # web job).
        holdout_diag = trackholdout.spearman_test_vs_holdout(conn, run_id, metric="F1_dir")
        quality_issues = trackdb.list_data_quality_issues(conn, run["snapshot_id"])
        feature_stability = trackdb.get_feature_stability(conn, run_id)
        # Phase 6.4 (P6.4): FDR correction across ALL targets that have a
        # Diebold-Mariano result in the history (not just this run's) --
        # computed while the connection is still open. `fdr_alpha` is
        # configurable (default 0.10), see `patrick report --fdr-alpha`.
        fdr_result = trackstats.fdr_across_targets(conn, alpha=fdr_alpha)
    finally:
        conn.close()

    config = json.loads(run["config_json"])
    lib_versions = json.loads(run["lib_versions"]) if run.get("lib_versions") else {}
    # Schéma de validation de CE run, jamais implicite : il change la lecture de toute la partie « Validité statistique »
    # (ni holdout ni Diebold-Mariano en CPCV, voir `pipeline/engine.py::_run_cpcv_scan`).
    val_cfg = config.get("validation", {})
    n_groups, k_test = val_cfg.get("n_groups"), val_cfg.get("k_test_groups")
    best_trial = next((t for t in trials if t["is_best"]), None)
    best_test = best_trial["test_metrics"] if best_trial else {}
    n_train, n_eff = best_test.get("n_train"), best_test.get("effective_n_train")
    jaccard = feature_stability["mean_jaccard"] if feature_stability else None
    return _template().render(
        run_id=run_id, run=run, config=config, trials=trials, baselines=baselines, job_stats=job_stats,
        generated_at=datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"),
        config_json=json.dumps(config, indent=1, ensure_ascii=False),
        lib_versions_json=json.dumps(lib_versions, indent=1, sort_keys=True),
        is_cpcv=val_cfg.get("scheme", "walkforward") == "cpcv",
        cpcv={"n_groups": n_groups, "k_test_groups": k_test,
              "n_paths": cpcv_n_paths(n_groups, k_test) if n_groups and k_test else None},
        path_distributions=path_distributions, nan=float("nan"),
        best_holdout=best_trial["holdout_metrics"] if best_trial else {},
        holdout_diag=holdout_diag,
        # Meilleure p-value DM historique de la cible, replacée parmi toutes les cibles testées ; absente si aucun de ses runs
        # walk-forward n'a de résultat DM.
        fdr=fdr_result, target_fdr=fdr_result["results"].get(run["target"]),
        dq_enabled=config.get("data_quality", {}).get("enabled", True), quality_issues=quality_issues,
        stability_enabled=config.get("selection", {}).get("track_stability", True), stability=feature_stability,
        jaccard=None if jaccard is None or is_nan(jaccard) else jaccard,
        jaccard_warning=stability_module.MIN_MEAN_JACCARD_WARNING,
        uniqueness_enabled=config.get("sampling", {}).get("uniqueness_weights", True),
        n_train=n_train, n_eff=n_eff, n_eff_ratio=n_eff / n_train if n_train and n_eff is not None else float("nan"),
    )


def save_report(run_id: str, output_path: str | None = None, db_path: str | None = None,
                 fdr_alpha: float = 0.10) -> str:
    html_content = generate_report_html(run_id, db_path=db_path, fdr_alpha=fdr_alpha)
    if output_path is None:
        reports_dir = default_reports_dir()
        os.makedirs(reports_dir, exist_ok=True)
        output_path = os.path.join(reports_dir, f"{run_id}.html")
    else:
        os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(html_content)
    return output_path
