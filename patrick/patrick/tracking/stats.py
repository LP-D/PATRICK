"""Statistical validity queries (Phase 2) on the `patrick.db` database —
bridge between `patrick.validation`'s pure functions (dsr/pbo/diebold_mariano,
which know nothing about SQLite) and the persisted run history (Phase 1).
"""
from __future__ import annotations

import sqlite3

import numpy as np
import pandas as pd

from patrick.config.defaults import DESCRIPTIVE_HORIZONS
from patrick.config.target_label import is_alpha_label
from patrick.core.numeric import is_nan
from patrick.tracking import db as trackdb
from patrick.validation.diebold_mariano import one_sided_better_p
from patrick.validation.fdr import benjamini_hochberg
from patrick.validation.pbo import compute_pbo
from patrick.validation.pbo_reliability import pbo_reliability


def count_registered_trials(conn: sqlite3.Connection, target: str, horizon: int | None = None) -> int:
    """F03 -- total number of configurations ever evaluated for `target`
    (optionally one horizon), read from the append-only `trial_registry`
    (migration 0021): scan trials, EVERY Optuna trial, simulations, model
    categories -- across the whole run history, deleted runs included."""
    if horizon is not None:
        row = conn.execute(
            "SELECT COALESCE(SUM(n_trials), 0) FROM trial_registry WHERE target = ? AND horizon = ?",
            (target, horizon),
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT COALESCE(SUM(n_trials), 0) FROM trial_registry WHERE target = ?", (target,),
        ).fetchone()
    return int(row[0]) if row else 0


def count_cumulative_trials(conn: sqlite3.Connection, target: str, horizon: int | None = None) -> int:
    """Total number of trials run for this target, across the whole run
    history — not just the current run (Phase 2.2). It is this number, not a
    single run's, that must correct a Sharpe/PBO: searching for the best
    config across 50 successive runs amounts to having tried far more than a
    single isolated run would suggest.

    F03: counted from `trial_registry` (see `count_registered_trials`), no
    longer from `trial JOIN run` -- which counted a 100-trial Optuna tuning
    as 1 and lost every trial of a deleted run (ON DELETE CASCADE)."""
    return count_registered_trials(conn, target, horizon)


_SELECTING_PURPOSES = trackdb.SELECTING_HOLDOUT_PURPOSES


def holdout_reads(conn: sqlite3.Connection, target: str, horizon: int | None = None, *,
                  overlapping: tuple[str, str] | None = None) -> dict:
    """How many times the terminal holdout of `target` (optionally one horizon) was read, from the append-only
    `holdout_access` registry (migration 0038): total, per purpose, distinct runs, first/last read, and `selecting`
    = the reads that served to CHOOSE a model (the champion / challenger duel) rather than to report on one.
    `overlapping=(start, end)`: only the reads whose window shares at least one day with it -- the holdout slides
    with the data, a read of an unrelated window has not seen this one. The registry starts at its creation:
    `first_at` says since when reads are known."""
    where, params = ["target = ?"], [target]
    if horizon is not None:
        where.append("horizon = ?")
        params.append(horizon)
    if overlapping is not None:
        where.append("holdout_start <= ? AND holdout_end >= ?")
        params += [overlapping[1], overlapping[0]]
    clause = " AND ".join(where)
    rows = conn.execute(f"SELECT purpose, COUNT(*) FROM holdout_access WHERE {clause} GROUP BY purpose", params).fetchall()
    n_runs, first_at, last_at = conn.execute(
        f"SELECT COUNT(DISTINCT run_id), MIN(accessed_at), MAX(accessed_at) FROM holdout_access WHERE {clause}",
        params).fetchone()
    by_purpose = {purpose: n for purpose, n in rows}
    return {"total": sum(by_purpose.values()), "by_purpose": by_purpose, "n_runs": n_runs,
            "selecting": sum(n for purpose, n in by_purpose.items() if purpose in _SELECTING_PURPOSES),
            "first_at": first_at, "last_at": last_at}


