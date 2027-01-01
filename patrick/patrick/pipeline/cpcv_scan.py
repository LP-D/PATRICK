"""Balayage CPCV (validation croisée combinatoire purgée), l'autre voie de validation de `run_pipeline` (`validation.scheme == "cpcv"`).

Sorti de `engine.py` le 01/01/2027 sans rien changer au calcul (VF24). Les étapes partagées avec le walk-forward restent dans `engine` et sont
appelées par lui (`engine._fit_eval`...) : le profileur et les tests qui les remplacent là-bas agissent aussi ici. `engine` importe ce module
au moment du balayage, pas au chargement, sinon les deux s'attendraient l'un l'autre."""
from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.preprocessing import RobustScaler

from patrick.config.schema import RunConfig
from patrick.core.run_log import run_logger
from patrick.features.target import non_flat_mask
from patrick.models.fit_options import fit_options
from patrick.pipeline import engine, parallel
from patrick.pipeline.fold_selection import _select_batch
from patrick.pipeline.leaderboard import Leaderboard
from patrick.tracking import db as trackdb
from patrick.validation import cpcv as cpcv_module
from patrick.validation.metrics import metrics

log = run_logger()


def _cpcv_interaction_formulas(pool: pd.DataFrame, y: pd.Series, config: RunConfig, target_col: str,
                                groups: list[tuple[int, int]], combos: list[tuple[int, ...]],
                                max_horizon: int, embargo_bars: int | None) -> dict[tuple[int, ...], list[str]]:
    """One formula set per CPCV combination, discovered on that combination's
    training bars only -- purged for `max_horizon` (the longest label window of
    the run, so no horizon's labels reach a test group) and embargoed. The
    pilot labels `y` are those of the median horizon; the formulas serve every
    horizon, so the purge uses the longest one."""
    formulas: dict[tuple[int, ...], list[str]] = {}
    for combo in combos:
        split = cpcv_module.build_split(groups, combo, max_horizon, embargo_bars,
                                        post_test_purge_bars=config.validation.cpcv_post_test_purge_bars)
        rows = np.asarray(y.index.isin(pool.index[split.train_mask]))
        formulas[combo] = engine._discover_formulas_on_rows(pool, y, rows, config, target_col)
    return formulas


def _combo_feature_pool(feature_pool: list[str], all_formulas: list[str], combo_formulas: list[str]) -> list[str]:
    """`feature_pool` without the interaction columns of the other combinations' formula sets (order preserved)."""
    foreign = set(all_formulas) - set(combo_formulas)
    return [f for f in feature_pool if f not in foreign]