def _method_version(config_json: str | None) -> int:
    import json

    try:
        cfg = json.loads(config_json or "{}")
    except (TypeError, ValueError):
        return 1
    return int(((cfg or {}).get("validation") or {}).get("method_version", 1) or 1)


def _run_layout(conn: sqlite3.Connection, run_id: str, config_json: str | None, split: str) -> tuple:
    """What makes two runs' blocks comparable: the target definition (`validation.method_version`) and, in walk-forward, the calendar
    span of each test fold, read from the predictions of the run's first trial. A run without stored predictions is keyed by its method
    version alone."""
    layout: tuple = ()
    if split == "test":
        first = conn.execute(
            "SELECT MIN(prediction.trial_id) FROM prediction JOIN trial ON trial.trial_id = prediction.trial_id "
            "WHERE trial.run_id = ? AND prediction.split = 'test'", (run_id,)).fetchone()[0]
        if first is not None:
            layout = tuple(conn.execute(
                "SELECT fold_index, MIN(ts), MAX(ts) FROM prediction WHERE trial_id = ? AND split = 'test' "
                "GROUP BY fold_index ORDER BY fold_index", (first,)).fetchall())
    return (_method_version(config_json), layout)


def _pbo_over_comparable_runs(conn: sqlite3.Connection, target: str, horizon: int, regime: str, metric: str,
                              split: str) -> dict:
    """PBO over the trials of the runs that share the layout of the MOST RECENT run (`_run_layout`).

    Before 2026-12-06 every run of the (target, horizon, regime) entered one matrix pivoted on `fold_index`: block k of a March run and
    block k of a November run covered different periods (the history had grown), target definitions (method 1 / method 2) were mixed,
    and a single run with one more fold left a column that `dropna()` emptied for every other run. Runs with another layout are now left
    out and counted (`n_runs_excluded`), as are trials with an incomplete fold (`n_trials_incomplete`, crash or pruned Optuna trial)."""
    empty = {"pbo": np.nan, "n_combinations": 0, "n_trials": 0, "n_blocks": 0, "mean_logit": np.nan,
             "n_runs": 0, "n_runs_excluded": 0, "n_trials_incomplete": 0,
             "reliability": pbo_reliability(np.empty((0, 0)))}
    rows = conn.execute(
        "SELECT trial.trial_id, trial.run_id, fold_metric.fold_index, fold_metric.value "
        "FROM trial "
        "JOIN run ON trial.run_id = run.run_id "
        "JOIN fold_metric ON fold_metric.trial_id = trial.trial_id "
        "WHERE run.target = ? AND run.horizon = ? AND trial.regime = ? "
        "AND fold_metric.split = ? AND fold_metric.metric = ?",
        (target, horizon, regime, split, metric),
    ).fetchall()
    if not rows:
        return empty

    df = pd.DataFrame(rows, columns=["trial_id", "run_id", "fold_index", "value"])
    run_ids = sorted(set(df["run_id"]))
    marks = ",".join("?" for _ in run_ids)
    runs = conn.execute(f"SELECT run_id, started_at, config_json FROM run WHERE run_id IN ({marks})", run_ids).fetchall()
    layouts = {run_id: _run_layout(conn, run_id, cfg, split) for run_id, _, cfg in runs}
    reference = max(runs, key=lambda r: (r[1] or "", r[0]))[0]
    kept = {run_id for run_id, key in layouts.items() if key == layouts[reference]}
    df = df[df["run_id"].isin(kept)]

    pivot_all = df.pivot_table(index="trial_id", columns="fold_index", values="value")
    pivot = pivot_all.dropna()
    counts = {"n_runs": len(kept), "n_runs_excluded": len(layouts) - len(kept),
              "n_trials_incomplete": int(len(pivot_all) - len(pivot))}
    if pivot.empty:
        return {**empty, **counts}
    result = compute_pbo(pivot.values)
    # Correction report, C5 -- reliability diagnostic computed separately
    # (see `validation/pbo_reliability.py`): bootstrap confidence interval +
    # explicit refusal below a minimum block count -- a single isolated PBO
    # point is not interpretable on its own (see audit report, section E).
    result["reliability"] = pbo_reliability(pivot.values)
    return {**result, **counts}


def pbo_for_target(conn: sqlite3.Connection, target: str, horizon: int, regime: str,
                    metric: str = "F1_dir") -> dict:
    """PBO (see `validation.pbo.compute_pbo`) over the historical trials of a
    given (target, horizon, regime) whose runs share the walk-forward layout of
    the latest run (`_pbo_over_comparable_runs`): the longer the comparable
    history, the more significant the estimate. Trials with incomplete folds
    (crash, fold too short) are excluded from the matrix rather than
    force-filled, to avoid skewing the per-block IS/OOS averages."""
    return _pbo_over_comparable_runs(conn, target, horizon, regime, metric, "test")


def pbo_for_target_cpcv(conn: sqlite3.Connection, target: str, horizon: int, regime: str,
                         metric: str = "F1_dir") -> dict:
    """Phase 6.1 (P6.1) -- PBO wired to CPCV backtest PATHS
    (`validation/cpcv.py::path_assignment`) rather than walk-forward blocks
    -- this component's main reason for existing: with `n_groups=7`/
    `k_test_groups=2` by default, 6 paths are ALWAYS available per (target,
    horizon, regime) as soon as a single CPCV run has run, versus
    potentially fewer than `MIN_BLOCKS` walk-forward blocks (guard C5) on a
    still-short run history. Same mechanism as `pbo_for_target`, just a
    different source: `split='test_path'` (fold_index=path), written by
    `pipeline/engine.py::_run_cpcv_scan`, never mixed with the per-
    combination metrics (`split='test'`, fold_index=combination). Runs are
    grouped by target definition only (a path spans the whole history)."""
    return _pbo_over_comparable_runs(conn, target, horizon, regime, metric, "test_path")


def family_of(target: str) -> str:
    """`"alpha"` pour une cible alpha (`actif__alpha_benchmark`), `"raw"` sinon."""
    return "alpha" if is_alpha_label(target) else "raw"