def run_cpcv_scan(raw: pd.DataFrame, config: RunConfig, base_pool: pd.DataFrame, target_col: str,
                    conn, run_ids: dict[int, str], seed: int, snapshot_id: str,
                    universe: engine._FoldUniverse | None = None
                    ) -> tuple[Leaderboard, dict, dict, pd.DataFrame, list[str], list[str]]:
    """Phase 6.1 (P6.1) -- CPCV scan, AS AN ALTERNATIVE to the walk-forward
    scan (`config.validation.scheme == "cpcv"`), never a replacement.

    Accepted, documented limitations (out of scope for P6.1, whose purpose
    is to make PBO satisfiable via more blocks -- not to close other
    channels):
    - Parametric features (EGARCH/Kalman/.../particle filter) are fit ONCE
      over the whole history (`fit_end_idx=None`, like the production
      model), not per combination -- re-fitting per combination would
      require a fit mechanism on a train SPLIT INTO NON-CONTIGUOUS SEGMENTS
      that `vol_models.py`/`spike.py` (designed for a simple `fit_end_idx`
      prefix) do not support today. Residual leak risk on THESE families
      only, in CPCV mode only.
    - No terminal holdout (Phase 2.1), no per-combination Optuna tuning, no
      Diebold-Mariano: these mechanisms rely on walk-forward's "single
      boundary, train=prefix" topology (`_FoldContext`/`ctx.prepare`), not
      directly transposable to the CPCV topology (train=complement of
      scattered groups) within this session's scope.
    - Purge and embargo are STRUCTURAL here (always applied at both
      boundaries of every test group, `validation/cpcv.py`), not governed by
      `validation.purge`/`embargo_enabled` (optional in walk-forward, where
      the measured effect was negligible on a SINGLE boundary) -- CPCV
      structurally exposes more boundaries, hence more potential leak
      surface to close by construction.

    Interaction formulas (when the "interactions" family is on): discovered
    per combination on its training bars (`_cpcv_interaction_formulas`) --
    they used to be discovered once on group 0, a TEST group of 6 combinations
    out of 21 (audit 2026-10-19). Class thresholds / regimes of `run_target`: fitted per
    combination on its training dates too when `validation.cpcv_thresholds_per_combo` (every new
    run since 2026-11-24); runs stored before keep the group-0 fit they were made with.

    Universe reduction (`universe`, when enabled): decided per combination
    on `split.train_mask` -- the non-contiguous train complement, purged
    and embargoed -- so no test group of that combination ever influences
    which series it may use (the branch version decided once, at a date
    CPCV test groups can precede).

    Returns (board, trial_ids, n_trials_per_run, full_pool, feature_pool,
    interaction_formulas) -- the first three elements follow the same
    contract as the walk-forward scan (pluggable into the rest of
    `run_pipeline`: CSV export, `final_best`, etc.); the last three expose
    the full pool already built over the whole history (single fit, see
    limitation above) so that the final model-export block REUSES it as-is
    rather than rebuilding it a second time."""
    n_groups, k_test = config.validation.n_groups, config.validation.k_test_groups
    all_dates = raw.index
    n_bars = len(all_dates)
    groups = cpcv_module.build_groups(n_bars, n_groups)
    combos = cpcv_module.all_combinations(n_groups, k_test)
    paths = cpcv_module.path_assignment(n_groups, k_test)
    group_combo_to_path = {(g, ci): p for p, entries in paths.items() for g, ci in entries}
    group_of_date = np.empty(n_bars, dtype=int)
    for gi, (start, end) in enumerate(groups):
        group_of_date[start:end + 1] = gi
    group_of_date = pd.Series(group_of_date, index=all_dates)

    log.info(f"[CPCV] N={n_groups} groups, k={k_test} -> {len(combos)} combinations, "
             f"{len(paths)} reconstructed backtest paths.")

    param_pool = engine.build_parametric_pool(raw, config, fit_end_idx=None, conn=conn, snapshot_id=snapshot_id)
    full_pool = pd.concat([base_pool, param_pool], axis=1)
    full_pool = full_pool.loc[:, ~full_pool.columns.duplicated()]

    # Interactions: one formula set per combination, discovered on that combination's training bars only; the
    # exported model gets its own, discovered on the whole history (nothing is evaluated on it).
    interaction_formulas: list[str] = []
    combo_formulas: dict[tuple[int, ...], list[str]] = {}
    all_formulas: list[str] = []
    if "interactions" in config.features.families:
        horizons = config.objective.horizons
        pilot_y, _, _ = engine.run_target(full_pool, config, target_col, horizons[len(horizons) // 2], groups[0][1] + 1)
        combo_formulas = _cpcv_interaction_formulas(full_pool, pilot_y, config, target_col, groups, combos,
                                                    max(horizons), config.validation.embargo_bars)
        interaction_formulas = engine._discover_formulas_on_rows(full_pool, pilot_y, np.ones(len(pilot_y), dtype=bool),
                                                          config, target_col)
        all_formulas = list(dict.fromkeys(f for fs in (*combo_formulas.values(), interaction_formulas) for f in fs))
        log.info(f"  [INTERACTIONS] {len(all_formulas)} distinct formulas over {len(combos)} combinations "
                 f"(discovered per combination, training bars only).")
        full_pool = pd.concat([full_pool, engine._apply_interaction_formulas(full_pool, all_formulas)], axis=1)

    feature_pool = [c for c in full_pool.columns if c != target_col]
    feature_position = {name: i for i, name in enumerate(feature_pool)}

    board = Leaderboard()
    trial_ids: dict[tuple, int] = {}
    n_trials_per_run: dict[str, int] = {h: 0 for h in run_ids.values()}

    for horizon in config.objective.horizons:
        run_id = run_ids[horizon]
        target_series, reg_r, _thr = engine.run_target(full_pool, config, target_col, horizon, groups[0][1] + 1)
        idx = target_series.index
        date_group = group_of_date.reindex(idx)
        reg_al = reg_r.reindex(idx).fillna("NORMAL").values
        X_pool_df = full_pool[feature_pool].reindex(idx)
        X_all = engine._finite_features(X_pool_df.values, f"CPCV (h={horizon}d)")
        y_all = target_series.values.astype(int)
        train_ok = non_flat_mask(target_series)
        # Seuils et régimes de chaque combinaison ajustés sur SES dates d'entraînement (purgées, sous embargo) : jamais sur un groupe qui
        # sera son test. Mêmes lignes que la cible partagée (les jours plats ne dépendent pas de l'ajustement), étiquettes propres.
        combo_labels: dict[int, tuple[np.ndarray, np.ndarray]] = {}
        if config.validation.cpcv_thresholds_per_combo:
            for ci, combo in enumerate(combos):
                fit_split = cpcv_module.build_split(groups, combo, horizon, embargo_bars=config.validation.embargo_bars,
                                                    post_test_purge_bars=config.validation.cpcv_post_test_purge_bars)
                t_c, r_c, _ = engine.run_target(full_pool, config, target_col, horizon, groups[0][1] + 1,
                                         fit_dates=all_dates[fit_split.train_mask])
                combo_labels[ci] = (t_c.reindex(idx).to_numpy().astype(int), r_c.reindex(idx).fillna("NORMAL").to_numpy())

        for regime in config.objective.regimes:
            regime_sel = (reg_al == regime) if regime != "GLOBAL" else np.ones(len(idx), dtype=bool)

            def prep_combo(ci, combo, horizon=horizon, regime=regime, idx=idx, regime_sel=regime_sel,
                           y_all=y_all, X_all=X_all, train_ok=train_ok, combo_labels=combo_labels):
                """Masks, train/test labels and scaled matrices of one CPCV combination
                (None when excluded for too few rows)."""
                if ci in combo_labels:
                    y_all, reg_c = combo_labels[ci]
                    regime_sel = (reg_c == regime) if regime != "GLOBAL" else np.ones(len(idx), dtype=bool)
                split = cpcv_module.build_split(groups, combo, horizon,
                                                 embargo_bars=config.validation.embargo_bars,
                                                 post_test_purge_bars=config.validation.cpcv_post_test_purge_bars)
                train_dates = set(all_dates[split.train_mask])
                test_dates = set(all_dates[split.test_mask])
                tr_mask = np.asarray([d in train_dates for d in idx]) & regime_sel & train_ok
                te_mask = np.asarray([d in test_dates for d in idx]) & regime_sel

                y_tr, y_te = y_all[tr_mask], y_all[te_mask]
                if (len(y_tr) < config.validation.min_train_rows
                        or len(y_te) < config.validation.min_test_rows):
                    log.warning(f"  [WARN] CPCV combo {combo} excluded (h={horizon}d regime={regime}): "
                                f"train={len(y_tr)} (min {config.validation.min_train_rows}), "
                                f"test={len(y_te)} (min {config.validation.min_test_rows}).")
                    return None

                where = f"CPCV combo {combo} (h={horizon}d regime={regime})"
                combo_feats = _combo_feature_pool(feature_pool, all_formulas, combo_formulas.get(combo, []))
                if universe is not None and universe.enabled:
                    combo_feats = universe.features(combo_feats, split.train_mask,
                                                    f"CPCV combo {combo} (h={horizon}d)")
                X_combo = X_all
                if len(combo_feats) != len(feature_pool):
                    X_combo = X_all[:, [feature_position[f] for f in combo_feats]]
                sc = RobustScaler()
                X_tr_full = engine._finite_scaled(sc.fit_transform(X_combo[tr_mask]), where)
                X_te_full = engine._finite_scaled(sc.transform(X_combo[te_mask]), where)
                return {"te_mask": te_mask, "y_tr": y_tr, "y_te": y_te, "X_tr_full": X_tr_full, "X_te_full": X_te_full}

            grid = list(config.selection.n_features_grid)
            jobs = parallel.resolve_jobs(len(grid) * len(config.sampler.candidates) * len(config.models.algos))
            pre_fit: dict[tuple, tuple] = {}
            combo_cache: dict[int, dict | None] = {}
            if jobs > 1:
                # Sprint 2 (exact): every combination prepared once, every selection and fit of
                # this (horizon, regime) computed by worker processes, consumed below in the
                # sequential order (`PATRICK_SCAN_JOBS`).
                combo_cache = {ci: prep_combo(ci, combo) for ci, combo in enumerate(combos)}
                valid = [ci for ci in range(len(combos)) if combo_cache[ci] is not None]
                sel_items = [(combo_cache[ci]["X_tr_full"], combo_cache[ci]["y_tr"], n) for ci in valid for n in grid]
                sel_cols = iter(_select_batch(conn, target_col, horizon, snapshot_id, config, sel_items, seed, jobs))
                cols_of = {(ci, n): next(sel_cols) for ci in valid for n in grid}
                fit_keys = [(n, sampler_name, algo, ci) for n in grid for sampler_name in config.sampler.candidates
                            for algo in config.models.algos for ci in valid]
                fit_results = parallel.run_ordered(
                    [("fit_eval", (combo_cache[ci]["X_tr_full"][:, cols_of[(ci, n)]], combo_cache[ci]["y_tr"],
                                  combo_cache[ci]["X_te_full"][:, cols_of[(ci, n)]], combo_cache[ci]["y_te"],
                                  sampler_name, algo, seed),
                      {"calibration": config.models.calibration, "uniqueness_weights_enabled": False,
                       **({"metric_digits": config.validation.metric_digits} if config.validation.metric_digits != 4 else {}),
                       **fit_options(config, horizon)})
                     for n, sampler_name, algo, ci in fit_keys], jobs)
                pre_fit = dict(zip(fit_keys, fit_results, strict=True))

            for n_feat in grid:
                for sampler_name in config.sampler.candidates:
                    for algo in config.models.algos:
                        path_buf = {p: {"dates": [], "y_true": [], "y_pred": [], "y_proba": []}
                                    for p in paths}

                        for ci, combo in enumerate(combos):
                            prepared = combo_cache[ci] if jobs > 1 else prep_combo(ci, combo)
                            if prepared is None:
                                continue
                            te_mask, y_te = prepared["te_mask"], prepared["y_te"]
                            if jobs > 1:
                                met, y_pred, confidence = pre_fit[(n_feat, sampler_name, algo, ci)]
                            else:
                                cols = engine._select(conn, target_col, horizon, snapshot_id,
                                               config, prepared["X_tr_full"], prepared["y_tr"], n_feat, seed)
                                X_tr_n, X_te_n = prepared["X_tr_full"][:, cols], prepared["X_te_full"][:, cols]

                                met, y_pred, confidence = engine._fit_eval(
                                    X_tr_n, prepared["y_tr"], X_te_n, y_te, sampler_name, algo, seed,
                                    calibration=config.models.calibration,
                                    uniqueness_weights_enabled=False,  # P6.2: spans undefined on scattered train
                                    metric_digits=config.validation.metric_digits, **fit_options(config, horizon))

                            test_idx_dates = idx[te_mask]
                            test_groups_of_rows = date_group.reindex(test_idx_dates).values
                            for gi in combo:
                                row_sel = test_groups_of_rows == gi
                                if not row_sel.any():
                                    continue
                                p = group_combo_to_path.get((gi, ci))
                                if p is None:
                                    continue
                                buf = path_buf[p]
                                buf["dates"].extend(str(d.date()) for d in test_idx_dates[row_sel])
                                buf["y_true"].extend(y_te[row_sel].tolist())
                                buf["y_pred"].extend(np.asarray(y_pred)[row_sel].tolist())
                                buf["y_proba"].extend(
                                    confidence[row_sel].tolist() if confidence is not None
                                     else [None] * int(row_sel.sum()))

                            trial_key = (horizon, regime, n_feat, sampler_name, algo)
                            if trial_key not in trial_ids:
                                trial_ids[trial_key] = trackdb.create_trial(
                                    conn, run_id, regime, algo, sampler_name, n_feat,
                                    selector=config.selection.method)
                                n_trials_per_run[run_id] += 1
                            trial_id = trial_ids[trial_key]
                            trackdb.add_fold_metrics(conn, trial_id, fold_index=ci, split="test", metrics=met)

                        # Path reassembly (P6.1): one prediction row per path,
                        # performance metric PER PATH -- never a single point.
                        path_metric_values: dict[int, float] = {}
                        trial_id = trial_ids.get((horizon, regime, n_feat, sampler_name, algo))
                        for p, buf in path_buf.items():
                            if not buf["dates"] or trial_id is None:
                                continue
                            trackdb.add_predictions(
                                conn, trial_id, fold_index=p, split="test",
                                ts=buf["dates"], y_true=buf["y_true"], y_pred=buf["y_pred"],
                                y_proba=buf["y_proba"] if any(v is not None for v in buf["y_proba"]) else None,
                                path_id=p,
                            )
                            path_met = metrics(np.array(buf["y_true"]), np.array(buf["y_pred"]),
                                               digits=config.validation.metric_digits)
                            path_metric_values[p] = path_met.get("F1_dir", float("nan"))
                            # `split="test_path"` (never "test", already used per-combination
                            # above): allows `stats.pbo_for_target_cpcv` to rebuild a
                            # (trial x path) matrix without mixing with the per-combination
                            # metrics -- same mechanism as `pbo_for_target` (walk-forward),
                            # just a different `split`/`fold_index` (path, not fold).
                            trackdb.add_fold_metrics(conn, trial_id, fold_index=p,
                                                      split="test_path", metrics=path_met)

                        dist = cpcv_module.path_performance_distribution(path_metric_values)
                        board.add(horizon=horizon, regime=regime, N=n_feat, sampler=sampler_name, algo=algo,
                                  scheme="cpcv", n_paths=dist["n_paths"],
                                  F1_dir_median=dist["median"], F1_dir_q05=dist["q05"],
                                  F1_dir_q95=dist["q95"], F1_dir_std=dist["std"],
                                  # `F1_dir` (median) feeds the leaderboard's existing sort
                                  # (`board.best(metric="F1_dir")`) without duplicating this logic.
                                  F1_dir=dist["median"])

    # The exported model sees base + parametric + ITS formulas, not the other combinations' (`predict` rebuilds
    # exactly `interaction_formulas`).
    export_feature_pool = _combo_feature_pool(feature_pool, all_formulas, interaction_formulas)
    return board, trial_ids, n_trials_per_run, full_pool, export_feature_pool, interaction_formulas