def fdr_across_targets(conn: sqlite3.Connection, alpha: float = 0.10,
                        kind: str = "class_specific", family: str = "raw", one_sided: bool = True,
                        test: str = "brier", method: str = "bh") -> dict:
    """Phase 6.4 (P6.4) -- FDR correction (Benjamini-Hochberg) across ALL
    targets tested in the run history. Trying several targets and keeping
    the significant one raises the same multiple-testing problem as trying
    several configs on one target (section 4, METHODOLOGY.md), at the target
    level. `benjamini_hochberg` itself is unchanged -- only the family and
    the per-target p-value are built here.

    Family (F05): every target with at least one COMPLETED run (`status =
    'done'`, archived runs included -- archiving hides a run, it does not
    un-test it), whatever the validation scheme. A target without a
    Diebold-Mariano p-value (CPCV-only: DM is not computed in that scheme;
    or a walk-forward run whose DM was not computable) enters with p = 1:
    never significant, but counted in m. The family used to be built from
    `dm_result` alone, so CPCV-only targets silently shrank m and loosened
    every other target's threshold.

    Per-target p-value (F05b): Sidak-adjusted minimum over the target's k
    runs, 1 - (1 - p_min)^k -- the minimum of k p-values is not uniform
    under H0; picking it raw rewarded re-running a target until one run
    came out significant. `best_run_p_value` keeps the raw minimum for
    display.

    `family` (jalon alpha): `"raw"` (défaut : la famille d'avant l'existence des cibles alpha, que leur présence
    ne modifie donc pas), `"alpha"` (cibles `actif__alpha_benchmark`, qui prédisent une surperformance et non une
    direction de prix : une famille à part, F05) ou `"all"`.

    `one_sided` (défaut `True`, corrigé le 2026-10-07) : la p-value stockée du test de Diebold-Mariano est bilatérale ;
    prise telle quelle, un modèle SIGNIFICATIVEMENT MOINS BON que sa baseline passait pour une découverte. Seule la
    direction « le modèle fait mieux » compte (`dm_stat < 0` : p/2, sinon 1 - p/2). `one_sided=False` redonne l'ancien
    calcul bilatéral (comparaison historique uniquement). La p-value de `dm_result` reste bilatérale, comme stockée.

    `method` : `"bh"` (défaut) ou `"by"` (Benjamini-Yekutieli, dépendance quelconque entre cibles, `validation/fdr.py`).

    `kind` (Phase X5, migration 0010): `"class_specific"` (default -- each
    target's own asset-class-specific comparison, the MAIN result) or
    `"common"` (class-agnostic persistence) -- never both mixed.

    Sample (F08, migration 0022): only DM results computed on the terminal
    holdout count. A p-value computed on the last walk-forward fold -- data
    that took part in selecting the model -- is biased towards
    significance: such a target enters untestable (p = 1) and is flagged
    `selection_biased` (every row written before F08 is in that case).

    Descriptive horizons (decision of 2026-09-26, `D.DESCRIPTIVE_HORIZONS`
    = 504/756 days): their runs are outside the family altogether -- a
    target only ever run at those horizons is not "tested", and their
    p-values never enter a target's minimum. Counted in `n_descriptive_runs`.

    `test` (ADR 0036, 2026-12-05) : `"brier"` (défaut) -- pour `kind="class_specific"`, la p-value d'un run est celle du DM sur le
    Brier de P(hausse) contre le taux de hausse de l'entraînement (`dm_brier_result`, holdout seul), unilatérale ; un run sans ce
    test (pas de P(hausse), run d'avant le 29/10/2026) garde le DM 0/1 de `dm_result` (repli). Mesure du 2026-12-04 (KNOWN_ISSUES) :
    0 faux positif sur 20 mondes nuls, 3 signaux sur 6 reconnus contre 1 pour le 0/1. La baseline du Brier est plus faible (taux
    de base constant) : chaque cible dit le test retenu (`test_used`, `baseline`). `"zero_one"` redonne l'ancienne famille.
    `kind="common"` (comparaison entre classes d'actifs) reste toujours sur le 0/1.

    Returned counts: `n_tested` = family size m, `n_with_p_value`, `n_by_test` ({"brier", "zero_one"} : cibles par test retenu),
    `n_untestable` (= m - n_with_p_value), `n_selection_biased`,
    `n_descriptive_runs`."""
    if family not in ("raw", "alpha", "all"):
        raise ValueError(f"famille inconnue : {family!r} (raw, alpha, all)")
    if test not in ("brier", "zero_one"):
        raise ValueError(f"test inconnu : {test!r} (brier, zero_one)")
    use_brier = test == "brier" and kind == "class_specific"

    def in_family(target: str) -> bool:
        return family == "all" or family_of(target) == family

    descriptive = sorted(DESCRIPTIVE_HORIZONS)
    not_descriptive = f"run.horizon NOT IN ({','.join('?' for _ in descriptive)})"
    targets = [t for (t,) in conn.execute(
        f"SELECT DISTINCT target FROM run WHERE status = 'done' AND {not_descriptive} ORDER BY target",
        descriptive) if in_family(t)]
    brier_runs: dict[str, tuple[str, float]] = {}
    if use_brier:
        for run_id, target, dm_stat, p_value in conn.execute(
                "SELECT run.run_id, run.target, b.dm_stat, b.p_value FROM dm_brier_result b JOIN run ON b.run_id = run.run_id "
                f"WHERE b.p_value IS NOT NULL AND run.status = 'done' AND {not_descriptive}", descriptive):
            if in_family(target) and not is_nan(p_value):
                p = float(p_value)
                brier_runs[run_id] = (target, one_sided_better_p(p, dm_stat) if one_sided else p)
    rows = conn.execute(
        "SELECT run.run_id, run.target, dm_result.dm_stat, dm_result.p_value, dm_result.loss FROM dm_result "
        "JOIN run ON dm_result.run_id = run.run_id "
        "WHERE dm_result.kind = ? AND dm_result.p_value IS NOT NULL AND run.status = 'done' "
        f"AND dm_result.sample = 'holdout' AND {not_descriptive}",
        (kind, *descriptive),
    ).fetchall()
    per_target: dict[str, list[float]] = {}
    legacy_loss: dict[str, list[float]] = {}
    for run_id, target, dm_stat, p_value, loss in rows:
        if run_id in brier_runs or not in_family(target) or is_nan(p_value):
            continue
        p = float(p_value)
        if one_sided:
            p = one_sided_better_p(p, dm_stat)
        # Méthode 2 (ADR 0008) : le test porte sur la DIRECTION. Une cible qui en a un l'utilise seul ; une cible qui n'a que des p-values
        # sur les 4 classes (méthode 1, biaisées vers le rejet pour une baseline qui prédit toujours la même classe) les garde, faute de mieux.
        (per_target if loss == "direction" else legacy_loss).setdefault(target, []).append(p)
    for target, ps in legacy_loss.items():
        per_target.setdefault(target, ps)
    # Un run a UNE p-value : celle du Brier s'il en a une, sinon celle du 0/1. Le minimum de Sidak porte sur tous les runs de la cible.
    brier_by_target: dict[str, list[float]] = {}
    for target, p in brier_runs.values():
        brier_by_target.setdefault(target, []).append(p)
    test_used: dict[str, str] = {}
    for target, ps in brier_by_target.items():
        zero_one = per_target.get(target, [])
        test_used[target] = "brier" if min(ps) <= min(zero_one, default=1.0) else "zero_one"
        per_target[target] = ps + zero_one
    for target in per_target:
        test_used.setdefault(target, "zero_one")
    observed = {target: (min(ps), len(ps)) for target, ps in per_target.items()}
    biased = {t for (t,) in conn.execute(
        "SELECT DISTINCT run.target FROM dm_result JOIN run ON dm_result.run_id = run.run_id "
        f"WHERE dm_result.kind = ? AND dm_result.sample = 'last_wf_fold' AND run.status = 'done' "
        f"AND {not_descriptive}",
        (kind, *descriptive)) if in_family(t)} - set(observed)
    n_descriptive_runs = conn.execute(
        f"SELECT COUNT(*) FROM run WHERE status = 'done' AND NOT ({not_descriptive})", descriptive).fetchone()[0]

    p_values: dict[str, float] = {}
    for target in targets:
        if target in observed:
            p_min, k = observed[target]
            p_values[target] = p_min if k == 1 else float(-np.expm1(k * np.log1p(-p_min)))
        else:
            p_values[target] = 1.0

    result = benjamini_hochberg(p_values, alpha=alpha, method=method)
    for target, r in result["results"].items():
        p_min, k = observed.get(target, (None, 0))
        untestable = target not in observed
        r["untestable"] = untestable
        r["selection_biased"] = target in biased
        r["best_run_p_value"] = p_min
        r["n_runs_with_p_value"] = k
        r["test_used"] = test_used.get(target)          # le test du run au plus petit p (celui qui décide)
        r["baseline"] = {"brier": "taux de hausse de l'entraînement", "zero_one": "baseline 0/1 du run"}.get(test_used.get(target))
        if untestable:
            r["significant"] = False
    result["n_with_p_value"] = len(observed)
    result["n_untestable"] = result["n_tested"] - len(observed)
    result["n_selection_biased"] = len(biased & set(targets))
    result["n_bh_significant"] = sum(1 for r in result["results"].values() if r["significant"])
    result["n_descriptive_runs"] = int(n_descriptive_runs)
    result["n_by_test"] = {name: sum(1 for t in targets if test_used.get(t) == name) for name in ("brier", "zero_one")}
    result["test"] = "brier" if use_brier else "zero_one"
    return result
