"""Orchestrator for the complete pipeline: ingestion -> feature construction ->
walk-forward (regime/horizon/fold) -> selection×sampler×N×algo grid -> best
model -> Optuna tuning on the top-K -> leaderboard + exported model.

Generalizes, into a single command, the manual sequence
VIX_FINAL_FEATURES -> VIX_FINAL_ML_SCAN -> VIX_FINAL_OPTUNA.

Phase 0 (correctness): the "parametric" features (EGARCH/Kalman/HMM/AR/MA/
ARMA/ARIMA from vol_models.py, particle filter from spike.py) estimate global
parameters before producing a causal recursive output — estimating them once
over the whole history (as before this fix) leaks information from one
fold's test into another fold's train, even though the point-by-point output
is itself causal (see `tests/pipeline/test_leakage.py`, future-corruption test). The
feature pool is therefore split in two:
- `build_base_feature_pool`: technical/spike(excluding the particle
  filter)/macro — pure rolling windows, no global parameter, computed once.
- `build_parametric_pool`: parametric vol_models + particle filter, re-fit
  per fold via `fit_end_idx` (the fold's train only), cached per fold cut
  (independent of horizon, hence `n_wf_folds` variants, not
  `n_wf_folds × n_horizons`).
Interactions are discovered once on the pilot fold (as before) but their
FORMULAS (deterministic, algebraic) are reapplied to each fold's pool — no
leak: a formula applied to values already correctly recomputed per fold
reintroduces nothing.

Phase 1 (SQLite persistence): every evaluation (not just the winning one) is
written to `~/.patrick/patrick.db` — one `run` row per (target, horizon) of
the config (they share the same `snapshot_id`), one `trial` row per
(regime, N, sampler, algo) combination actually tested, one `fold_metric`
row per (trial, fold, metric), one `prediction` row per test observation.
The existing CSV/leaderboard is not replaced, only complemented: the
database serves Phase 2 (statistical validity), not a replacement of the
current export.
"""
from __future__ import annotations

import ast
import hashlib
import json
import logging
import os
import time
import traceback
import uuid
from dataclasses import dataclass, field
from dataclasses import replace as dc_replace

import numpy as np
import pandas as pd
from sklearn.preprocessing import RobustScaler

from patrick.config import defaults as D
from patrick.config.schema import RunConfig
from patrick.config.targets import refuse_non_target
from patrick.core import compute_cost
from patrick.core.clock import utc_today
from patrick.core.numeric import is_nan
from patrick.core.run_log import run_logger
from patrick.data import alignment
from patrick.data import quality as quality_module
from patrick.data.ingest import ensure_launchable_target, ingest, load_snapshot
from patrick.data.session_calendar import (
    CURRENT_SESSION_RULE,
    classify_asset_class,
)
from patrick.data.sources import daily_bars
from patrick.data.sources.yfinance_source import clean_symbol, download_ohlc
from patrick.data.store import DataStore
from patrick.features import calendar as feat_calendar
from patrick.features import (
    column_memo,
    cross_market,
    crypto_context,
    equity_context,
    equity_fundamentals,
    guida,
    kalman_variants,
    long_cycle,
    optional_families,
    parametric_parallel,
    pool_cache,
    spike,
    technical,
    vol_models,
)
from patrick.features import lookback as feature_lookback
from patrick.features import macro as feat_macro
from patrick.features.alpha_target import baseline_price_series, run_target
from patrick.features.fracdiff import fracdiff_level
from patrick.features.interactions import (
    INTERACTION_TYPES,
    apply_interaction,
    discover_interactions,
)
from patrick.features.sanitize import finite_features, finite_scaled
from patrick.features.target import non_flat_mask, spec_for
from patrick.models import calibration as calibration_lib
from patrick.models import deep as deep_module
from patrick.models import registry
from patrick.models import value as value_lib
from patrick.models.fit_options import fit_options, recency_weights
from patrick.models.registry import get_classifier
from patrick.models.sequential_forest import SequentialBootstrapRandomForestClassifier
from patrick.models.uniqueness import (
    average_uniqueness,
    build_indicator_matrix,
    effective_sample_size,
)
from patrick.pipeline import (
    early_stop_shadow,
    mem_cache,
    parallel,
    pause,
    scan_checkpoint,
)

# A20 : tests de Diebold-Mariano contre les baselines (pipeline/dm_tests.py), réexportés sous leurs noms d'origine.
from patrick.pipeline.dm_tests import (  # noqa: F401 -- réexport : engine.dm_brier, engine._dm_losses... restent valables
    _BASELINE_KIND_TO_KEY,
    _COMMON_BASELINE_KEY,
    LOGLOSS_EPS,
    _best_baseline_among,
    _dm_against_baselines,
    _dm_losses,
    dm_brier,
    dm_logloss,
)
from patrick.pipeline.identity import (  # noqa: F401 -- réexport : engine._config_hash reste valable (B7)
    _ALPHA_FIELDS,
    _config_hash,
    _features_payload,
    _fracdiff_levels,
)
from patrick.pipeline.leaderboard import Leaderboard
from patrick.selection import preselect, universe_reduction
from patrick.selection._common import RANKING_VERSION
from patrick.selection.registry import select_features
from patrick.selection.shap_select import shap_order
from patrick.selection.stability import feature_selection_stability
from patrick.tracking import champions, phase_timing_log
from patrick.tracking import db as trackdb
from patrick.tracking import history as trackhistory
from patrick.tracking import holdout_diagnostic as trackholdout
from patrick.tracking import kpi_summary as trackkpi
from patrick.tracking import stats as trackstats
from patrick.tracking.export import export_best_model
from patrick.tuning.bounds import bounds_note
from patrick.tuning.optuna_runner import (
    InnerCVInfeasible,
    init_storage,
    safe_resample,
    study_name_for,
    tune_config,
    tune_config_task,
    tuning_jobs,
)
from patrick.validation import cpcv as cpcv_module
from patrick.validation import direction as direction_lib
from patrick.validation.baselines import compute_baselines
from patrick.validation.embargo import embargo_mask
from patrick.validation.forecast_tests import MIN_BLOCKS
from patrick.validation.metrics import align_proba, metrics
from patrick.validation.placebo import placebo_verdict
from patrick.validation.purge import purge_mask
from patrick.validation.walkforward import build_fold_cuts, describe_folds

logger = logging.getLogger(__name__)
log = run_logger()


_finite_features = finite_features
_finite_scaled = finite_scaled


def _sanitize_lookback_windows(windows: list[int], min_allowed: int, label: str) -> list[int]:
    """Phase 3 (feature/hyperparams-lookbacks) -- defensive floor applied
    right before `features/technical.py` is called, protecting the YAML/CLI
    path (`RunConfig` has no pydantic-level bounds, see
    `config/schema.py::TechnicalLookbacksConfig` docstring) the same way
    `webapp/forms.py::_parse_technical_lookbacks` already protects the
    web-form path. `min_allowed=1` (returns/zscore/ma_ratio/rolling_vol): a
    window<=0 either crashes (`rolling(w<0)`, pandas ValueError) or, worse,
    passes SILENTLY for `returns()` specifically -- `safe_pct_change(series,
    w<0)` never raises; pandas' `Series.pct_change(periods=negative)` shifts
    the OTHER direction and silently returns a forward-looking (look-ahead
    leak) value instead (measured, see tests/features/test_technical_lookbacks.py).
    `min_allowed=2` (ohlc_vol_windows): `yang_zhang_vol` divides by
    `(window - 1)`, so window=1 raises ZeroDivisionError deep in the
    pipeline. Same discipline as `_finite_features` above: invalid entries
    are dropped and reported, never silently kept, and never allowed to
    crash the whole run over one bad configured value."""
    kept = [w for w in windows if isinstance(w, int) and not isinstance(w, bool) and w >= min_allowed]
    dropped = [w for w in windows if w not in kept]
    if dropped:
        log.warning(f"  [WARN] {label}: invalid lookback window(s) {dropped} ignored "
                    f"(must be an integer >= {min_allowed}) — computed with {kept or 'no window'}.")
    return kept


def _stationary_raw(raw: pd.DataFrame, config: RunConfig, target_col: str) -> pd.DataFrame:
    """`raw` dont chaque niveau, sauf ceux dont la cible a besoin tels quels (son propre prix, et celui de l'indice de référence d'une cible alpha), devient
    son niveau différencié fractionnairement sous le même nom : les noms, donc la réduction d'univers et les modèles exportés, ne changent pas."""
    keep = {target_col}
    if config.objective.target_kind == "alpha" and config.objective.benchmark:
        keep.add(clean_symbol(config.objective.benchmark))
    out = raw.copy()
    for col in raw.columns:
        if col not in keep:
            out[col] = fracdiff_level(raw[col])
    return out


def build_base_feature_pool(raw: pd.DataFrame, config: RunConfig, target_col: str) -> pd.DataFrame:
    """Features causal by construction (rolling windows/lags, no globally
    estimated parameter): technical, spike (excluding the particle filter),
    macro, + the target's OHLC vol estimators. Computed once, shared across
    all folds/horizons of a run — no leak risk (see module docstring).

    Cached on disk per (raw content, feature config, feature code) --
    `features/pool_cache.py`. The target's OHLC is fetched at build time
    (not part of the snapshot): the cached pool freezes it per vintage."""
    return pool_cache.cached("base", raw, {**_features_payload(config), "target_col": target_col},
                             lambda: _build_base_feature_pool(raw, config, target_col))


def _column_settings_key(config: RunConfig) -> str:
    """Tout ce qui règle les variables d'une série (familles, fenêtres, modèles de vol...) : la part « réglages » de la clé de
    `column_memo`, la même que celle du cache disque."""
    return json.dumps(_features_payload(config), sort_keys=True, default=str)


def _build_base_feature_pool(raw: pd.DataFrame, config: RunConfig, target_col: str) -> pd.DataFrame:
    families = config.features.families
    guida_on = config.features.enable_guida_features
    guida_windows = list(D.GUIDA_LOOKBACKS) if guida_on else None
    parts: list[pd.DataFrame] = [_stationary_raw(raw, config, target_col) if _fracdiff_levels(config) else raw]

    # Phase 3 (feature/hyperparams-lookbacks): sanitized once, outside the
    # per-column loop below (`_sanitize_lookback_windows` is pure/cheap, but
    # there is no reason to repeat the same filtering + [WARN] print once
    # per raw column).
    lb = config.features.technical_lookbacks
    returns_windows = _sanitize_lookback_windows(lb.returns_windows, 1, "returns_windows")
    zscore_windows = _sanitize_lookback_windows(lb.zscore_windows, 1, "zscore_windows")
    ma_ratio_windows = _sanitize_lookback_windows(lb.ma_ratio_windows, 1, "ma_ratio_windows")
    rolling_vol_windows = _sanitize_lookback_windows(lb.rolling_vol_windows, 1, "rolling_vol_windows")
    ohlc_vol_windows = _sanitize_lookback_windows(lb.ohlc_vol_windows, 2, "ohlc_vol_windows")

    def column_parts(s: pd.Series, col: str) -> list[pd.DataFrame]:
        out: list[pd.DataFrame] = []
        if "technical" in families:
            out.append(technical.build_technical_features(
                s, prefix=col, guida_windows=guida_windows,
                returns_windows=returns_windows, zscore_windows=zscore_windows,
                ma_ratio_windows=ma_ratio_windows, rolling_vol_windows=rolling_vol_windows))
        if "spike" in families:
            out.append(spike.build_spike_features_base(s, prefix=col, guida_windows=guida_windows))
        if "vol_models" in families:
            out.append(vol_models.build_vol_model_features_base(
                s, prefix=col, models=config.features.vol_models, guida_windows=guida_windows))
        if "long_cycle" in families:
            out.append(long_cycle.build_long_cycle_features(s, prefix=col))
        return out

    # Passe de prédictions : les morceaux d'une série déjà vue par un autre horizon sont relus (`features/column_memo.py`).
    memo = column_memo.active()
    settings_key = _column_settings_key(config) if memo is not None else None
    for col in raw.columns:
        if col in D.MACRO_ONLY_COLUMNS:
            continue    # extended FRED data: "macro" family only, built below
        s = raw[col]
        if memo is None:
            parts.extend(column_parts(s, col))
        else:
            parts.extend(memo.parts(("base", col, column_memo.series_digest(s), settings_key),
                                    lambda s=s, col=col: column_parts(s, col)))

    if "macro" in families and config.universe.fred_series:
        macro_cols = list(config.universe.fred_series.keys())
        parts.append(feat_macro.build_macro_features(raw, macro_cols, guida_windows=guida_windows, fracdiff=_fracdiff_levels(config)))

    if guida_on:
        parts.append(guida.build_guida_estimated_features(raw))

    # CHANTIER (feature/equity-asset-class): off by default
    # (`enable_fundamentals_features`), same short-circuit pattern as
    # `guida_on` above -- `build_equity_fundamentals_features` itself is a
    # no-op (empty DataFrame) for a non-equity target, but the flag check
    # here also skips the fundamentals fetch call entirely when off,
    # matching `enable_guida_features`'s "unchanged default pool" guarantee.
    if config.features.enable_fundamentals_features:
        parts.append(equity_fundamentals.build_equity_fundamentals_features(
            config.objective.target_symbol, raw.index))

    # Stock targets: position against the home index / euro-area composite (empty for any other target).
    if config.features.enable_equity_context_features:
        parts.append(equity_context.build_equity_context_features(raw, config.objective.target_symbol))

    # ADR 0035 : contexte d'une cible crypto (vide pour toute autre cible), tension de marché croisée, calendrier.
    if config.features.enable_crypto_context_features:
        parts.append(crypto_context.build_crypto_context_features(raw, config.objective.target_symbol))
    if config.features.enable_cross_market_features:
        parts.append(cross_market.build_cross_market_features(raw, config.objective.target_symbol))
    if config.features.enable_calendar_features:
        parts.append(feat_calendar.build_calendar_features(raw.index, target_col))
    if config.features.enable_cross_sectional_features:          # I29 : rang parmi les pairs de l'univers
        from patrick.features import cross_section
        parts.append(cross_section.build_cross_section_features(raw, config.objective.target_symbol, list(config.universe.yf_tickers)))
    if config.features.enable_cot_features:                      # I31 : positionnement CFTC (matières premières, change, S&P 500)
        from patrick.features import cot
        parts.append(cot.build_cot_features(raw.index, config.objective.target_symbol))
    if config.features.enable_macro_surprise_features:           # I30 : surprises des publications américaines
        from patrick.features import macro_surprise
        parts.append(macro_surprise.build_macro_surprise_features(raw, dict(config.universe.fred_series)))

    # A4 : sentiment des nouvelles de la cible et ton des banques centrales, point-in-time ; refusé si l'historique est trop court.
    if config.features.enable_text_features:
        from patrick.features import text_features
        parts.append(text_features.build_text_features(raw.index, config.objective.target_symbol))

    if optional_families.chosen(families):                       # QT26 à QT33 : la cible seule, sur option
        start = config.universe.start_date
        parts.append(optional_families.build(
            raw, config, load_ohlc=lambda: download_ohlc(config.objective.target_symbol, start),
            load_bars=lambda: daily_bars.close_and_volume(config.objective.target_symbol, start, raw.index[-1])))

    if "technical" in families:
        ohlc = download_ohlc(config.objective.target_symbol, config.universe.start_date)
        if ohlc is not None:
            ohlc_aligned = ohlc.reindex(raw.index).ffill()
            parts.append(technical.ohlc_vol_features(ohlc_aligned, prefix=target_col, windows=ohlc_vol_windows))

    pool = pd.concat(parts, axis=1)
    pool = pool.loc[:, ~pool.columns.duplicated()]
    return pool


def build_parametric_pool(raw: pd.DataFrame, config: RunConfig,
                           fit_end_idx: int | None,
                           test_end_idx: int | None = None,
                           conn=None, snapshot_id: str | None = None,
                           donor: RunConfig | None = None) -> pd.DataFrame:
    """Parametric vol_models (EGARCH/Kalman/HMM/AR/MA/ARMA/ARIMA) + particle
    filter (spike) — re-estimated on `raw.iloc[:fit_end_idx]` only (the
    fold's train), applied causally over the whole history with no
    re-estimation. `fit_end_idx=None`: fit on the whole series (used for the
    final production model, which no longer has a test set to protect).

    `test_end_idx` (correction report, D2 -> N1): end of the current TEST
    fold. `raw` covers the whole dataset (not just this fold), so without
    this bound EGARCH would apply `.fix()` on a series extending well beyond
    the fold -- a `variance_bounds` leak channel measured as real but inert
    on realistic data (D2), closed here by construction at zero cost
    (measured free). Ignored by the other parametric models (causal
    recursions unaffected, see `vol_models._PARAMETRIC_MODELS` docstring).

    `conn`/`snapshot_id`: forwarded to `vol_models.build_vol_model_features_parametric`'s
    cache (migration 0015) when both are given -- this is the single
    production funnel that repeats identically per fold (walk-forward) or
    across separate runs of the same snapshot (CPCV, single fit). Does not
    cover `spike.build_spike_features_parametric` (particle filter) -- out
    of scope for this workstream (EGARCH/Kalman/HMM only, per the O1-O5
    scope decision).

    Cached on disk per (raw content, feature config, fit cut, feature code)
    -- `features/pool_cache.py` -- which also covers the particle filter the
    DB cache above does not.

    `donor` (duel de fin de run) : la configuration du run dont le pool paramétrique des MÊMES données à la MÊME coupe est déjà en cache
    disque. Le filtre particulaire d'une série ne dépend que de la série et de la coupe : quand les deux pools en ont un, celui-ci reprend
    les séries du donneur au lieu de les refaire (`_donor_particles`). Le pool obtenu est celui d'un calcul complet, au bit près. EGARCH et
    les autres modèles de vol sont déjà partagés par le cache SQLite ci-dessus ; un modèle propre à ce pool (l'ancien `kalman` d'un
    champion face au `kalman_mm` du challenger) est toujours calculé."""
    payload = {**_features_payload(config), "fit_end_idx": fit_end_idx, "test_end_idx": test_end_idx}
    return pool_cache.cached(
        "parametric", raw, payload,
        lambda: _build_parametric_pool(raw, config, fit_end_idx, test_end_idx, conn, snapshot_id,
                                       particle=_donor_particles(raw, config, fit_end_idx, test_end_idx, donor)))


# Nom de la colonne du filtre particulaire d'une série dans le pool paramétrique (`spike.build_spike_features_parametric`). Un nom faux ne
# peut rien changer au résultat : la forme du pool donneur ne correspondrait plus, et rien ne serait repris (`_donor_particles`).
PARTICLE_SUFFIX = "particle_vol"


def _parametric_column_names(columns: list[str], families: list[str], models: list[str]) -> list[str] | None:
    """Les colonnes du pool paramétrique que construit `_build_parametric_pool` sur ces séries, dans l'ordre ; None si un modèle de vol
    n'a pas de nom de sortie connu."""
    selected = [m for m in models if m in vol_models._PARAMETRIC_MODELS]
    if any(m not in vol_models._MODEL_OUTPUT_COLUMN for m in selected):
        return None
    names: list[str] = []
    for col in columns:
        if "vol_models" in families:
            names.extend(f"{col}_{vol_models._MODEL_OUTPUT_COLUMN[m]}" for m in selected)
        if "spike" in families:
            names.append(f"{col}_{PARTICLE_SUFFIX}")
    return names


def _donor_particles(raw: pd.DataFrame, config: RunConfig, fit_end_idx: int | None, test_end_idx: int | None,
                     donor: RunConfig | None) -> pd.DataFrame | None:
    """Les colonnes du filtre particulaire (une par série, dans l'ordre des séries) que le pool paramétrique de `donor` sur les mêmes
    données (`raw`) et la même coupe a déjà en cache disque, ou None (pas de donneur, pas de filtre d'un côté ou de l'autre, pool absent
    du cache, forme inattendue) : le pool se calcule alors entièrement, comme avant.

    Pourquoi c'est exact : `spike.particle_filter_vol` ne lit que la série, la coupe (`fit_end_idx`) et ses paramètres par défaut (graine
    comprise) ; la clé du cache garantit le même contenu de `raw`, la même coupe et le même code des variables. La forme du pool donneur est
    vérifiée colonne par colonne (aucun doublon écarté) : chaque colonne reprise est bien le filtre de sa série."""
    if donor is None or "spike" not in config.features.families or "spike" not in donor.features.families:
        return None
    columns = [c for c in raw.columns if c not in D.MACRO_ONLY_COLUMNS]
    expected = _parametric_column_names(columns, donor.features.families, donor.features.vol_models)
    if not columns or expected is None or len(set(expected)) != len(expected):
        return None
    pool = pool_cache.peek("parametric", raw,
                           {**_features_payload(donor), "fit_end_idx": fit_end_idx, "test_end_idx": test_end_idx})
    if pool is None or list(pool.columns) != expected or not pool.index.equals(raw.index):
        return None
    return pool[[f"{col}_{PARTICLE_SUFFIX}" for col in columns]]


def _build_parametric_pool(raw: pd.DataFrame, config: RunConfig, fit_end_idx: int | None,
                           test_end_idx: int | None, conn, snapshot_id: str | None,
                           particle: pd.DataFrame | None = None) -> pd.DataFrame:
    """`particle` : le filtre particulaire de chaque série, déjà calculé sur ces données à cette coupe (`_donor_particles`) ; repris tel
    quel à la place de son calcul, à la même place dans le pool."""
    families = config.features.families
    parts: list[pd.DataFrame] = []
    # Extended FRED data (`D.MACRO_ONLY_FRED_SERIES`) feeds the macro family
    # only: no EGARCH/Kalman/particle filter on those columns.
    macro_only = [c for c in raw.columns if c in D.MACRO_ONLY_COLUMNS]
    if macro_only:
        raw = raw.drop(columns=macro_only)

    n_jobs = parametric_parallel.resolve_jobs(
        len(raw.columns), int(raw.memory_usage(deep=True).sum()))

    def vol_part(s: pd.Series, col: str) -> pd.DataFrame:
        return vol_models.build_vol_model_features_parametric(
            s, prefix=col, models=config.features.vol_models,
            fit_end_idx=fit_end_idx, test_end_idx=test_end_idx,
            conn=conn, snapshot_id=snapshot_id)

    def column_parts(s: pd.Series, col: str) -> list[pd.DataFrame]:
        out: list[pd.DataFrame] = []
        if "vol_models" in families:
            out.append(vol_part(s, col))
        if "spike" in families:
            out.append(spike.build_spike_features_parametric(s, prefix=col, fit_end_idx=fit_end_idx))
        return out

    # Passe de prédictions (`features/column_memo.py`) : l'ajustement d'une série déjà faite par un autre horizon est relu. Jamais avec
    # le cache SQLite des modèles de vol (`conn`), dont les lectures et écritures restent celles d'avant. La clé dit aussi où le calcul a
    # lieu (processus ou workers, décidé comme avant sur le cadre entier) : un morceau relu vient toujours du même chemin de calcul.
    memo = column_memo.active() if conn is None else None
    if particle is not None and "spike" in families and memo is None and list(particle.columns) == [
            f"{col}_{PARTICLE_SUFFIX}" for col in raw.columns]:
        # Duel de fin de run : le filtre de chaque série vient du pool du run ; seuls les modèles de vol se calculent, par le même chemin
        # que d'ordinaire (cache SQLite, workers). Chaque série garde ses morceaux dans le même ordre : modèles de vol, puis filtre.
        log.info(f"  [POOL] particle filter: {len(raw.columns)} series reused from this run's pool (same data, same cut)")
        if "vol_models" not in families:
            per_column: list[list[pd.DataFrame]] = [[] for _ in raw.columns]
        elif n_jobs > 1:
            per_column = parametric_parallel.build_column_parts(raw, ["vol_models"], config.features.vol_models, fit_end_idx,
                                                                test_end_idx, conn, snapshot_id, n_jobs)
        else:
            per_column = [[vol_part(raw[col], col)] for col in raw.columns]
        for col, col_parts in zip(raw.columns, per_column, strict=True):
            parts.extend(col_parts)
            parts.append(particle[[f"{col}_{PARTICLE_SUFFIX}"]])
    elif memo is not None and len(raw.columns):
        settings_key = (_column_settings_key(config), fit_end_idx, test_end_idx, n_jobs > 1)
        keys = {col: ("parametric", col, column_memo.series_digest(raw[col]), settings_key) for col in raw.columns}
        found = {col: memo.get(key) for col, key in keys.items()}
        missing = [col for col in raw.columns if found[col] is None]
        if missing:
            if n_jobs > 1:
                computed = parametric_parallel.build_column_parts(raw[missing], families, config.features.vol_models, fit_end_idx,
                                                                  test_end_idx, conn, snapshot_id, n_jobs)
            else:
                computed = [column_parts(raw[col], col) for col in missing]
            for col, col_parts in zip(missing, computed, strict=True):
                memo.put(keys[col], col_parts)
                found[col] = col_parts
        for col in raw.columns:
            parts.extend(found[col])
    elif n_jobs > 1:
        # Sprint 2 (exact): same parts, same order, computed by worker processes
        # (`PATRICK_PARAMETRIC_JOBS`, default 1 = the sequential loop below).
        parts = parametric_parallel.build_parts(raw, families, config.features.vol_models, fit_end_idx,
                                                test_end_idx, conn, snapshot_id, n_jobs)
    else:
        for col in raw.columns:
            parts.extend(column_parts(raw[col], col))

    if not parts:
        return pd.DataFrame(index=raw.index)
    pool = pd.concat(parts, axis=1)
    pool = pool.loc[:, ~pool.columns.duplicated()]
    return pool


def _discover_interaction_formulas(pool: pd.DataFrame, config: RunConfig,
                                     target_col: str, pilot_split_idx: int) -> list[str]:
    """Discovers the interaction formulas (VIX_FINAL_FEATURES) on the pilot
    fold (first fold's train) — returns the retained column names, which
    encode the feature pair + interaction type (see `INTERACTION_TYPES`),
    reusable as-is by `_apply_interaction_formulas` on the pool (base +
    parametric) of any fold."""
    pilot_horizon = config.objective.horizons[len(config.objective.horizons) // 2]
    pilot_target, _, _ = run_target(pool, config, target_col, pilot_horizon, pilot_split_idx)
    pilot_cut_date = pool.index[pilot_split_idx]
    return _discover_formulas_on_rows(pool, pilot_target, np.asarray(pilot_target.index < pilot_cut_date),
                                      config, target_col)


def _discover_formulas_on_rows(pool: pd.DataFrame, y: pd.Series, rows: np.ndarray,
                                config: RunConfig, target_col: str) -> list[str]:
    """Interaction discovery (see `_discover_interaction_formulas`) from the
    rows of `y` where `rows` is True -- features and labels of those rows and
    nothing else: the caller decides which bars discovery may know about
    (the first fold's train in walk-forward, one combination's purged train
    complement in CPCV)."""
    y_tr = y.values[rows].astype(int)
    if len(y_tr) < 100:
        log.info("  [INTERACTIONS] not enough training rows to discover formulas — step skipped.")
        return []

    feature_cols = [c for c in pool.columns if c != target_col]
    X_tr = pool.loc[y.index[rows], feature_cols].fillna(0.0)

    inter_df = discover_interactions(
        X_tr, y_tr,
        top_base=config.features.interact_top_base,
        top_pairs=config.features.interact_top_pairs,
        final_n=config.features.interact_final_n,
        seed=config.output.seed,
    )
    return list(inter_df.columns)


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
        formulas[combo] = _discover_formulas_on_rows(pool, y, rows, config, target_col)
    return formulas


def _combo_feature_pool(feature_pool: list[str], all_formulas: list[str], combo_formulas: list[str]) -> list[str]:
    """`feature_pool` without the interaction columns of the other combinations' formula sets (order preserved)."""
    foreign = set(all_formulas) - set(combo_formulas)
    return [f for f in feature_pool if f not in foreign]


def _apply_interaction_formulas(pool: pd.DataFrame, formula_names: list[str]) -> pd.DataFrame:
    """Applies already-discovered interaction formulas (column names encoding
    pair + type) to `pool`'s values — a deterministic algebraic/rolling-
    window operation, with no leak risk as long as `pool` itself is correct
    for the fold in question."""
    if not formula_names:
        return pd.DataFrame(index=pool.index)
    # Colonnes réunies dans un dict puis assemblées d'un coup : `full_inter[col] = …` dans la boucle fragmentait le DataFrame (PerformanceWarning
    # par colonne, des dizaines de Mo de journal, et une copie de tout le bloc à chaque insertion).
    columns: dict[str, pd.Series] = {}
    for col_name in formula_names:
        for tname, fn in INTERACTION_TYPES.items():
            marker = f"__{tname}__"
            if marker in col_name:
                a_name, b_name = col_name.split(marker, 1)
                if a_name in pool.columns and b_name in pool.columns:
                    try:
                        # N2: `apply_interaction` (never `fn` directly) --
                        # carries the anti-inf guard, indispensable HERE: a
                        # formula sound on the pilot fold can see its
                        # denominator go to ~0 on another fold.
                        columns[col_name] = apply_interaction(fn, pool[a_name], pool[b_name])
                    except (TypeError, ValueError) as exc:
                        # Only the exceptions the underlying pandas/numpy
                        # elementwise arithmetic (INTERACTION_TYPES) can
                        # actually raise here (bad dtype, misaligned
                        # shapes) -- `apply_interaction` already neutralizes
                        # a ~0 denominator (±inf -> NaN), so this is not
                        # expected to fire in the common case. Logged
                        # (never silent) with the offending column name.
                        logger.warning(
                            "interaction %r skipped for fold pool: %s", col_name, exc)
                break
    return pd.DataFrame(columns, index=pool.index)


def build_full_feature_pool(raw: pd.DataFrame, config: RunConfig, target_col: str,
                             interaction_formulas: list[str] | None = None,
                             base_pool: pd.DataFrame | None = None) -> pd.DataFrame:
    """Base + parametric (single whole-history fit, `fit_end_idx=None`) +
    already-discovered interaction formulas, deduplicated -- the "rebuild the
    full pool matching an already-exported model bundle" recipe, shared by
    `predict.py::predict_live` and both entry points of `explain.py`
    (`explain_last_prediction`, `compute_drift_for_ticker_horizon`), which
    used to duplicate this exact sequence three times. Not the per-fold pool
    used during a scan (`_FoldPoolBuilder`/`build_parametric_pool(fit_end_idx=cut)`)
    -- this always fits parametric features on the whole history, matching
    what `tracking.export.export_best_model` trained the persisted model on.

    `base_pool`: `build_base_feature_pool(raw, config, target_col)`, from a caller that already built it to look at it first
    (`rolling_row_complete`)."""
    if base_pool is None:
        base_pool = build_base_feature_pool(raw, config, target_col)
    full_pool = pd.concat([base_pool, build_parametric_pool(raw, config, fit_end_idx=None)], axis=1)
    full_pool = full_pool.loc[:, ~full_pool.columns.duplicated()]
    if interaction_formulas:
        inter = _apply_interaction_formulas(full_pool, interaction_formulas)
        full_pool = pd.concat([full_pool, inter], axis=1)
    return full_pool


def rolling_row_complete(base_pool: pd.DataFrame, feature_names: list[str], interaction_formulas: list[str], t: pd.Timestamp) -> bool:
    """False when the row of `t` in the full pool will miss one of `feature_names`, whatever the parametric fits (most of a pool's
    cost) give: `build_full_feature_pool` takes the columns of `base_pool` as they are (the base copy is kept on a duplicate name) and
    computes the interactions between two of them by the same formulas. A feature `base_pool` cannot decide (parametric, or an
    interaction with a parametric operand) is not judged here: True does not mean that the full row is complete."""
    if t not in base_pool.index:
        return False
    wanted = set(feature_names)
    own = base_pool.loc[[t], [c for c in base_pool.columns if c in wanted]]
    inter = _apply_interaction_formulas(base_pool, [f for f in interaction_formulas if f in wanted]).loc[[t]]
    return all(bool(np.isfinite(part.to_numpy(dtype=float)).all()) for part in (own, inter))


class _FoldPoolBuilder:
    """Builds and caches (per fold cut, independent of horizon) the full
    base+parametric+interactions pool of a fold."""

    def __init__(self, raw: pd.DataFrame, config: RunConfig, target_col: str,
                 base_pool: pd.DataFrame, fold_cuts: list[int],
                 conn=None, snapshot_id: str | None = None,
                 interaction_formulas: list[str] | None = None, max_bytes: int | None = None,
                 donor_config: RunConfig | None = None):
        self.raw = raw
        self.config = config
        self.target_col = target_col
        self.base_pool = base_pool
        self.fold_cuts = fold_cuts
        self.conn = conn
        self.snapshot_id = snapshot_id
        # Duel de fin de run : la configuration du run dont les pools paramétriques des mêmes données et des mêmes coupes sont déjà en
        # cache ; leurs séries identiques sont reprises (`build_parametric_pool`, `donor`).
        self.donor_config = donor_config
        # A30 (200 idées) : un pool par coupure, borné en octets (moitié du budget des caches du run) ; un pool évincé est reconstruit,
        # relu du cache disque des pools, à l'identique.
        self._cache = mem_cache.ByteLRU(max_bytes if max_bytes is not None else mem_cache.run_budget_bytes() // 2)
        self.interaction_formulas: list[str] = []
        if interaction_formulas is not None:
            # Formulas already discovered by another builder on the same pilot training bars (the total-window
            # screening builder shares the fold builder's): no second discovery.
            self.interaction_formulas = list(interaction_formulas)
        elif "interactions" in config.features.families:
            self._init_interactions()

    def _merge_base_and_parametric(self, cut_idx: int) -> pd.DataFrame:
        # D2 -> N1: `cut_idx` is both the end of train and the start of test
        # for its fold (`fold_cuts[k]`) -- the end of THIS test fold is
        # therefore the next cut in the same list (`fold_cuts[k+1]`), or None
        # beyond the last known fold (no truncation, original behavior).
        pos = self.fold_cuts.index(cut_idx)
        test_end_idx = self.fold_cuts[pos + 1] if pos + 1 < len(self.fold_cuts) else None
        param_pool = build_parametric_pool(self.raw, self.config, fit_end_idx=cut_idx,
                                            test_end_idx=test_end_idx,
                                            conn=self.conn, snapshot_id=self.snapshot_id,
                                            donor=self.donor_config)
        merged = pd.concat([self.base_pool, param_pool], axis=1)
        return merged.loc[:, ~merged.columns.duplicated()]

    def _init_interactions(self) -> None:
        pilot_cut = self.fold_cuts[0]
        pilot_pool = self._merge_base_and_parametric(pilot_cut)
        self.interaction_formulas = _discover_interaction_formulas(
            pilot_pool, self.config, self.target_col, pilot_cut)
        log.info(f"  [INTERACTIONS] {len(self.interaction_formulas)} formulas discovered (pilot fold).")
        inter = _apply_interaction_formulas(pilot_pool, self.interaction_formulas)
        self._cache.put(pilot_cut, pd.concat([pilot_pool, inter], axis=1))

    def _build(self, cut_idx: int) -> pd.DataFrame:
        merged = self._merge_base_and_parametric(cut_idx)
        if self.interaction_formulas:
            inter = _apply_interaction_formulas(merged, self.interaction_formulas)
            merged = pd.concat([merged, inter], axis=1)
        return merged

    def get(self, cut_idx: int) -> pd.DataFrame:
        return self._cache.get_or_compute(cut_idx, lambda: self._build(cut_idx))


class _FoldUniverse:
    """Candidate-universe reduction decided per fold (`selection/
    universe_reduction.py`): the features a fold may use are `feature_pool`
    minus those of the series dropped on THAT fold's training bars. One
    decision per distinct training mask (memoized: the holdout diagnostic
    and Optuna re-evaluations reuse the fold's decision). Disabled
    (`reduction_corr_threshold=None`): `features()` returns `feature_pool`
    unchanged, nothing is computed."""

    def __init__(self, raw: pd.DataFrame, target_col: str, config: RunConfig):
        self.threshold = config.universe.reduction_corr_threshold
        self.lookback = config.universe.reduction_lookback
        self.raw_columns = list(raw.columns)
        self.candidates = raw[[c for c in raw.columns if c != target_col]]
        self._decisions: dict[bytes, universe_reduction.ReductionResult] = {}
        self._logged: set[bytes] = set()
        self._owners: dict[str, frozenset[str] | None] = {}

    @property
    def enabled(self) -> bool:
        return self.threshold is not None

    @staticmethod
    def _key(train_mask: np.ndarray) -> bytes:
        mask = np.asarray(train_mask, dtype=bool)
        return np.packbits(mask).tobytes() + len(mask).to_bytes(8, "little")

    def decision(self, train_mask: np.ndarray) -> universe_reduction.ReductionResult | None:
        if not self.enabled:
            return None
        key = self._key(train_mask)
        if key not in self._decisions:
            self._decisions[key] = universe_reduction.reduce_on_mask(
                self.candidates, train_mask, self.threshold, lookback=self.lookback)
        return self._decisions[key]

    def features(self, feature_pool: list[str], train_mask: np.ndarray, label: str) -> list[str]:
        result = self.decision(train_mask)
        if result is None:
            return feature_pool
        feats = universe_reduction.mask_features(feature_pool, result.dropped, self.raw_columns, self._owners)
        key = self._key(train_mask)
        if key not in self._logged:
            self._logged.add(key)
            log.info(universe_reduction.summary_line(label, result, self.candidates.shape[1], len(feats),
                                                     len(feature_pool), self.threshold))
        return feats

    def prefix_mask(self, end_pos: int) -> np.ndarray:
        """Training bars of a walk-forward fold / the holdout: positions < `end_pos`."""
        return np.arange(len(self.candidates)) < end_pos


@dataclass
class FoldData:
    """Output of `_FoldContext.prepare()` — a named object rather than a
    positional tuple: Phase 1 (persistence) needs `test_dates` (one date per
    test row, for the `prediction` table) in addition to what Phase 0 already
    used, and an 8th positional element was becoming unreadable/fragile to
    call."""
    X_tr: np.ndarray
    y_tr: np.ndarray
    X_te: np.ndarray
    y_te: np.ndarray
    test_start: str
    test_end: str
    test_dates: list[str]
    baselines: dict | None = None
    baseline_predictions: dict | None = None
    # Phase 6.2 (P6.2) -- uniqueness weights (one value per X_tr row, same
    # order) + observation x bar indicator matrix (for the sequential
    # bootstrap) + effective sample size (sum of uniquenesses, ALWAYS
    # computed -- a property of the labels, independent of the sampler).
    sample_weight: np.ndarray | None = None
    ind_matrix: np.ndarray | None = None
    effective_n: float | None = None
    # Column names of X_tr/X_te: the run's feature pool, minus the features
    # of the series this fold's universe reduction dropped (`_FoldUniverse`).
    feature_names: list[str] | None = None
    # Objectif « valeur exacte » : rendements à l'horizon des lignes d'entraînement et de test, bornes de classe du test.
    value: ValueData | None = None


@dataclass
class ValueData:
    """Ce qu'un modèle de valeur exacte (`models/value.py`) lit en plus des classes : rendements à l'horizon (train, test), bornes
    q25 / q75 de chaque ligne de test (son régime) et le trou à laisser avant les erreurs hors échantillon (l'horizon)."""
    r_tr: np.ndarray
    r_te: np.ndarray
    lo_te: np.ndarray
    hi_te: np.ndarray
    gap: int = 0
    sign_first: bool = False
    distribution: str = "residuals"        # I27 : `models.value_distribution`


def _value_data(config: RunConfig, target_series: pd.Series, tr_mask: np.ndarray, te_mask: np.ndarray, horizon: int) -> ValueData | None:
    """Les rendements et bornes des lignes retenues, pour un run de valeur exacte seulement (`None` sinon)."""
    if config.objective.task != "value":
        return None
    ret, bounds = target_series.attrs.get("ret"), target_series.attrs.get("bounds")
    if ret is None or bounds is None:
        raise ValueError("objectif « valeur exacte » : la cible n'a pas de rendements attachés (features/target.py)")
    r = ret.reindex(target_series.index).to_numpy(dtype=float)
    b = bounds.reindex(target_series.index)
    return ValueData(r[tr_mask], r[te_mask], b["lo"].to_numpy(dtype=float)[te_mask], b["hi"].to_numpy(dtype=float)[te_mask], int(horizon),
                     spec_for(config).sign_first, config.models.value_distribution)


class _FoldContext:
    """Prepares X_tr/y_tr/X_te/y_te for a given (horizon, fold, regime) —
    used by both the main scan and the post-Optuna re-evaluation, to
    guarantee that both passes apply exactly the same logic (masks, purge,
    embargo, scaling)."""

    def __init__(self, pool_builder: _FoldPoolBuilder, target_col: str, feature_pool: list[str],
                 config: RunConfig, all_dates: pd.DatetimeIndex, fold_cuts: list[int],
                 universe: _FoldUniverse | None = None, max_bytes: int | None = None, holdout_follows: bool = False):
        self.pool_builder = pool_builder
        # ADR 0045 : un holdout terminal suit `all_dates` (domaine walk-forward tronqué à `n_wf`) ; aucun pli ne teste alors les h dernières
        # lignes avant lui quand `validation.holdout_boundary_purge` est vrai.
        self.holdout_follows = holdout_follows
        self.target_col = target_col
        self.feature_pool = feature_pool
        self.config = config
        self.all_dates = all_dates
        self.fold_cuts = fold_cuts
        self.universe = universe
        # A3 (200 idées, « PreparedFoldCache ») : les plis déjà préparés, par (horizon, pli, régime, repères) ; le réglage, le
        # diagnostic du holdout et la comparaison au repère les relisent. Borné en octets (moitié du budget des caches du run).
        self._prepared = mem_cache.ByteLRU(max_bytes if max_bytes is not None else mem_cache.run_budget_bytes() // 2)

    def fold_features(self, fold_idx: int) -> list[str]:
        """Feature pool of fold `fold_idx`, after the universe reduction
        decided on its training bars (every bar before its cut)."""
        if self.universe is None:
            return self.feature_pool
        cut = self.fold_cuts[fold_idx]
        return self.universe.features(self.feature_pool, self.universe.prefix_mask(cut), f"fold {fold_idx + 1}")

    def prepare(self, horizon: int, fold_idx: int, regime: str,
                want_baselines: bool = False,
                external_regime_series: pd.Series | None = None) -> FoldData | None:
        """`external_regime_series` (CHANTIER B, feature/model-categories-
        comparison): when provided, `regime` is matched against THIS series
        instead of the CALM/NORMAL/STRESS price-level classifier
        `build_target` computes internally (`reg_r` below) -- a DIFFERENT,
        pre-existing regime concept (quantiles of the price LEVEL, not the
        causal HMM volatility regime of `features/regime_detection.py`).
        `None` (every existing call site, unchanged) preserves the exact
        original behavior -- this parameter is purely additive. Rows where
        `external_regime_series` is NaN (e.g. not enough history yet for the
        HMM to have produced a label) are excluded from both train and test,
        never silently included in either.

        Un pli préparé sans `external_regime_series` est gardé (`self._prepared`) et rendu tel quel à la demande suivante : personne
        ne modifie un `FoldData` après coup (les sous-ensembles de colonnes `X[:, cols]` sont des copies)."""
        if external_regime_series is not None:
            return self._prepare(horizon, fold_idx, regime, want_baselines, external_regime_series)
        key = (int(horizon), int(fold_idx), str(regime))
        if not want_baselines and (key, True) in self._prepared:
            # Le balayage a préparé ce pli avec ses repères : mêmes tableaux, repères retirés (la demande ne les voulait pas).
            full = self._prepared.get((key, True))
            return None if full is None else dc_replace(full, baselines=None, baseline_predictions=None)
        return self._prepared.get_or_compute((key, bool(want_baselines)),
                                             lambda: self._prepare(horizon, fold_idx, regime, want_baselines, None))

    def _prepare(self, horizon: int, fold_idx: int, regime: str, want_baselines: bool,
                 external_regime_series: pd.Series | None) -> FoldData | None:
        cfg = self.config
        cut, nxt = self.fold_cuts[fold_idx], self.fold_cuts[fold_idx + 1]
        cut_date, nxt_date = self.all_dates[cut], self.all_dates[nxt - 1]
        pool = self.pool_builder.get(cut)

        target_series, reg_r, thr = run_target(pool, cfg, self.target_col, horizon, cut)
        idx = target_series.index
        tr_mask = np.asarray(idx < cut_date)
        te_mask = np.asarray((idx >= cut_date) & (idx <= nxt_date))
        if external_regime_series is not None:
            reg_al = external_regime_series.reindex(idx).values
            # pd.notna guard first: comparing pd.NA/NaN == regime returns
            # pd.NA (not False), which would corrupt the boolean mask below.
            sel = np.asarray([bool(pd.notna(r)) and r == regime for r in reg_al])
        else:
            reg_al = reg_r.reindex(idx).fillna("NORMAL").values
            sel = (reg_al == regime) if regime != "GLOBAL" else np.ones(len(idx), dtype=bool)
        tr_mask = tr_mask & sel & non_flat_mask(target_series)
        te_mask = te_mask & sel

        if cfg.validation.purge:
            tr_mask = purge_mask(idx, tr_mask, self.all_dates, horizon, cut_date)
        if cfg.validation.embargo_enabled:
            e = cfg.validation.embargo_bars if cfg.validation.embargo_bars is not None else horizon
            te_mask = embargo_mask(idx, te_mask, cut_date, e)
        bound = len(self.all_dates) - int(horizon)
        if cfg.validation.holdout_boundary_purge and self.holdout_follows and nxt > bound:
            # ADR 0045 : l'étiquette d'une ligne de test à moins de h séances du holdout est faite de ses cours (la sélection les voyait).
            # Le dernier pli en perd h lignes ; à h252, plus long qu'un pli, il disparaît et l'avant-dernier est raccourci.
            te_mask = te_mask & np.asarray(idx < self.all_dates[max(bound, cut)])

        y_tr = target_series.values[tr_mask].astype(int)
        y_te = target_series.values[te_mask].astype(int)
        if (len(y_tr) < cfg.validation.min_train_rows
                or len(y_te) < cfg.validation.min_test_rows):
            # Correction report, D3: the guard already existed (min_train_rows/
            # min_test_rows) but excluded the fold SILENTLY -- the C3 debugging
            # incident (last walk-forward fold collapsed to 10-13 test rows,
            # `None` returned without a word) showed this forces manually
            # instrumenting the code to understand an incomplete Optuna/SCAN
            # budget. Explicit warning now systematic.
            log.warning(f"  [WARN] fold {fold_idx + 1} excluded (h={horizon}d regime={regime}): "
                        f"train={len(y_tr)} (min {cfg.validation.min_train_rows}), "
                        f"test={len(y_te)} (min {cfg.validation.min_test_rows}).")
            return None

        feature_names = self.fold_features(fold_idx)
        X_pool_df = pool[feature_names].reindex(idx)
        where = f"fold {fold_idx + 1} (h={horizon}d regime={regime})"
        sc = RobustScaler()
        X_tr = _finite_scaled(
            sc.fit_transform(_finite_features(X_pool_df.values[tr_mask], f"{where} train")), where)
        X_te = _finite_scaled(
            sc.transform(_finite_features(X_pool_df.values[te_mask], f"{where} test")), where)
        test_dates = [str(d.date()) for d in idx[te_mask]]

        # Phase 6.2 (P6.2): label spans [position, position+horizon] of the
        # TRAIN observations on the fold's bar grid (`self.all_dates`, not
        # `idx` -- `idx` has gaps, see `build_target`, "flat" rows and series
        # tail removed, whereas label overlap must be reasoned about on the
        # actual bar calendar). Local window (not the whole history): bounds
        # the indicator matrix size to the train block's actual size, not
        # thousands of days of history.
        train_dates = idx[tr_mask]
        start_positions_global = self.all_dates.get_indexer(train_dates)
        valid = start_positions_global >= 0
        if valid.all() and len(start_positions_global):
            min_pos = int(start_positions_global.min())
            n_bars_local = int(start_positions_global.max()) + horizon - min_pos + 1
            local_positions = start_positions_global - min_pos
            ind_matrix = build_indicator_matrix(local_positions, horizon, n_bars_local)
            avg_uniqueness = average_uniqueness(ind_matrix)
            effective_n = effective_sample_size(avg_uniqueness)
            sample_weight = avg_uniqueness
        else:
            ind_matrix, sample_weight, effective_n = None, None, float(len(y_tr))

        baselines = None
        baseline_predictions = None
        if want_baselines:
            # A single computation (return_predictions=True): the aggregated
            # metrics (leaderboard) AND the raw predictions (Diebold-Mariano,
            # Phase 2.5) come from the same pass, no redundant second call.
            baseline_predictions = compute_baselines(
                baseline_price_series(pool, cfg, self.target_col), target_series, idx, tr_mask, te_mask,
                y_tr, y_te, horizon, thr, reg_r, return_predictions=True)
            baselines = {name: metrics(y_te, pred, digits=cfg.validation.metric_digits)
                         for name, pred in baseline_predictions.items()}

        return FoldData(X_tr, y_tr, X_te, y_te, str(cut_date.date()), str(nxt_date.date()),
                         test_dates, baselines, baseline_predictions,
                         sample_weight, ind_matrix, effective_n, feature_names,
                         value=_value_data(cfg, target_series, tr_mask, te_mask, horizon))


def _pre(config: RunConfig) -> dict:
    """`{"pre": ...}` des options de présélection (CO31, OP33), vide pour un run qui n'en utilise pas."""
    options = preselect.options_of(config.selection)
    return {"pre": options} if options else {}


def _selector_config_hash(config: RunConfig, n_feat: int, seed: int) -> str:
    """S2: only the selector parameters that actually reach `select_features`/
    `shap_rank` -- method, the requested N, `shap_sample`, `pool_prefilter`,
    seed. Deliberately excludes `sampler`/`algo`/model hyperparameters and
    `selection.track_stability`: none of them are ever passed into
    `_select()`, confirmed by direct reading of every call site -- including
    one would make two selector configs that produce the SAME result look
    different (needless cache misses); omitting one that mattered would make
    two DIFFERENT results collide under the same key (silent corruption).

    `ranking` (`selection._common.RANKING_VERSION`): the ranking rule itself
    -- a change to it (e.g. the switch to a CPU-independent tie-break)
    changes the result for identical inputs, so it must change the key."""
    payload = json.dumps({
        "method": config.selection.method, "n_feat": n_feat,
        "shap_sample": config.selection.shap_sample,
        "pool_prefilter": config.features.pool_prefilter, "seed": seed,
        "ranking": RANKING_VERSION,
        **({"shap_recent": True} if config.validation.method_version >= 2 else {}),
        **_pre(config),
    }, sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()


def _xy_data_hash(X_tr: np.ndarray, y_tr: np.ndarray) -> str:
    """The correctness guarantee of the selection cache key (see migration
    0014): `target`/`horizon`/`snapshot_id` alone under-specify the actual
    training data -- the same snapshot produces different (X_tr, y_tr) per
    regime and per fold/CPCV-combo. Measured cost on a generously-sized
    array (4000x1000, 32MB): ~40ms full SHA-256 vs ~10s for a real SHAP
    computation of the same size (0.4%) -- negligible, no cheaper summary
    hash needed."""
    h = hashlib.sha256(np.ascontiguousarray(X_tr).tobytes())
    h.update(np.ascontiguousarray(y_tr).tobytes())
    return h.hexdigest()


# Classement SHAP complet d'un jeu d'entraînement, par (empreinte de X et y, réglages du sélecteur sans N) : la sélection des N meilleures en
# est exactement le début (`selection.shap_select.shap_order`), donc la grille de N d'un même pli ne refait plus N fois le modèle pilote.
# Mémoire du processus seulement (le cache SQLite garde, lui, chaque sélection par N comme avant), bornée aux derniers jeux vus.
_SHAP_ORDERS: dict[tuple[str, str], np.ndarray] = {}
_SHAP_ORDERS_MAX = 256


def _shap_order_key(config: RunConfig, seed: int, data_hash: str) -> tuple[str, str]:
    return data_hash, _selector_config_hash(config, 0, seed)


def _remember_shap_order(key: tuple[str, str], order: np.ndarray) -> None:
    if key not in _SHAP_ORDERS and len(_SHAP_ORDERS) >= _SHAP_ORDERS_MAX:
        _SHAP_ORDERS.pop(next(iter(_SHAP_ORDERS)))
    _SHAP_ORDERS[key] = order


def _shap_order_args(config: RunConfig, X_tr: np.ndarray, y_tr: np.ndarray, seed: int) -> tuple[tuple, dict]:
    return ((X_tr, y_tr, config.features.pool_prefilter),
            {"shap_sample": config.selection.shap_sample, "seed": seed, "recent": config.validation.method_version >= 2, **_pre(config)})


_CONSTANT_NOTED: dict[str, None] = {}        # jeux d'entraînement déjà signalés (une ligne de journal par pli, pas par N)


def _note_constants(config: RunConfig, X_tr: np.ndarray, data_hash: str) -> None:
    if data_hash in _CONSTANT_NOTED:
        return
    _CONSTANT_NOTED[data_hash] = None
    while len(_CONSTANT_NOTED) > _SHAP_ORDERS_MAX:
        _CONSTANT_NOTED.pop(next(iter(_CONSTANT_NOTED)))
    if note := preselect.constant_note(X_tr, None, config.selection.drop_constant):
        log.info(note)


def _select(conn, target: str, horizon: int, snapshot_id: str,
            config: RunConfig, X_tr: np.ndarray, y_tr: np.ndarray, n_feat: int, seed: int) -> list[int]:
    pause.checkpoint()
    data_hash = _xy_data_hash(X_tr, y_tr)
    selector_hash = _selector_config_hash(config, n_feat, seed)
    cached = trackdb.get_cached_selection(conn, target, horizon, snapshot_id, data_hash, selector_hash)
    if cached is not None:
        return cached
    _note_constants(config, X_tr, data_hash)
    if config.selection.method == "shap":
        key = _shap_order_key(config, seed, data_hash)
        order = _SHAP_ORDERS.get(key)
        if order is None:
            args, kwargs = _shap_order_args(config, X_tr, y_tr, seed)
            order = shap_order(*args, **kwargs)
            _remember_shap_order(key, order)
        cols = [int(c) for c in order[:n_feat]]
    else:
        cols = [int(c) for c in select_features(config.selection.method, X_tr, y_tr, n_feat,
                                                 config.features.pool_prefilter, seed=seed,
                                                 shap_sample=config.selection.shap_sample,
                                                 shap_recent=config.validation.method_version >= 2, **_pre(config))]
    trackdb.save_cached_selection(conn, target, horizon, snapshot_id, data_hash, selector_hash, cols)
    return cols


def _select_batch(conn, target: str, horizon: int, snapshot_id: str, config: RunConfig,
                  items: list[tuple[np.ndarray, np.ndarray, int]], seed: int, jobs: int) -> list[list[int]]:
    """Same result as `[_select(conn, ..., X, y, n, seed) for X, y, n in items]`,
    with the cache misses computed by `jobs` worker processes (Sprint 2, exact):
    lookups and writes stay in this process, in the order of `items`; a key
    appearing twice is computed once. `jobs <= 1`: literally the loop above."""
    if jobs <= 1:
        return [_select(conn, target, horizon, snapshot_id, config, X, y, n, seed) for X, y, n in items]
    keys = [(_xy_data_hash(X, y), _selector_config_hash(config, n, seed)) for X, y, n in items]
    found: dict[tuple[str, str], list[int]] = {}
    todo: list[int] = []
    for i, key in enumerate(keys):
        if key in found:
            continue
        cached = trackdb.get_cached_selection(conn, target, horizon, snapshot_id, key[0], key[1])
        if cached is not None:
            found[key] = cached
        elif all(keys[j] != key for j in todo):
            todo.append(i)
            _note_constants(config, items[i][0], key[0])
    if config.selection.method == "shap":
        # Un classement complet par jeu d'entraînement distinct (et pas par N), calculé dans les processus ; chaque N en est le début.
        order_keys = [_shap_order_key(config, seed, keys[i][0]) for i in todo]
        missing = list(dict.fromkeys(k for k in order_keys if k not in _SHAP_ORDERS))
        first_item = {k: todo[order_keys.index(k)] for k in missing}
        tasks = [("shap_order", *_shap_order_args(config, items[first_item[k]][0], items[first_item[k]][1], seed)) for k in missing]
        for k, order in zip(missing, parallel.run_ordered(tasks, jobs), strict=True):
            _remember_shap_order(k, np.asarray(order))
        computed = [[int(c) for c in _SHAP_ORDERS[k][:items[i][2]]] for i, k in zip(todo, order_keys, strict=True)]
    else:
        tasks = [("select_features", (config.selection.method, items[i][0], items[i][1], items[i][2],
                                    config.features.pool_prefilter),
                  {"seed": seed, "shap_sample": config.selection.shap_sample,
                   "shap_recent": config.validation.method_version >= 2, **_pre(config)}) for i in todo]
        computed = [[int(c) for c in cols] for cols in parallel.run_ordered(tasks, jobs)]
    for i, cols in zip(todo, computed, strict=True):
        trackdb.save_cached_selection(conn, target, horizon, snapshot_id, keys[i][0], keys[i][1], cols)
        found[keys[i]] = cols
    return [found[k] for k in keys]


def _fit_eval(X_tr: np.ndarray, y_tr: np.ndarray, X_te: np.ndarray, y_te: np.ndarray,
              sampler_name: str, algo: str, seed: int, calibration: bool = False,
              sample_weight: np.ndarray | None = None, ind_matrix: np.ndarray | None = None,
              uniqueness_weights_enabled: bool = True, **algo_overrides):
    """Returns (metrics_dict, y_pred, predicted_confidence) -- the historical
    3-tuple API, see `_fit_eval_full` (which also returns P(up))."""
    met, y_pred, confidence, _p_up = _fit_eval_full(
        X_tr, y_tr, X_te, y_te, sampler_name, algo, seed, calibration=calibration,
        sample_weight=sample_weight, ind_matrix=ind_matrix,
        uniqueness_weights_enabled=uniqueness_weights_enabled, **algo_overrides)
    return met, y_pred, confidence


# Fits that fell back to the uncalibrated path because the calibration rows lacked a class of the
# model (see `_fit_eval_full`); throttles the warning. Per process.
_CALIBRATION_SKIPS = 0
# C44 : fits whose isotonic map fell back to Platt (too few calibration rows of a class). Per process.
_CALIBRATION_PLATT_FALLBACKS = 0


def _reset_calibration_skips() -> None:
    global _CALIBRATION_SKIPS, _CALIBRATION_PLATT_FALLBACKS
    _CALIBRATION_SKIPS = 0
    _CALIBRATION_PLATT_FALLBACKS = 0


def _report_calibration_skips(n_fits: int) -> None:
    """End-of-scan summary: how many scan fits ran uncalibrated because the
    calibration rows lacked a class of the model. Their scores are those of
    an uncalibrated model, not comparable to calibrated fits of the same run."""
    if _CALIBRATION_SKIPS:
        log.info(f"[CALIBRATION] {_CALIBRATION_SKIPS} of {n_fits} scan fits ran UNCALIBRATED (a class of the model "
                 "was missing from the calibration rows): their scores are not comparable to the calibrated ones.")
    if _CALIBRATION_PLATT_FALLBACKS:
        log.info(f"[CALIBRATION] {_CALIBRATION_PLATT_FALLBACKS} of {n_fits} scan fits calibrated with Platt instead of isotonic "
                 "(too few calibration rows of a class, C44).")


def _keep_rows(_sampler_name: str, _seed: int, X: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Même signature que `safe_resample`, sans rien rééchantillonner (voir « Stacking » dans `_fit_eval_full`)."""
    return X, y


def scan_algos(config: RunConfig) -> list[str]:
    """Algorithmes de la grille du scan : ceux du run, plus « Stacking » quand l'empilement est activé (walk-forward)."""
    algos = list(config.models.algos)
    return [*algos, registry.STACK_ALGO] if config.models.stacking else algos


def _fit_eval_full(X_tr: np.ndarray, y_tr: np.ndarray, X_te: np.ndarray, y_te: np.ndarray,
                   sampler_name: str, algo: str, seed: int, calibration: bool = False,
                   sample_weight: np.ndarray | None = None, ind_matrix: np.ndarray | None = None,
                   uniqueness_weights_enabled: bool = True, calibration_method: str = "isotonic",
                   calibration_gap: int = 0, value: ValueData | None = None, calibration_min_class_rows: int = 0,
                   metric_digits: int | None = 4, return_proba: bool = False, deep_skip_context_rows: bool = False,
                   extras: dict | None = None, **algo_overrides):
    """Returns (metrics_dict, y_pred, predicted_confidence, p_up), plus the (n, 4) class probabilities in class order 0..3 (or
    None) when `return_proba` (I3, `prediction.p_cls0..3`).

    `extras` : dictionnaire que l'appelant fournit pour recevoir ce qui n'entre pas dans le tuple ; un modèle de valeur exacte y met
    `r_hat` (rendements prévus des lignes de test) et `residuals` (ses erreurs hors échantillon).

    `metric_digits` (A11) : décimales des mesures, `config.validation.metric_digits` (4 pour un run enregistré, aucun arrondi pour un
    run neuf). Paramètre explicite : il passe aux processus de calcul parallèle avec le reste de `fit_kwargs`.

    `value` (objectif « valeur exacte ») : le modèle est un régresseur du rendement à l'horizon (`models/value.py`), ses
    probabilités de classes viennent de ses erreurs hors échantillon ; mêmes sorties, plus les mesures `IC`, `R2_oos`, `MAE`, `RMSE`,
    `Hit_sign`, `Cov80`, `MAE_skill`, `MZ_slope`, `Gain_sign` (`models/value.py`). Ni rééchantillonnage ni calibration isotone (la distribution des erreurs en tient lieu).
    `predicted_confidence` (probability of the predicted class, one value per
    test row) feeds `prediction.y_proba`; `p_up` (P(slight up) + P(strong
    up), roadmap bloc 3) feeds `prediction.p_up` and the `Brier_up` /
    `ECE_up` metrics -- `None` when the model has no `predict_proba`.

    `sampler_name="none"` (Phase 5.3, `models/samplers.py::_NoResample`): no
    resampling, relies on `class_weight`/`auto_class_weights` already
    hardcoded for RandomForest/LightGBM/CatBoost (`models/registry.py`) --
    XGBoost/GradientBoosting have no native multiclass equivalent and
    therefore stay unweighted in this case.

    `calibration=True` (`config.models.calibration`, method
    `config.models.calibration_method`): the train rows are split in time
    (`models/calibration.py::calibration_split`): fit | `calibration_gap`
    purged rows (label overlap, the horizon) | calibration | threshold. The
    classifier is fitted on the (resampled) fit rows only; the isotonic or
    Platt map on the REAL calibration rows; the threshold on the REAL
    threshold rows. (The Phase 5.3 path calibrated on the resampled array
    and chose the threshold on its tail -- SMOTE's synthetic rows.) Too
    short a train falls back to the uncalibrated path. C44: an isotonic map
    whose calibration rows hold fewer than `calibration_min_class_rows` rows
    of a class of the model is fitted as Platt instead (0 = no minimum).

    `sample_weight`/`ind_matrix` (Phase 6.2, P6.2): uniqueness weights and
    observation x bar indicator matrix, computed on `X_tr`/`y_tr` BEFORE
    resampling. Applied only if `sampler_name=="none"` (`Xr` then stays
    unchanged X_tr, same row order/count -- SMOTE and the other oversamplers
    synthesize observations with no real span, an accepted limitation
    documented in `SamplingConfig`). For RandomForest: sequential bootstrap
    (`SequentialBootstrapRandomForestClassifier`) rather than sklearn's
    uniform bootstrap. For other algos that support it: `sample_weight`
    passed directly to `.fit()`. Combination with `calibration=True` not
    handled (documented limitation): the calibrated path stays unweighted
    even when weights are available."""
    pause.checkpoint()
    apply_uniqueness = (uniqueness_weights_enabled and sampler_name == "none"
                         and sample_weight is not None)
    if value is not None:
        algo_overrides = {k: v for k, v in algo_overrides.items() if k != "temporal_bags"}     # I46 : classifieurs seulement
        return _fit_eval_value(X_tr, y_tr, X_te, y_te, value, algo, seed,
                               sample_weight if apply_uniqueness else None, algo_overrides, metric_digits, return_proba, extras)
    resample = safe_resample
    if algo == registry.STACK_ALGO:
        # « Stacking » coupe l'entraînement par le temps et rééchantillonne lui-même ses lignes d'ajustement : un rééchantillonnage en
        # amont collerait les lignes synthétiques à la fin et en ferait les lignes du méta-modèle.
        algo_overrides = {**algo_overrides, "sampler": sampler_name, "gap": int(calibration_gap)}
        resample = _keep_rows
    clf = get_classifier(algo, seed=seed, **algo_overrides)
    split = calibration_lib.calibration_split(len(X_tr), gap=calibration_gap) if calibration else None

    p_up = None
    classes = None
    calibrated = False
    if split is not None:
        Xf, yf = resample(sampler_name, seed, X_tr[:split.fit_end], y_tr[:split.fit_end])
        clf.fit(Xf, yf)
        y_cal = y_tr[split.cal_start:split.thr_start]
        if calibration_lib.calibration_classes_match(clf, y_cal):
            method = calibration_lib.effective_method(calibration_method, clf, y_cal, calibration_min_class_rows)
            if method != calibration_method:
                global _CALIBRATION_PLATT_FALLBACKS
                _CALIBRATION_PLATT_FALLBACKS += 1
            cal_clf = calibration_lib.fit_prefit_calibrator(
                clf, X_tr[split.cal_start:split.thr_start], y_cal, method=method)
            threshold, _ = calibration_lib.search_threshold(cal_clf, X_tr[split.thr_start:], y_tr[split.thr_start:])
            y_pred = calibration_lib.predict_with_threshold(cal_clf, X_te, threshold)
            y_proba = cal_clf.predict_proba(X_te)
            classes = list(cal_clf.classes_)
            confidence = np.array([row[classes.index(p)] if p in classes else np.nan
                                    for row, p in zip(y_proba, y_pred, strict=True)])
            p_up = calibration_lib.p_up_from_proba(y_proba, classes)
            calibrated = True
        else:
            # Like a train too short to be split: no calibration rather than a
            # crash (a rare class absent from the calibration rows -- long
            # horizons). This fit uses the uncalibrated path below.
            global _CALIBRATION_SKIPS
            _CALIBRATION_SKIPS += 1
            if _CALIBRATION_SKIPS == 1 or _CALIBRATION_SKIPS % 50 == 0:
                log.warning(f"  [WARN] calibration skipped for this fit (x{_CALIBRATION_SKIPS} so far): the "
                            f"calibration rows lack class(es) {sorted(set(np.asarray(clf.classes_).tolist()) - set(np.asarray(y_cal).tolist()))} "
                            "of the model -- uncalibrated probabilities used.")
            clf = get_classifier(algo, seed=seed, **algo_overrides)
    if not calibrated:
        Xr, yr = resample(sampler_name, seed, X_tr, y_tr)
        weight_applies = apply_uniqueness and len(Xr) == len(X_tr)
        if weight_applies and algo == "RandomForest":
            half_life = (algo_overrides.get("options") or {}).get("recency_half_life")      # AM29 : cette forêt ne passe pas par `get_classifier`
            weights = sample_weight * recency_weights(len(Xr), half_life) if half_life else sample_weight
            clf = SequentialBootstrapRandomForestClassifier(seed=seed)
            clf.fit(Xr, yr, ind_matrix=ind_matrix, sample_weight=weights)
        elif weight_applies:
            try:
                clf.fit(Xr, yr, sample_weight=sample_weight)
            except TypeError:
                clf.fit(Xr, yr)
        else:
            clf.fit(Xr, yr)
        y_pred = np.asarray(clf.predict(X_te)).ravel()
        y_proba = None
        confidence = None
        if hasattr(clf, "predict_proba"):
            try:
                y_proba = clf.predict_proba(X_te)
            except (AttributeError, ValueError):
                y_proba = None
            if y_proba is not None:
                # Les colonnes de `predict_proba` suivent `classes_`, PAS les étiquettes : `y_proba[i, y_pred]` lisait la probabilité d'une
                # autre classe (ou plantait, IndexError avalé, AUC perdue) dès qu'une classe manquait à l'entraînement.
                classes = list(getattr(clf, "classes_", range(y_proba.shape[1])))
                confidence = np.array([row[classes.index(p)] if p in classes else np.nan for row, p in zip(y_proba, y_pred, strict=True)])
                p_up = calibration_lib.p_up_from_proba(y_proba, classes)
    proba4 = align_proba(y_proba, classes)
    # A22 : un réseau à fenêtre lit, pour ses `lookback − 1` premières lignes, un contexte pris dans la fin du train (à travers la purge) ;
    # ces lignes sont écartées des mesures quand le run le demande. Les prédictions renvoyées restent entières (même longueur que y_te).
    skip = int(getattr(clf, "window", 1)) - 1 if deep_skip_context_rows and getattr(clf, "needs_history", False) else 0
    keep = slice(skip, None) if 0 < skip < len(y_te) - 1 else slice(None)
    y_m, pred_m = np.asarray(y_te)[keep], np.asarray(y_pred)[keep]
    met = metrics(y_m, pred_m, y_proba=None if proba4 is None else np.asarray(proba4)[keep], digits=metric_digits)
    if p_up is not None and len(p_up) == len(y_te):
        p_m = np.asarray(p_up)[keep]
        y_up = np.isin(y_m, calibration_lib.UP_CLASSES).astype(float)
        met["Brier_up"] = calibration_lib.brier_score(p_m, y_up)
        met["ECE_up"] = calibration_lib.expected_calibration_error(p_m, y_up)
        met["ECE_up_q"] = calibration_lib.expected_calibration_error(p_m, y_up, strategy="quantile")     # A27
        # AUC de direction (sans seuil) et F1 de la décision tirée de P(hausse), centrée sur les prédictions récentes : `validation/direction.py`
        met.update(direction_lib.direction_metrics(y_up, p_m, digits=metric_digits))
    if return_proba:
        usable = proba4 is not None and np.shape(proba4) == (len(y_te), 4)
        return met, y_pred, confidence, p_up, (proba4 if usable else None)
    return met, y_pred, confidence, p_up


def _fit_eval_value(X_tr: np.ndarray, y_tr: np.ndarray, X_te: np.ndarray, y_te: np.ndarray, value: ValueData, algo: str,
                    seed: int, sample_weight: np.ndarray | None, algo_overrides: dict, metric_digits: int | None = 4,
                    return_proba: bool = False, extras: dict | None = None):
    """Branche « valeur exacte » de `_fit_eval_full` : mêmes sorties (mesures, classe prédite, confiance, P(hausse))."""
    model = value_lib.ValueModel(algo, seed=seed, params=dict(algo_overrides), sign_first=value.sign_first,
                                 distribution=value.distribution).fit(X_tr, y_tr, value.r_tr, sample_weight=sample_weight, gap=value.gap)
    r_hat = model.predict_value(X_te)
    if extras is not None:
        extras.update(r_hat=r_hat, residuals=model.residuals_)
    proba = model.predict_proba(X_te, bounds=(value.lo_te, value.hi_te))
    best = np.argmax(proba, axis=1)
    y_pred = value_lib.CLASSES[best]
    confidence = proba[np.arange(len(best)), best]
    p_up = proba[:, 2] + proba[:, 3]
    proba4 = align_proba(proba, list(value_lib.CLASSES))
    met = metrics(y_te, y_pred, y_proba=proba4, digits=metric_digits)
    y_up = np.isin(np.asarray(y_te), calibration_lib.UP_CLASSES).astype(float)
    met["Brier_up"] = calibration_lib.brier_score(p_up, y_up)
    met["ECE_up"] = calibration_lib.expected_calibration_error(p_up, y_up)
    met["ECE_up_q"] = calibration_lib.expected_calibration_error(p_up, y_up, strategy="quantile")         # A27
    met.update(direction_lib.direction_metrics(y_up, p_up, digits=metric_digits))
    met.update({k: v for k, v in value_lib.value_metrics(value.r_te, r_hat, residuals=model.residuals_).items() if v is not None})
    if return_proba:
        return met, y_pred, confidence, p_up, proba4
    return met, y_pred, confidence, p_up


def _parse_params(raw_params) -> dict:
    if not raw_params:
        return {}
    if isinstance(raw_params, str):
        return ast.literal_eval(raw_params)
    return raw_params


def _walk_forward_span(all_dates: pd.DatetimeIndex, holdout_months: int, min_train_frac: float, *, warn: bool = True) -> int:
    """(Excluded) position where the walk-forward domain stops: the last
    `holdout_months` months of history are reserved (Phase 2.1), never seen
    by feature selection, tuning, or leaderboard ranking — only by a single
    final re-evaluation of the already-chosen config (`_evaluate_holdout`).
    Returns `len(all_dates)` (holdout disabled) if `holdout_months<=0` or if
    the history is too short to both train (`min_train_frac`) and keep a
    holdout of the requested length — the run continues without a holdout
    rather than crashing, with an explicit warning."""
    n = len(all_dates)
    if holdout_months <= 0 or n == 0:
        return n
    holdout_start_date = all_dates[-1] - pd.DateOffset(months=holdout_months)
    n_wf = int((all_dates < holdout_start_date).sum())
    if n_wf < max(int(n * min_train_frac) + 1, 100):
        if warn:
            log.warning(f"  [WARN] history too short for a {holdout_months}-month holdout "
                        f"on top of walk-forward training — holdout disabled for this run.")
        return n
    return n_wf


def _effective_holdout_months(all_dates: pd.DatetimeIndex, horizons, configured: int, min_train_frac: float) -> int:
    """ADR 0046 : durée du holdout d'un lot. Au moins `D.required_holdout_months(horizons)` (horizon non descriptif le plus long), sans
    jamais descendre sous la valeur configurée. Quand l'historique est trop court pour la durée requise, la plus longue durée qui garde un
    holdout (`_walk_forward_span`) ; si même la valeur configurée n'en garde pas, elle reste (holdout désactivé comme avant)."""
    required = D.required_holdout_months(horizons)
    if configured <= 0 or required is None or required <= configured:
        return configured
    n = len(all_dates)
    return next((months for months in range(required, configured, -1)
                 if _walk_forward_span(all_dates, months, min_train_frac, warn=False) < n), configured)


def _apply_effective_holdout(raw: pd.DataFrame, config: RunConfig) -> None:
    """ADR 0046 : relève `config.validation.holdout_months` pour un run neuf en walk-forward, une seule fois et avant l'alignement
    (`alignment.decide` lit cette frontière) et l'enregistrement des runs (`config_json` garde la durée réellement utilisée)."""
    validation = config.validation
    if validation.scheme != "walkforward":
        return
    months = _effective_holdout_months(raw.index, config.objective.horizons, validation.holdout_months, validation.min_train_frac)
    if months != validation.holdout_months:
        log.info(f"[HOLDOUT] {validation.holdout_months} -> {months} months: the longest horizon of this batch needs at least "
                 f"{MIN_BLOCKS} independent blocks on the holdout (ADR 0046).")
        validation.holdout_months = months


@dataclass
class _HoldoutRows:
    """Le holdout préparé pour un horizon et un régime : tout ce qui ne dépend pas de l'essai évalué."""
    feature_pool: list[str]
    pool: pd.DataFrame
    target: pd.Series
    returns: pd.Series
    thresholds: object
    start: pd.Timestamp
    tr_mask: np.ndarray
    te_mask: np.ndarray
    y_tr: np.ndarray
    y_te: np.ndarray
    X_tr: np.ndarray
    X_te: np.ndarray


def _evaluate_holdout(conn, snapshot_id: str, pool_builder: _FoldPoolBuilder, target_col: str,
                       feature_pool: list[str], config: RunConfig, all_dates_full: pd.DatetimeIndex,
                       n_wf: int, best_cfg: dict, seed: int,
                       universe: _FoldUniverse | None = None, *, purpose: str,
                       run_id: str | None = None) -> dict | None:
    """Re-evaluates the winning config (Phase 2.1) on the terminal holdout:
    the model is retrained ONLY on data prior to the holdout
    (`pool_builder.get(n_wf)` -> parametric fit on `raw.iloc[:n_wf]`, same
    causal mechanism as the walk-forward folds), then tested on the never-
    seen rows. A single config evaluated here — the one already chosen by
    the walk-forward scan — never used to choose among several (anti-pattern
    #1 of the original plan: never rank/select on the holdout).

    `universe`: the reduction is decided on the pre-holdout bars, like
    every other training set.

    With `_holdout_diagnostic`, the ONLY function that reads the holdout:
    every read is written to `holdout_access` (migration 0038) with its `purpose` (one of
    `trackdb.HOLDOUT_PURPOSES`) and the `run_id` it serves -- the holdout is
    otherwise protected by discipline only."""
    horizon = int(best_cfg["horizon"])
    rows = _holdout_rows(pool_builder, target_col, feature_pool, config, all_dates_full, n_wf, horizon, best_cfg["regime"], universe)
    if rows is None:
        return None
    (met, y_pred, confidence, p_up, proba4), r_hat = _fit_holdout(*_holdout_task(conn, snapshot_id, target_col, config, rows, best_cfg, seed))
    _note_holdout_access(conn, config, horizon, purpose, run_id, rows, all_dates_full)
    idx = rows.target.index
    # F08: the baselines predicted on the SAME holdout rows, so the final
    # Diebold-Mariano test runs on data that never took part in a choice.
    baseline_predictions = compute_baselines(
        baseline_price_series(rows.pool, config, target_col), rows.target, idx, rows.tr_mask, rows.te_mask, rows.y_tr, rows.y_te, horizon,
        rows.thresholds, rows.returns,
        return_predictions=True)
    return {"metrics": met, "y_pred": y_pred, "y_proba": confidence, "y_true": rows.y_te, "p_up": p_up, "proba4": proba4,
            "train_up_rate": float(np.isin(rows.y_tr, (2, 3)).mean()),
            "test_dates": [str(d.date()) for d in idx[rows.te_mask]], "n_train": len(rows.y_tr), "n_test": len(rows.y_te), "y_value": r_hat,
            "baseline_predictions": baseline_predictions}


def _holdout_rows(pool_builder, target_col: str, feature_pool: list[str], config: RunConfig, all_dates_full: pd.DatetimeIndex, n_wf: int,
                  horizon: int, regime: str, universe: _FoldUniverse | None) -> _HoldoutRows | None:
    """Lignes d'entraînement (avant le holdout) et de holdout, mises à l'échelle ; None si l'un des deux est trop court."""
    if universe is not None:
        feature_pool = universe.features(feature_pool, universe.prefix_mask(n_wf), "holdout")
    pool = pool_builder.get(n_wf)
    target_series, reg_r, _thr = run_target(pool, config, target_col, horizon, n_wf)
    idx = target_series.index
    holdout_start_date = all_dates_full[n_wf]
    tr_mask = np.asarray(idx < holdout_start_date)
    te_mask = np.asarray(idx >= holdout_start_date)
    reg_al = reg_r.reindex(idx).fillna("NORMAL").values
    sel = (reg_al == regime) if regime != "GLOBAL" else np.ones(len(idx), dtype=bool)
    tr_mask, te_mask = tr_mask & sel & non_flat_mask(target_series), te_mask & sel
    if config.validation.holdout_boundary_purge:
        # ADR 0045 : hors de l'entraînement, les lignes dont l'étiquette (h séances plus loin) atteint le holdout.
        tr_mask = purge_mask(idx, tr_mask, all_dates_full, horizon, holdout_start_date)

    y_tr = target_series.values[tr_mask].astype(int)
    y_te = target_series.values[te_mask].astype(int)
    if len(y_tr) < config.validation.min_train_rows or len(y_te) < config.validation.min_test_rows:
        log.warning(f"  [WARN] holdout excluded (h={horizon}d regime={regime}): "
                    f"train={len(y_tr)} (min {config.validation.min_train_rows}), "
                    f"test={len(y_te)} (min {config.validation.min_test_rows}).")
        return None

    X_pool_df = pool[feature_pool].reindex(idx)
    where = f"holdout (h={horizon}d regime={regime})"
    sc = RobustScaler()
    X_tr = _finite_scaled(
        sc.fit_transform(_finite_features(X_pool_df.values[tr_mask], f"{where} train")), where)
    X_te = _finite_scaled(
        sc.transform(_finite_features(X_pool_df.values[te_mask], f"{where} test")), where)
    return _HoldoutRows(feature_pool, pool, target_series, reg_r, _thr, holdout_start_date, tr_mask, te_mask, y_tr, y_te, X_tr, X_te)


def _holdout_task(conn, snapshot_id: str, target_col: str, config: RunConfig, rows: _HoldoutRows, best_cfg: dict, seed: int) -> tuple[tuple, dict]:
    """Arguments de `_fit_holdout` pour un essai. La sélection lit et écrit son cache SQLite : elle reste dans le processus du run."""
    horizon, n_feat = int(best_cfg["horizon"]), int(best_cfg["N"])
    cols = _select(conn, target_col, horizon, snapshot_id, config, rows.X_tr, rows.y_tr, n_feat, seed)
    options = fit_options(config, horizon, [rows.feature_pool[c] for c in cols])      # celles de `config` : au duel, celles du champion lui-même
    return ((rows.X_tr[:, cols], rows.y_tr, rows.X_te[:, cols], rows.y_te, best_cfg["sampler"], best_cfg["algo"], seed),
            {"calibration": config.models.calibration, "calibration_method": config.models.calibration_method,
             "calibration_min_class_rows": config.models.calibration_min_class_rows, "calibration_gap": horizon,
             "value": _value_data(config, rows.target, rows.tr_mask, rows.te_mask, horizon),
             "metric_digits": config.validation.metric_digits, "return_proba": True,
             **options, **_parse_params(best_cfg.get("best_params"))})


def _fit_holdout(args: tuple, kwargs: dict) -> tuple[tuple, np.ndarray | None]:
    """Entraîne et mesure un essai sur le holdout : calcul pur, ici ou dans un autre processus. Renvoie `(sorties de _fit_eval_full, rendements
    prévus d'un modèle de valeur exacte)`."""
    extras: dict = {}
    out = _fit_eval_full(*args, extras=extras, **kwargs)
    value = kwargs["value"]
    if value is not None:
        out[0].update(value_lib.holdout_crps(value.r_te, extras["r_hat"], extras["residuals"], value.r_tr))
    return out, extras.get("r_hat")


def _note_holdout_access(conn, config: RunConfig, horizon: int, purpose: str, run_id: str | None, rows: _HoldoutRows,
                         all_dates_full: pd.DatetimeIndex) -> None:
    trackdb.record_holdout_access(
        conn, config.objective.run_label(), horizon, purpose, run_id=run_id,
        holdout_start=str(rows.start.date()), holdout_end=str(all_dates_full[-1].date()), n_rows=len(rows.y_te))


def _names_of(fd: FoldData, feature_pool: list[str], cols) -> list[str]:
    """Noms des colonnes retenues d'un pli (la réduction d'univers peut en avoir retiré du pool du run)."""
    names = fd.feature_names if fd.feature_names is not None else feature_pool
    return [names[c] for c in cols]


def _evaluate_diebold_mariano(conn, snapshot_id: str, ctx: _FoldContext, best_cfg: dict,
                               last_fold: int, seed: int, holdout_eval: dict | None = None) -> dict | None:
    """DM (Phase 2.5) between the winning config and TWO baselines (Phase
    X5):

    - `class_specific`: the best one (highest F1_dir) among the candidates
      configured for the target's asset class
      (`validation.baseline_by_asset_class`, see `classify_asset_class`),
      CHOSEN ON THE LAST WALK-FORWARD FOLD (selection data);
    - `common`: class-agnostic persistence, ALWAYS computed in addition, as
      a fixed reference allowing asset classes to be compared on an equal
      footing (never configurable).

    Sample (F08): the test runs on the terminal holdout (`holdout_eval`,
    the chosen model retrained before the holdout, baselines predicted on
    the same rows) -- data that took no part in any choice. The last
    walk-forward fold is part of the selection criterion (mean F1_dir over
    all folds): testing there biased the p-value towards significance. It
    is only the fallback when no holdout evaluation exists, recorded as
    `sample = 'last_wf_fold'` and excluded from the cross-target BH family.

    Returns `None` only if neither comparison could be computed -- otherwise
    a dict with `sample`, `asset_class` and either kind possibly `None`."""
    horizon, regime = int(best_cfg["horizon"]), best_cfg["regime"]
    loss = "direction" if ctx.config.validation.method_version >= 2 else "class4"
    fd = ctx.prepare(horizon, last_fold, regime, want_baselines=True)
    if fd is None or not fd.baseline_predictions:
        return None
    asset_class = classify_asset_class(ctx.config.objective.target_symbol,
                                        ctx.config.objective.target_source)
    candidate_kinds = ctx.config.validation.baseline_by_asset_class.get(asset_class, ["persistence"])
    candidate_keys = [_BASELINE_KIND_TO_KEY[k] for k in candidate_kinds if k in _BASELINE_KIND_TO_KEY]
    class_name, _ = _best_baseline_among(fd, candidate_keys)

    if holdout_eval is not None and holdout_eval.get("baseline_predictions"):
        sample = "holdout"
        dms = _dm_against_baselines(holdout_eval["y_true"], holdout_eval["y_pred"],
                                    holdout_eval["baseline_predictions"], class_name, horizon, loss)
    else:
        sample = "last_wf_fold"
        n_feat, sampler_name, algo = int(best_cfg["N"]), best_cfg["sampler"], best_cfg["algo"]
        best_params = _parse_params(best_cfg.get("best_params"))
        cols = _select(conn, ctx.target_col, horizon, snapshot_id, ctx.config, fd.X_tr, fd.y_tr, n_feat, seed)
        _, y_pred, _ = _fit_eval(fd.X_tr[:, cols], fd.y_tr, fd.X_te[:, cols], fd.y_te,
                                  sampler_name, algo, seed,
                                  calibration=ctx.config.models.calibration, value=fd.value,
                                  **{**fit_options(ctx.config, horizon, _names_of(fd, ctx.feature_pool, cols)), **best_params})
        log.warning("  [WARN] Diebold-Mariano on the last walk-forward fold (no holdout evaluation): "
                    "selection-biased, excluded from the cross-target BH family.")
        dms = _dm_against_baselines(fd.y_te, y_pred, fd.baseline_predictions, class_name, horizon, loss)

    if dms["class_specific"] is None and dms["common"] is None:
        return None
    return {"asset_class": asset_class, "sample": sample, **dms}


def _require_alpha_columns(raw: pd.DataFrame, config: RunConfig) -> None:
    """Une cible alpha a besoin de son benchmark dans les données : si le contrôle qualité de l'ingestion l'a écarté
    (cours figés, trou de cotation, rendement aberrant), on le dit clairement plutôt que de planter plus loin."""
    obj = config.objective
    if obj.target_kind != "alpha":
        return
    missing = [c for c in (clean_symbol(obj.target_symbol), clean_symbol(obj.benchmark)) if c not in raw.columns]
    if missing:
        raise ValueError(
            f"Cible alpha : colonne(s) {', '.join(missing)} absente(s) des données ingérées (le benchmark "
            f"{obj.benchmark} a probablement été écarté par le contrôle qualité : voir le message [QUALITY]). "
            "Choisis un autre benchmark (champ « Benchmark » de la page Lancer ou `objective.benchmark`) "
            "ou repasse en cible brute.")


def _criterion(config: RunConfig) -> str:
    """Critère qui classe les candidats de ce run : celui de la configuration en walk-forward ; le schéma CPCV agrège des F1 par chemin
    de test (`F1_dir` = leur médiane) et garde `F1_dir` -- sauf la valeur exacte, toujours classée sur son propre critère."""
    if config.objective.task == "value":
        return config.selection.criterion if config.selection.criterion in ("IC", "R2_oos") else "IC"
    return config.selection.criterion if config.validation.scheme == "walkforward" else "F1_dir"


def _snapshot_context(raw: pd.DataFrame) -> tuple[str, str, int | None, int | None, str | None, list]:
    """Reads the snapshot context left by `ingest()` on `raw.attrs` (Phase
    1.6). As a fallback — `raw` comes from an `ingest` monkeypatched by a
    test, with no `.attrs` — computes an ad-hoc identifier from the content,
    so persistence stays functional/testable even without the real
    `ingest()`.

    `quality_issues` (Phase 6.5, P6.5): list of dicts (`[]` by default on a
    monkeypatched `ingest`, see `data/ingest.py::_attach_snapshot_context`)."""
    snapshot_id = raw.attrs.get("snapshot_id")
    data_hash = raw.attrs.get("data_hash")
    if not snapshot_id:
        data_hash = hashlib.sha256(
            pd.util.hash_pandas_object(raw, index=True).values.tobytes()).hexdigest()[:12]
        snapshot_id = f"adhoc__{data_hash}"
    return snapshot_id, data_hash or snapshot_id, raw.attrs.get("n_tickers"), \
        raw.attrs.get("n_fred_series"), raw.attrs.get("fred_source"), raw.attrs.get("quality_issues", [])


def _run_cpcv_scan(raw: pd.DataFrame, config: RunConfig, base_pool: pd.DataFrame, target_col: str,
                    conn, run_ids: dict[int, str], seed: int, snapshot_id: str,
                    universe: _FoldUniverse | None = None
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

    param_pool = build_parametric_pool(raw, config, fit_end_idx=None, conn=conn, snapshot_id=snapshot_id)
    full_pool = pd.concat([base_pool, param_pool], axis=1)
    full_pool = full_pool.loc[:, ~full_pool.columns.duplicated()]

    # Interactions: one formula set per combination, discovered on that combination's training bars only; the
    # exported model gets its own, discovered on the whole history (nothing is evaluated on it).
    interaction_formulas: list[str] = []
    combo_formulas: dict[tuple[int, ...], list[str]] = {}
    all_formulas: list[str] = []
    if "interactions" in config.features.families:
        horizons = config.objective.horizons
        pilot_y, _, _ = run_target(full_pool, config, target_col, horizons[len(horizons) // 2], groups[0][1] + 1)
        combo_formulas = _cpcv_interaction_formulas(full_pool, pilot_y, config, target_col, groups, combos,
                                                    max(horizons), config.validation.embargo_bars)
        interaction_formulas = _discover_formulas_on_rows(full_pool, pilot_y, np.ones(len(pilot_y), dtype=bool),
                                                          config, target_col)
        all_formulas = list(dict.fromkeys(f for fs in (*combo_formulas.values(), interaction_formulas) for f in fs))
        log.info(f"  [INTERACTIONS] {len(all_formulas)} distinct formulas over {len(combos)} combinations "
                 f"(discovered per combination, training bars only).")
        full_pool = pd.concat([full_pool, _apply_interaction_formulas(full_pool, all_formulas)], axis=1)

    feature_pool = [c for c in full_pool.columns if c != target_col]
    feature_position = {name: i for i, name in enumerate(feature_pool)}

    board = Leaderboard()
    trial_ids: dict[tuple, int] = {}
    n_trials_per_run: dict[str, int] = {h: 0 for h in run_ids.values()}

    for horizon in config.objective.horizons:
        run_id = run_ids[horizon]
        target_series, reg_r, _thr = run_target(full_pool, config, target_col, horizon, groups[0][1] + 1)
        idx = target_series.index
        date_group = group_of_date.reindex(idx)
        reg_al = reg_r.reindex(idx).fillna("NORMAL").values
        X_pool_df = full_pool[feature_pool].reindex(idx)
        X_all = _finite_features(X_pool_df.values, f"CPCV (h={horizon}d)")
        y_all = target_series.values.astype(int)
        train_ok = non_flat_mask(target_series)
        # Seuils et régimes de chaque combinaison ajustés sur SES dates d'entraînement (purgées, sous embargo) : jamais sur un groupe qui
        # sera son test. Mêmes lignes que la cible partagée (les jours plats ne dépendent pas de l'ajustement), étiquettes propres.
        combo_labels: dict[int, tuple[np.ndarray, np.ndarray]] = {}
        if config.validation.cpcv_thresholds_per_combo:
            for ci, combo in enumerate(combos):
                fit_split = cpcv_module.build_split(groups, combo, horizon, embargo_bars=config.validation.embargo_bars,
                                                    post_test_purge_bars=config.validation.cpcv_post_test_purge_bars)
                t_c, r_c, _ = run_target(full_pool, config, target_col, horizon, groups[0][1] + 1,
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
                X_tr_full = _finite_scaled(sc.fit_transform(X_combo[tr_mask]), where)
                X_te_full = _finite_scaled(sc.transform(X_combo[te_mask]), where)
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
                                cols = _select(conn, target_col, horizon, snapshot_id,
                                               config, prepared["X_tr_full"], prepared["y_tr"], n_feat, seed)
                                X_tr_n, X_te_n = prepared["X_tr_full"][:, cols], prepared["X_te_full"][:, cols]

                                met, y_pred, confidence = _fit_eval(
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


@dataclass
class _RunState:
    """Everything the phases of one `run_pipeline` call share. Before the
    golden-master refactor (`tests/pipeline/test_run_pipeline_golden.py`) these were
    ~30 locals of a single 532-line function."""
    config: RunConfig
    conn: object
    raw: pd.DataFrame
    target_col: str
    seed: int
    t0: float
    snapshot_id: str
    config_hash: str
    run_ids: dict[int, str]
    base_pool: pd.DataFrame | None = None
    all_dates_full: pd.DatetimeIndex | None = None
    n_wf: int = 0
    pool_builder: _FoldPoolBuilder | None = None
    ctx: _FoldContext | None = None
    feature_pool: list[str] = field(default_factory=list)
    last_fold: int | None = None
    board: Leaderboard = field(default_factory=Leaderboard)
    trial_ids: dict[tuple, int] = field(default_factory=dict)
    n_trials_per_run: dict[str, int] = field(default_factory=dict)
    cpu0: float = 0.0
    baseline_rows: list[dict] = field(default_factory=list)
    baseline_accum: dict[tuple[str, str], list[dict]] = field(default_factory=dict)
    tuned_rows: list[dict] = field(default_factory=list)
    tuned_trial_ids: dict[tuple, int] = field(default_factory=dict)
    cpcv_full_pool: pd.DataFrame | None = None
    cpcv_interaction_formulas: list[str] | None = None
    universe: _FoldUniverse | None = None
    n_scan_evals: int = 0  # scan fits actually done (staged screening removes rows from the board)
    screen_ctx: _FoldContext | None = None  # total-window screening: ONE window = the whole out-of-sample span
    screen_rows: dict[tuple[int, str], list[dict]] = field(default_factory=dict)
    screening_finalists: dict[tuple[int, str], set[tuple[int, str, str]]] = field(default_factory=dict)
    # Drift references of each horizon as they were just before this run's export replaced them: the
    # champion duel puts them back if the challenger is rejected (`champion_duel.duel_and_promote`).
    drift_reference_before: dict[int, list[tuple]] = field(default_factory=dict)
    early_stop_shadow: dict[int, dict] = field(default_factory=dict)   # `early_stop_shadow.observe` : note par horizon, sans effet sur le run
    scan_checkpoint: object | None = None   # A14 : `scan_checkpoint.ScanCheckpoint` (écrit toujours, relu par une reprise seulement)

    @property
    def is_walkforward(self) -> bool:
        return self.config.validation.scheme == "walkforward"

    @property
    def has_holdout(self) -> bool:
        return self.n_wf < len(self.all_dates_full)

    def record_phase_all_runs(self, phase: str, start: float, end: float) -> None:
        """Phases that mix every horizon (ingestion, pool, holdout
        diagnostic, CSV export): one identical start/end row per run_id,
        never a false per-horizon split of a genuinely mixed loop."""
        for run_id in self.run_ids.values():
            trackdb.record_phase_timing(self.conn, run_id, phase, start, end)


def _align_raw(raw: pd.DataFrame, config: RunConfig, resumed: bool) -> pd.DataFrame:
    """Garde anti-fuite (`data/alignment.py`) : décide (run neuf) ou rejoue (reprise) les décalages de séries de marché,
    les écrit dans `config.objective.alignment` -- relu par la prédiction live et l'explication -- et les consigne parmi
    les problèmes de données du snapshot."""
    obj = config.objective
    if not resumed and obj.leak_guard:
        obj.alignment = alignment.decide(raw, obj, config.universe, config.validation.holdout_months)
    spec = obj.alignment
    if spec.version and (spec.column_lags or spec.dropped or spec.drop_future):
        n_future = int((raw.index > pd.Timestamp(utc_today())).sum()) if spec.drop_future else 0
        log.info(f"[ALIGNMENT] {len(spec.column_lags)} series delayed, {len(spec.dropped)} dropped, {n_future} future-dated "
                 f"row(s) removed (look-ahead guard, target {obj.target_symbol}).")
    return alignment.apply_spec(raw, spec)


def _register_runs(conn, config: RunConfig, raw: pd.DataFrame, seed: int, job_id: str | None,
                   ) -> tuple[str, str, dict[int, str]]:
    """Snapshot context (Phase 1.6) + one `run` row per horizon, sharing the
    snapshot. Returns (snapshot_id, config_hash, run_ids)."""
    snapshot_id, data_hash, n_tickers, n_fred_series, fred_src, quality_issues = _snapshot_context(raw)
    trackdb.upsert_snapshot(conn, snapshot_id, data_hash, n_tickers, n_fred_series, fred_src)
    trackdb.add_data_quality_issues(conn, snapshot_id, quality_issues)
    trackdb.add_alignment_issues(conn, snapshot_id, alignment.describe(config.objective.alignment))
    trackdb.add_notice_issues(conn, snapshot_id, quality_module.continuous_future_notices(raw.columns))
    config_json = config.model_dump_json()
    config_hash = _config_hash(config)
    git_sha = trackdb.current_git_sha()
    run_ids: dict[int, str] = {}
    for horizon in config.objective.horizons:
        run_id = f"{config.name}_h{horizon}_{uuid.uuid4().hex[:8]}"
        trackdb.create_run(conn, run_id, target=config.objective.run_label(), horizon=horizon,
                            snapshot_id=snapshot_id, config_json=config_json,
                            config_hash=config_hash, git_sha=git_sha, seed=seed, job_id=job_id)
        run_ids[horizon] = run_id
    return snapshot_id, config_hash, run_ids


def _scan_cpcv(st: _RunState) -> None:
    """Phase 6.1 (P6.1) -- CPCV as an ALTERNATIVE to walk-forward. Its pool
    build and scan loop are entangled inside `_run_cpcv_scan`: recorded as
    "scan" only, no "pool_construction" row (see migration 0016)."""
    t_scan_start = time.time()
    (st.board, st.trial_ids, st.n_trials_per_run, st.cpcv_full_pool, st.feature_pool,
     st.cpcv_interaction_formulas) = _run_cpcv_scan(st.raw, st.config, st.base_pool, st.target_col, st.conn,
                                                    st.run_ids, st.seed, st.snapshot_id, universe=st.universe)
    st.record_phase_all_runs("scan", t_scan_start, time.time())
    st.n_wf = len(st.all_dates_full)  # CPCV: no terminal holdout (accepted limitation, see _run_cpcv_scan)


def _prepare_walkforward(st: _RunState, t_pool_start: float) -> None:
    """Terminal holdout span (Phase 2.1), fold cuts, first fold's full pool
    (base + parametric + interactions) -- the only pool build cleanly
    attributable to "pool_construction"; later folds' pools are built lazily
    inside the scan (migration 0016's known limitation)."""
    config = st.config
    st.n_wf = _walk_forward_span(st.all_dates_full, config.validation.holdout_months,
                                 config.validation.min_train_frac)
    all_dates = st.all_dates_full[:st.n_wf]
    fold_cuts = build_fold_cuts(all_dates, config.validation.n_wf_folds, config.validation.min_train_frac)
    describe_folds(all_dates, fold_cuts)
    if st.has_holdout:
        log.info(f"[HOLDOUT] {len(st.all_dates_full) - st.n_wf} rows reserved "
                 f"({st.all_dates_full[st.n_wf].date()} -> {st.all_dates_full[-1].date()}), "
                 "never seen by selection/tuning.")
    st.pool_builder = _FoldPoolBuilder(st.raw, config, st.target_col, st.base_pool, fold_cuts,
                                       conn=st.conn, snapshot_id=st.snapshot_id)
    st.feature_pool = [c for c in st.pool_builder.get(fold_cuts[0]).columns if c != st.target_col]
    st.record_phase_all_runs("pool_construction", t_pool_start, time.time())
    log.info(f"[FEATURES] full pool (fold 1, base+parametric+interactions): {len(st.feature_pool)} columns")
    st.ctx = _FoldContext(st.pool_builder, st.target_col, st.feature_pool, config, all_dates, fold_cuts,
                          universe=st.universe, holdout_follows=st.has_holdout)
    if config.selection.screening_mode == "total_window":
        # One window: train on the first fold's training bars, test on EVERYTHING after them up to the holdout.
        # Same causal mechanics as a fold (thresholds, scaler, parametric fits on the training bars only).
        screen_cuts = [fold_cuts[0], fold_cuts[-1]]
        screen_builder = _FoldPoolBuilder(st.raw, config, st.target_col, st.base_pool, screen_cuts,
                                          conn=st.conn, snapshot_id=st.snapshot_id,
                                          interaction_formulas=st.pool_builder.interaction_formulas)
        st.screen_ctx = _FoldContext(screen_builder, st.target_col, st.feature_pool, config, all_dates,
                                     screen_cuts, universe=st.universe, holdout_follows=st.has_holdout)
    st.n_trials_per_run = {h: 0 for h in st.run_ids.values()}
    st.last_fold = config.validation.n_wf_folds - 1


def _trial_id_for(st: _RunState, run_id: str, trial_key: tuple) -> int:
    """One `trial` row per (horizon, regime, N, sampler, algo), created on
    first evaluation (and registered in `trial_registry`, F03)."""
    if trial_key not in st.trial_ids:
        _horizon, regime, n_feat, sampler_name, algo = trial_key
        st.trial_ids[trial_key] = trackdb.create_trial(
            st.conn, run_id, regime, algo, sampler_name, n_feat, selector=st.config.selection.method)
        st.n_trials_per_run[run_id] += 1
    return st.trial_ids[trial_key]


def _scan_checkpoint_for(config: RunConfig, snapshot_id: str, config_hash: str, seed: int, resumed: bool):
    """Points de reprise du scan de ce lancement (A14) ; None si le dossier de sortie est inutilisable (le run continue sans)."""
    try:
        ckpt = scan_checkpoint.ScanCheckpoint(config.output.dir, {
            "config_hash": config_hash, "snapshot_id": snapshot_id, "seed": seed, "git": trackdb.current_git_sha(),
            "features_code": pool_cache.FEATURE_CODE_HASH}, read=resumed)
        ckpt.purge_old()
    except OSError as exc:
        log.warning(f"  [WARN] points de reprise du scan indisponibles : {exc}")
        return None
    return ckpt


def _fit_with_checkpoint(st: _RunState, key: str | None, compute):
    """Résultat d'un ajustement du scan : relu d'une reprise si la même clé existe, sinon calculé puis enregistré."""
    ckpt = st.scan_checkpoint
    if ckpt is None or key is None:
        return compute()
    cached = ckpt.load(key)
    if cached is not None:
        return cached
    result = compute()
    ckpt.save(key, result)
    return result


def _fit_key(st: _RunState, fold_digest: str, horizon: int, k: int, regime: str, screen: bool, cols, candidate) -> str | None:
    if st.scan_checkpoint is None:
        return None
    n_feat, sampler_name, algo = candidate
    return st.scan_checkpoint.key(fold=fold_digest, horizon=horizon, k=k, regime=regime, screen=screen, cols=[int(c) for c in cols],
                                  N=n_feat, sampler=sampler_name, algo=algo, seed=st.seed)


def _scan_walkforward_fold(st: _RunState, horizon: int, run_id: str, k: int, regime: str,
                           candidate_filter: set[tuple[int, str, str]] | None = None,
                           screen: bool = False) -> None:
    """Grid (N x sampler x algo) on one (horizon, fold, regime): leaderboard
    rows, fold metrics and test predictions of every trial.

    `screen=True` (total-window screening): the window is the whole
    out-of-sample span (`st.screen_ctx`), each candidate is fitted once, its
    metrics are stored as split 'valid' / fold 0 and kept in `st.screen_rows`
    -- no leaderboard row, no stored prediction, no baseline."""
    config = st.config
    ctx = st.screen_ctx if screen else st.ctx
    fd = ctx.prepare(horizon, 0 if screen else k, regime, want_baselines=not screen)
    if fd is None:
        return
    for baseline_name, base_met in (fd.baselines or {}).items():
        st.baseline_rows.append({"horizon": horizon, "fold": k + 1, "regime": regime,
                                 "N": None, "sampler": None, "algo": baseline_name,
                                 "features": "", "n_train": len(fd.y_tr), "n_test": len(fd.y_te),
                                 "test_start": fd.test_start, "test_end": fd.test_end, **base_met})
        st.baseline_accum.setdefault((run_id, baseline_name), []).append(base_met)

    grid = [n for n in config.selection.n_features_grid
            if candidate_filter is None or any(item[0] == n for item in candidate_filter)]
    if not grid:
        return
    algos = scan_algos(config)
    active_candidates = [
        (n, sampler_name, algo) for n in grid
        for sampler_name in config.sampler.candidates for algo in algos
        if candidate_filter is None or (n, sampler_name, algo) in candidate_filter
    ]
    fit_kwargs = {"calibration": config.models.calibration, "calibration_method": config.models.calibration_method,
                  "calibration_min_class_rows": config.models.calibration_min_class_rows, "calibration_gap": horizon,
                  "sample_weight": fd.sample_weight, "ind_matrix": fd.ind_matrix,
                  "uniqueness_weights_enabled": config.sampling.uniqueness_weights}
    if config.validation.metric_digits != 4:
        fit_kwargs["metric_digits"] = config.validation.metric_digits      # A11 ; absent = 4, comme avant le champ
    if fd.value is not None:
        fit_kwargs["value"] = fd.value
    if config.models.deep is not None and any(a in D.ALL_DL_ALGOS for a in config.models.algos):
        fit_kwargs["deep"] = config.models.deep.model_dump()          # les processus de calcul parallèle ne partagent pas l'état du parent
    if config.models.stacking:
        fit_kwargs["stack"] = config.models.stack_settings()          # idem : les processus de calcul parallèle reçoivent le panel d'empilement
    if config.models.temporal_bags > 1:
        fit_kwargs["temporal_bags"] = config.models.temporal_bags     # I46, idem
    if config.models.deep_skip_context_rows and any(a in D.ALL_DL_ALGOS for a in config.models.algos):
        fit_kwargs["deep_skip_context_rows"] = True                   # A22
    jobs = parallel.resolve_jobs(len(active_candidates), int(fd.X_tr.nbytes + fd.X_te.nbytes))
    # A14 : empreinte du contenu exact du pli (matrices, cibles, poids) pour les points de reprise du scan
    fold_digest = (scan_checkpoint.digest(fd.X_tr, fd.y_tr, fd.X_te, fd.y_te, fd.sample_weight, fd.value)
                   if st.scan_checkpoint is not None else "")
    fit_results = {}
    if jobs > 1:
        # Sprint 2 (exact): selections then fits of the whole grid computed by worker
        # processes, consumed below in the sequential order (`PATRICK_SCAN_JOBS`).
        cols_by_n = _select_batch(st.conn, st.target_col, horizon, st.snapshot_id, config,
                                  [(fd.X_tr, fd.y_tr, n) for n in grid], st.seed, jobs)
        cols_for_n = dict(zip(grid, cols_by_n, strict=True))
        ckpt_keys = {cand: _fit_key(st, fold_digest, horizon, k, regime, screen, cols_for_n[cand[0]], cand)
                     for cand in active_candidates}
        for cand in active_candidates:                    # A14 : ce qu'une reprise retrouve n'est pas recalculé
            cached = st.scan_checkpoint.load(ckpt_keys[cand]) if ckpt_keys[cand] is not None else None
            if cached is not None:
                fit_results[cand] = cached
        todo = [cand for cand in active_candidates if cand not in fit_results]
        fit_tasks = [
            ("fit_eval_full",
             (fd.X_tr[:, cols_for_n[n]], fd.y_tr, fd.X_te[:, cols_for_n[n]], fd.y_te,
              sampler_name, algo, st.seed),
             {**fit_kwargs, **fit_options(config, horizon, _names_of(fd, st.feature_pool, cols_for_n[n]))})
            for n, sampler_name, algo in todo
        ]
        fit_keys = [
            (tuple(cols_for_n[n]), sampler_name, algo, st.seed, config.models.calibration,
             config.models.calibration_method, config.models.calibration_min_class_rows, horizon,
             config.sampling.uniqueness_weights)
            for n, sampler_name, algo in todo
        ]
        computed = (dict(zip(todo, parallel.run_ordered(fit_tasks, jobs, deduplicate_keys=fit_keys), strict=True))
                    if todo else {})
        for cand, result in computed.items():
            if ckpt_keys[cand] is not None:
                st.scan_checkpoint.save(ckpt_keys[cand], result)
        fit_results.update(computed)
    for i_n, n_feat in enumerate(grid):
        cols = (cols_by_n[i_n] if jobs > 1
                else _select(st.conn, st.target_col, horizon, st.snapshot_id, config, fd.X_tr, fd.y_tr, n_feat, st.seed))
        X_tr_n, X_te_n = fd.X_tr[:, cols], fd.X_te[:, cols]
        fold_names = fd.feature_names if fd.feature_names is not None else st.feature_pool
        feat_names = [fold_names[c] for c in cols]
        options = fit_options(config, horizon, feat_names)
        for sampler_name in config.sampler.candidates:
            for algo in algos:
                candidate = (n_feat, sampler_name, algo)
                if candidate_filter is not None and candidate not in candidate_filter:
                    continue
                if jobs > 1:
                    met, y_pred, confidence, p_up = fit_results[candidate]
                else:
                    met, y_pred, confidence, p_up = _fit_with_checkpoint(
                        st, _fit_key(st, fold_digest, horizon, k, regime, screen, cols, candidate),
                        lambda X_tr_n=X_tr_n, X_te_n=X_te_n, sampler_name=sampler_name, algo=algo, options=options: _fit_eval_full(
                            X_tr_n, fd.y_tr, X_te_n, fd.y_te, sampler_name, algo, st.seed, **fit_kwargs, **options))
                if screen:
                    st.n_scan_evals += 1
                    st.screen_rows.setdefault((horizon, regime), []).append(
                        {"N": n_feat, "sampler": sampler_name, "algo": algo, **met})
                    trial_id = _trial_id_for(st, run_id, (horizon, regime, n_feat, sampler_name, algo))
                    screen_met = dict(met)
                    screen_met["n_train"] = float(len(fd.y_tr))
                    screen_met["n_test"] = float(len(fd.y_te))
                    if fd.effective_n is not None:
                        screen_met["effective_n_train"] = fd.effective_n
                    trackdb.add_fold_metrics(st.conn, trial_id, fold_index=0, split="valid", metrics=screen_met)
                    continue
                # Phase 6.2 (P6.2): effective sample size (sum of uniquenesses)
                # alongside n_train -- always computed.
                st.board.add(horizon=horizon, fold=k + 1, regime=regime, N=n_feat,
                             sampler=sampler_name, algo=algo, features="|".join(feat_names),
                             n_train=len(fd.y_tr), n_test=len(fd.y_te), effective_n_train=fd.effective_n,
                             test_start=fd.test_start, test_end=fd.test_end, **met)
                st.n_scan_evals += 1
                trial_id = _trial_id_for(st, run_id, (horizon, regime, n_feat, sampler_name, algo))
                # n_eff stored as one more "metric" (generic trial/fold/split/metric
                # schema) -- read by the HTML report alongside F1_dir.
                met_with_n = dict(met)
                met_with_n["n_train"] = float(len(fd.y_tr))
                if fd.effective_n is not None:
                    met_with_n["effective_n_train"] = fd.effective_n
                trackdb.add_fold_metrics(st.conn, trial_id, fold_index=k + 1, split="test", metrics=met_with_n)
                trackdb.add_predictions(st.conn, trial_id, fold_index=k + 1, split="test",
                                        ts=fd.test_dates, y_true=fd.y_te, y_pred=y_pred, y_proba=confidence,
                                        p_up=p_up)


def _select_screening_finalists(st: _RunState, horizon: int, regime: str, run_id: str) -> None:
    """Keep the best first-fold candidates for later folds and Optuna."""
    group_rows = [row for row in st.board.rows
                  if row.get("horizon") == horizon and row.get("regime") == regime and row.get("fold") == 1]
    group_board = Leaderboard()
    group_board.rows = group_rows
    crit = group_board.usable_metric(_criterion(st.config))
    ranked = group_board.top_k(st.config.selection.screening_finalists_per_group,
                               metric=crit, group_cols=("N", "sampler", "algo"))
    selected = {(int(row["N"]), row["sampler"], row["algo"]) for row in ranked}
    score_by_key = {
        (int(row["N"]), row["sampler"], row["algo"]): row.get(crit)
        for row in group_board.top_k(len(group_rows), metric=crit, group_cols=("N", "sampler", "algo"))
    }
    rank_by_key = {key: rank for rank, key in enumerate(
        ((int(row["N"]), row["sampler"], row["algo"]) for row in ranked), start=1)}
    all_candidates = sorted(score_by_key, key=lambda key: (rank_by_key.get(key, len(rank_by_key) + 1), key))
    decisions = [
        {"horizon": horizon, "N": n_features, "sampler": sampler, "algo": algo,
         "score": score_by_key[(n_features, sampler, algo)], "rank": rank_by_key.get((n_features, sampler, algo)),
         "decision": "finalist" if (n_features, sampler, algo) in selected else "screened_out",
         "reason": (f"retenu selon {crit} du fold 1" if (n_features, sampler, algo) in selected
                    else f"hors des {st.config.selection.screening_finalists_per_group} finalistes selon {crit} du fold 1")}
        for n_features, sampler, algo in all_candidates
    ]
    st.screening_finalists[(horizon, regime)] = selected
    trackdb.record_screening_decisions(st.conn, run_id, regime, decisions)
    st.board.rows = [
        row for row in st.board.rows
        if not (row.get("horizon") == horizon and row.get("regime") == regime
                and (row.get("N"), row.get("sampler"), row.get("algo")) not in selected)
    ]
    st.trial_ids = {
        key: trial_id for key, trial_id in st.trial_ids.items()
        if not (key[0] == horizon and key[1] == regime and key[2:] not in selected)
    }
    log.info(f"  [SCREENING] h={horizon}d {regime}: {len(selected)}/{len(all_candidates)} finalistes "
             f"pour les folds suivants.")


def _select_total_window_finalists(st: _RunState, horizon: int, regime: str, run_id: str) -> None:
    """Total-window screening: the best candidates of (horizon, regime) by F1_dir on the whole out-of-sample
    window go on to the walk-forward folds (and Optuna); the whole grid's scores stay recorded."""
    rows = st.screen_rows.get((horizon, regime), [])
    if not rows:
        log.warning(f"  [WARN] total-window screening impossible for h={horizon}d {regime} (window too short): "
                    "every candidate goes through the walk-forward folds.")
        return
    n_finalists = st.config.selection.screening_finalists_per_group
    group_board = Leaderboard()
    group_board.rows = [{"horizon": horizon, "regime": regime, "fold": 0, **row} for row in rows]
    crit = group_board.usable_metric(_criterion(st.config))
    ranked = group_board.top_k(n_finalists, metric=crit, group_cols=("N", "sampler", "algo"))
    selected = {(int(row["N"]), row["sampler"], row["algo"]) for row in ranked}
    score_by_key = {(int(row["N"]), row["sampler"], row["algo"]): row.get(crit)
                    for row in group_board.top_k(len(rows), metric=crit, group_cols=("N", "sampler", "algo"))}
    rank_by_key = {key: rank for rank, key in enumerate(
        ((int(row["N"]), row["sampler"], row["algo"]) for row in ranked), start=1)}
    all_candidates = sorted(score_by_key, key=lambda key: (rank_by_key.get(key, len(rank_by_key) + 1), key))
    decisions = [
        {"horizon": horizon, "N": n_features, "sampler": sampler, "algo": algo,
         "score": score_by_key[(n_features, sampler, algo)], "rank": rank_by_key.get((n_features, sampler, algo)),
         "decision": "finalist" if (n_features, sampler, algo) in selected else "screened_out",
         "reason": (f"retenu selon {crit} sur la fenêtre totale" if (n_features, sampler, algo) in selected
                    else f"hors des {n_finalists} finalistes selon {crit} sur la fenêtre totale")}
        for n_features, sampler, algo in all_candidates
    ]
    st.screening_finalists[(horizon, regime)] = selected
    trackdb.record_screening_decisions(st.conn, run_id, regime, decisions)
    st.trial_ids = {
        key: trial_id for key, trial_id in st.trial_ids.items()
        if not (key[0] == horizon and key[1] == regime and key[2:] not in selected)
    }
    log.info(f"  [SCREENING] h={horizon}d {regime}: {len(all_candidates)} candidats classés sur la fenêtre totale, "
             f"{len(selected)} finaliste(s) pour le walk-forward.")


def _scan_walkforward(st: _RunState) -> None:
    config = st.config
    total_window = config.selection.screening_mode == "total_window"
    for horizon in config.objective.horizons:
        run_id = st.run_ids[horizon]
        t_scan_start = time.time()
        if total_window:
            for regime in config.objective.regimes:
                _scan_walkforward_fold(st, horizon, run_id, 0, regime, None, screen=True)
                _select_total_window_finalists(st, horizon, regime, run_id)
            log.info(f"  h={horizon:2d}d screening: {st.n_scan_evals} cumulative rows "
                     f"[{time.time()-st.t0:.0f}s]")
        for k in range(config.validation.n_wf_folds):
            for regime in config.objective.regimes:
                if total_window:
                    candidate_filter = st.screening_finalists.get((horizon, regime))
                else:
                    candidate_filter = (st.screening_finalists.get((horizon, regime))
                                        if config.selection.screening_mode == "staged" and k > 0 else None)
                _scan_walkforward_fold(st, horizon, run_id, k, regime, candidate_filter)
                if config.selection.screening_mode == "staged" and k == 0:
                    _select_screening_finalists(st, horizon, regime, run_id)
            log.info(f"  h={horizon:2d}d fold{k+1}: {st.n_scan_evals} cumulative rows "
                     f"[{time.time()-st.t0:.0f}s]")
            _observe_early_stop(st, horizon, k)
        trackdb.record_phase_timing(st.conn, run_id, "scan", t_scan_start, time.time())


def _observe_early_stop(st: _RunState, horizon: int, fold_k: int) -> None:
    """Note, sans rien changer au run, si un arrêt anticipé de ce challenger se serait justifié (`pipeline/early_stop_shadow.py`)."""
    if not st.is_walkforward:
        return
    try:
        board_h = _board_for_horizon(st.board, horizon)
        early_stop_shadow.observe(st, horizon, fold_k, criterion=board_h.usable_metric(_criterion(st.config)), board=board_h)
    except Exception:  # noqa: BLE001 -- observation : elle ne doit jamais faire échouer un scan
        traceback.print_exc()


def _board_for_horizon(board: Leaderboard, horizon: int, models_only: bool = True) -> Leaderboard:
    board_h = Leaderboard()
    board_h.rows = [r for r in board.rows
                    if r.get("horizon") == horizon and (not models_only or r.get("N") is not None)]
    return board_h


def _track_stability(st: _RunState) -> None:
    """Phase 6.3 (P6.3) -- feature selection stability PER HORIZON, for the
    locally winning (regime, N) config of that horizon (fold-averaged,
    independent of the global `final_best`), measured on the features each
    fold actually retained (`board.rows[...]["features"]`, no re-selection).
    Walk-forward only (CPCV rows do not carry per-fold features)."""
    if not (st.config.selection.track_stability and st.is_walkforward):
        return
    for horizon in st.config.objective.horizons:
        board_h = _board_for_horizon(st.board, horizon)
        top_h = board_h.top_k(1, metric=board_h.usable_metric(_criterion(st.config)), one_se=st.config.selection.one_se_rule)
        if not top_h:
            continue
        winner = top_h[0]
        t_start = time.time()
        fold_feature_sets: dict[int, list[str]] = {}
        for r in board_h.rows:
            if r["regime"] == winner["regime"] and r["N"] == winner["N"]:
                fold_feature_sets.setdefault(r["fold"], r["features"].split("|") if r["features"] else [])
        stability = feature_selection_stability(fold_feature_sets)
        trackdb.save_feature_stability(st.conn, st.run_ids[horizon], stability["mean_jaccard"],
                                       stability["n_folds"], stability["selection_freq"], pairwise=stability.get("pairwise_matrix"))
        if stability["warning"]:
            log.info(f"  [STABILITY] h={horizon}d: {stability['warning']}")
        trackdb.record_phase_timing(st.conn, st.run_ids[horizon], "stability", t_start, time.time())


DIAGNOSTIC_BATCH = 8          # essais envoyés d'un coup, par processus


def _holdout_diagnostic(st: _RunState) -> None:
    """Audit report, C4 -- holdout metrics of the WHOLE scan grid, written to
    `holdout_diagnostic` (never read by selection/tuning): a test/holdout
    rank correlation after the fact, never influencing the choice."""
    if not (st.is_walkforward and st.has_holdout and st.trial_ids):
        return
    log.info(f"[HOLDOUT DIAGNOSTIC] evaluating {len(st.trial_ids)} trials on the holdout "
             "(read-only, chooses nothing)...")
    t_start = time.time()
    groups: dict[tuple[int, str], list[tuple[dict, int]]] = {}
    for (h, regime, n_feat, sampler_name, algo), tid in st.trial_ids.items():
        groups.setdefault((h, regime), []).append(
            ({"horizon": h, "regime": regime, "N": n_feat, "sampler": sampler_name, "algo": algo, "best_params": {}}, tid))
    for (h, regime), trials in groups.items():
        # Mêmes lignes et même mise à l'échelle pour tous les essais d'un horizon et d'un régime : préparées une fois, plus une fois par essai.
        rows = _holdout_rows(st.pool_builder, st.target_col, st.feature_pool, st.config, st.all_dates_full, st.n_wf, h, regime, st.universe)
        if rows is None:
            continue
        jobs = parallel.resolve_jobs(len(trials), int(rows.X_tr.nbytes + rows.X_te.nbytes))
        step = DIAGNOSTIC_BATCH * jobs if jobs > 1 else 1
        for at in range(0, len(trials), step):                 # par paquets : la mémoire tenue ne dépend pas de la taille de la grille
            batch = trials[at:at + step]
            tasks = [(_fit_holdout, _holdout_task(st.conn, st.snapshot_id, st.target_col, st.config, rows, cfg, st.seed), {}) for cfg, _tid in batch]
            for (_cfg, tid), (out, _r_hat) in zip(batch, parallel.run_ordered(tasks, jobs), strict=True):
                _note_holdout_access(st.conn, st.config, h, "diagnostic", st.run_ids[h], rows, st.all_dates_full)
                trackholdout.write_holdout_diagnostic(st.conn, tid, out[0])
    st.record_phase_all_runs("holdout_diagnostic", t_start, time.time())


class _LaggedPoolBuilder:
    """Enveloppe d'un `_FoldPoolBuilder` dont chaque pool voit TOUTES ses variables (jamais le prix de la cible) retardées de `lag` barres."""

    def __init__(self, inner, target_col: str, lag: int = 1):
        self.inner, self.target_col, self.lag = inner, target_col, lag

    def get(self, cut_idx: int) -> pd.DataFrame:
        pool = self.inner.get(cut_idx).copy()
        feats = [c for c in pool.columns if c != self.target_col]
        pool[feats] = pool[feats].shift(self.lag)
        return pool


def _placebo_lag(st: _RunState, final_best: dict, holdout_eval: dict | None) -> dict | None:
    """Placebo automatique (ADR 0008) : le modèle final réévalué sur le holdout avec toutes les variables retardées d'un jour de plus.
    Ne choisit rien et ne fait jamais échouer un run ; écrit `run_placebo` et renvoie `{"real", "lag1", "verdict"}`."""
    if holdout_eval is None or not st.has_holdout:
        return None
    try:
        run_id = st.run_ids[int(final_best["horizon"])]
        lagged = _evaluate_holdout(st.conn, st.snapshot_id, _LaggedPoolBuilder(st.pool_builder, st.target_col), st.target_col,
                                   st.feature_pool, st.config, st.all_dates_full, st.n_wf, final_best, st.seed,
                                   universe=st.universe, purpose="diagnostic", run_id=run_id)
        if lagged is None:
            return None
        trackdb.save_placebo(st.conn, run_id, "real", holdout_eval["metrics"])
        trackdb.save_placebo(st.conn, run_id, "lag1", lagged["metrics"])
        verdict = placebo_verdict(holdout_eval["metrics"], lagged["metrics"])
        real_auc, lag_auc = holdout_eval["metrics"].get("AUC_ovr_4cls"), lagged["metrics"].get("AUC_ovr_4cls")
        note = {"same_day": "le signal repose sur l'information du JOUR MÊME (souvent un décalage de date : à vérifier)",
                "stable": "le signal ne dépend pas du dernier jour", None: "non concluant"}[verdict]
        log.info(f"[PLACEBO] holdout, variables retardées d'un jour : AUC {real_auc} -> {lag_auc} ; {note}.")
        return {"real": holdout_eval["metrics"], "lag1": lagged["metrics"], "verdict": verdict}
    except Exception:  # noqa: BLE001 -- diagnostic : il ne doit jamais empêcher un run de se terminer
        traceback.print_exc()
        return None


def _tuning_candidates(st: _RunState) -> list[dict]:
    """Audit report, C3: top_k PER horizon by default -- a horizon whose best
    scan trial dominates must not capture the whole Optuna budget."""
    config = st.config
    one_se = config.selection.one_se_rule          # le candidat réglé est le choix de la règle, pas le maximum simple
    tunable = _without_stack(st.board)
    crit = tunable.usable_metric(_criterion(config))
    if not config.tuning.optuna_select_top_k_per_horizon:
        return tunable.top_k(config.tuning.top_k, metric=crit, one_se=one_se)
    top_configs = []
    for horizon in config.objective.horizons:
        top_configs.extend(_board_for_horizon(tunable, horizon, models_only=False)
                           .top_k(config.tuning.top_k, metric=crit, one_se=one_se))
    return top_configs


def _without_stack(board: Leaderboard) -> Leaderboard:
    """Le classement sans les lignes « Stacking » : ses modèles de base sont tirés au hasard, volontairement non réglés (rigueur allégée)
    et Optuna n'a pas d'espace de recherche pour lui."""
    out = Leaderboard()
    out.rows = [r for r in board.rows if r.get("algo") != registry.STACK_ALGO]
    return out


def _champion_params(st: _RunState, horizon: int, algo: str) -> dict | None:
    """OP31 : réglages du champion de (cible, horizon) s'il est du même algorithme. Ils ont été choisis sur l'entraînement du champion, mais il
    a gagné son duel sur un contrôle final qui peut recouvrir celui de ce run : le léger avantage que cela donne ne se voit pas ici."""
    champion = champions.current(st.conn, st.config.objective.run_label(), horizon, exclude_run_ids=list(st.run_ids.values()))
    trial = champions.best_trial(st.conn, champion["run_id"]) if champion else None
    if trial is None or trial["algo"] != algo or not trial["params_json"]:
        return None
    return _parse_params(trial["params_json"])


def _tune_inputs(st: _RunState, cfg: dict, optuna_storage_path: str) -> dict | None:
    """Ce que l'étude Optuna d'une config reçoit (lu dans le parent : préparation du pli, sélection, nom d'étude) ; None si le
    dernier pli est trop court."""
    config = st.config
    horizon, regime, n_feat = int(cfg["horizon"]), cfg["regime"], int(cfg["N"])
    sampler_name, algo = cfg["sampler"], cfg["algo"]
    fd = st.ctx.prepare(horizon, st.last_fold, regime)
    if fd is None or len(fd.y_tr) < config.validation.min_train_rows * 2:
        return None
    cols = _select(st.conn, st.target_col, horizon, st.snapshot_id, config, fd.X_tr, fd.y_tr, n_feat, st.seed)
    study_name = study_name_for(config.name, st.config_hash, horizon, regime, n_feat, sampler_name, algo)
    options = fit_options(config, horizon, _names_of(fd, st.feature_pool, cols))
    return {
        **({"fixed_params": options} if options else {}),
        **({"patience": config.tuning.patience} if config.tuning.patience else {}),
        **({"start_params": _champion_params(st, horizon, algo)} if config.tuning.warm_start else {}),
        "X": fd.X_tr[:, cols], "y": fd.y_tr, "algo": algo, "sampler_name": sampler_name, "n_trials": config.tuning.n_trials,
        "r": fd.value.r_tr if fd.value is not None else None,
        "cv_splits": config.tuning.cv_splits, "seed": st.seed, "storage_path": optuna_storage_path,
        "study_name": study_name, "bounds": config.tuning.optuna_bounds, "horizon": horizon,
        "embargo_bars": config.validation.embargo_bars, "purge": config.validation.purge,
        "embargo_enabled": config.validation.embargo_enabled, "criterion": _criterion(config),
        "metric_digits": config.validation.metric_digits, "pruner": config.tuning.pruner}


def _tune_one(st: _RunState, cfg: dict, optuna_storage_path: str) -> None:
    """Optuna on the last fold's train (purged inner CV, F02; every trial
    registered, F03), then the tuned config re-evaluated on every fold."""
    config = st.config
    horizon = int(cfg["horizon"])
    t_tune_start = time.time()
    kwargs = _tune_inputs(st, cfg, optuna_storage_path)
    if kwargs is None:
        return
    try:
        best_params, best_cv = tune_config(
            **kwargs, registry=trackdb.TrialRecorder(st.conn, config.objective.run_label(), horizon,
                                                     run_id=st.run_ids[horizon], detail=kwargs["study_name"]))
    except InnerCVInfeasible as exc:
        log.warning(f"  [WARN] h={horizon}d {cfg['regime']} N={int(cfg['N'])} {cfg['sampler']} {cfg['algo']}: Optuna skipped -- {exc}")
        return
    _tune_finish(st, cfg, best_params, best_cv, t_tune_start)


def _tune_finish(st: _RunState, cfg: dict, best_params: dict, best_cv: float, t_tune_start: float) -> None:
    """Essai réglé créé puis réévalué sur chaque pli (dans le parent, dans l'ordre des configs)."""
    config = st.config
    horizon, regime, n_feat = int(cfg["horizon"]), cfg["regime"], int(cfg["N"])
    sampler_name, algo = cfg["sampler"], cfg["algo"]
    run_id = st.run_ids[horizon]
    best_params = _model_params(config, algo, best_params)
    log.info(f"  h={horizon}d {regime} N={n_feat} {sampler_name} {algo}: "
             f"cv_{_criterion(config)}={best_cv:.4f} params={best_params}")
    if note := bounds_note(algo, best_params, config.tuning.optuna_bounds):       # CO32
        log.info(note)

    tuned_key = (horizon, regime, n_feat, sampler_name, algo, json.dumps(best_params, sort_keys=True))
    st.tuned_trial_ids[tuned_key] = trackdb.create_trial(
        st.conn, run_id, regime, algo, sampler_name, n_feat,
        selector=config.selection.method, params_json=json.dumps(best_params))
    st.n_trials_per_run[run_id] += 1
    tuned_trial_id = st.tuned_trial_ids[tuned_key]

    for k in range(config.validation.n_wf_folds):
        fd = st.ctx.prepare(horizon, k, regime)
        if fd is None:
            continue
        cols = _select(st.conn, st.target_col, horizon, st.snapshot_id, config, fd.X_tr, fd.y_tr, n_feat, st.seed)
        options = fit_options(config, horizon, _names_of(fd, st.feature_pool, cols))
        met, y_pred, confidence, p_up, proba4 = _fit_eval_full(
            fd.X_tr[:, cols], fd.y_tr, fd.X_te[:, cols], fd.y_te, sampler_name, algo, st.seed,
            calibration=config.models.calibration, calibration_method=config.models.calibration_method,
            calibration_min_class_rows=config.models.calibration_min_class_rows,
            calibration_gap=horizon, sample_weight=fd.sample_weight, ind_matrix=fd.ind_matrix,
            deep_skip_context_rows=config.models.deep_skip_context_rows,
            uniqueness_weights_enabled=config.sampling.uniqueness_weights, value=fd.value,
            metric_digits=config.validation.metric_digits, return_proba=True, **{**options, **best_params})
        st.tuned_rows.append({"horizon": horizon, "fold": k + 1, "regime": regime, "N": n_feat,
                              "sampler": sampler_name, "algo": algo, "best_params": str(best_params),
                              "effective_n_train": fd.effective_n, "test_start": fd.test_start,
                              "test_end": fd.test_end, **met})
        trackdb.add_fold_metrics(st.conn, tuned_trial_id, fold_index=k + 1, split="test", metrics=met)
        trackdb.add_predictions(st.conn, tuned_trial_id, fold_index=k + 1, split="test",
                                ts=fd.test_dates, y_true=fd.y_te, y_pred=y_pred, y_proba=confidence, p_up=p_up, proba4=proba4)
    trackdb.record_phase_timing(st.conn, run_id, "tuning", t_tune_start, time.time())


def _tune(st: _RunState) -> None:
    """Walk-forward only (relies on `ctx.prepare`'s train=prefix topology).
    Phase 3.2 (`patrick resume`): studies persisted in `optuna.db` (never
    `patrick.db`) under a deterministic, versioned name."""
    config = st.config
    if not (st.is_walkforward and config.tuning.enabled and len(st.board.rows)):
        return
    top_configs = _tuning_candidates(st)
    log.info(f"\n[OPTUNA] tuning the {len(top_configs)} best configs "
             f"({config.tuning.n_trials} trials, CV={config.tuning.cv_splits}, "
             f"per_horizon={config.tuning.optuna_select_top_k_per_horizon})...")
    os.makedirs(config.output.dir, exist_ok=True)
    optuna_storage_path = os.path.join(config.output.dir, "optuna.db")
    jobs = tuning_jobs(len(top_configs))
    if jobs <= 1:
        for cfg in top_configs:
            _tune_one(st, cfg, optuna_storage_path)
        return
    _tune_parallel(st, top_configs, optuna_storage_path, jobs)


def _tune_parallel(st: _RunState, top_configs: list[dict], optuna_storage_path: str, jobs: int) -> None:
    """A1 (200 idées, 2026-12-09) : les études Optuna (indépendantes, chacune sa graine) tournent dans `jobs` processus ; chaque
    processus enregistre ses essais au fil de l'eau par sa propre connexion (même comptage F03 qu'en séquentiel, interruption
    comprise). Les essais réglés sont ensuite créés et réévalués dans le parent, dans l'ordre des configs."""
    config = st.config
    t_start = time.time()
    prepared = [(cfg, _tune_inputs(st, cfg, optuna_storage_path)) for cfg in top_configs]
    todo = [(cfg, kw) for cfg, kw in prepared if kw is not None]
    log.info(f"[OPTUNA] {len(todo)} études en parallèle ({jobs} processus)")
    db_path = st.conn.execute("PRAGMA database_list").fetchone()[2]      # la base du run (`db_path` de run_pipeline)
    tasks = [(tune_config_task, (), {**kw, "recorder": (db_path, config.objective.run_label(), int(cfg["horizon"]),
                                                       st.run_ids[int(cfg["horizon"])], kw["study_name"])})
             for cfg, kw in todo]
    init_storage(optuna_storage_path)
    results = parallel.run_ordered(tasks, jobs)
    for (cfg, _kw), result in zip(todo, results, strict=True):
        if result[0] == "infeasible":
            log.warning(f"  [WARN] h={int(cfg['horizon'])}d {cfg['regime']} N={int(cfg['N'])} {cfg['sampler']} {cfg['algo']}: "
                        f"Optuna skipped -- {result[1]}")
            continue
        _tune_finish(st, cfg, result[1], result[2], t_start)


def _export_tables(st: _RunState) -> pd.DataFrame:
    """Leaderboard (+ baselines) and tuned CSVs, then per-run averaged
    baseline metrics (`baseline_metric` has no fold column). Returns the
    tuned rows as a DataFrame."""
    config = st.config
    t_start = time.time()
    tuned_df = pd.DataFrame(st.tuned_rows)
    if st.baseline_rows:
        st.board.rows.extend(st.baseline_rows)
    csv_path = st.board.export(config.output.dir, config.name)
    if len(tuned_df):
        os.makedirs(config.output.dir, exist_ok=True)
        tuned_path = os.path.join(config.output.dir, f"{config.name}_tuned.csv")
        tuned_df.to_csv(tuned_path, index=False)
        log.info(f"[EXPORT] {tuned_path}")
    log.info(f"[EXPORT] {csv_path}")
    st.record_phase_all_runs("export", t_start, time.time())

    for (run_id, baseline_name), fold_dicts in st.baseline_accum.items():
        agg = {}
        for m in {k for d in fold_dicts for k in d}:
            values = [v for v in (d.get(m) for d in fold_dicts) if v is not None and not is_nan(v)]
            if values:
                agg[m] = float(np.mean(values))
        trackdb.add_baseline_metrics(st.conn, run_id, baseline_name, split="test", metrics=agg)
    return tuned_df


def _best_tuned(tuned_df: pd.DataFrame, group_cols: list[str], one_se: bool, horizon: int | None = None,
                metric: str = "F1_dir") -> dict | None:
    """The best fold-averaged tuned configuration (of one horizon, or of all) on `metric`: the highest mean, or with `one_se` the
    parsimony rule's choice over the folds (`Leaderboard.best`). Carries the F1_dir / AUC_dir means whatever the criterion."""
    rows = tuned_df if horizon is None else tuned_df[tuned_df["horizon"] == horizon]
    if not len(rows):
        return None
    cols = group_cols + ["best_params"]
    board = Leaderboard()
    board.rows = rows.to_dict("records")
    return board.best(metric=board.usable_metric(metric), group_cols=tuple(cols), one_se=one_se)


def _higher(candidate: dict, reference: dict, metric: str) -> bool:
    """`candidate` bat `reference` sur `metric` ; une valeur absente ne bat rien."""
    a, b = candidate.get(metric), reference.get(metric)
    if a is None or pd.isna(a):
        return False
    return b is None or pd.isna(b) or a > b


def _select_finals(st: _RunState, best: dict | None, tuned_df: pd.DataFrame) -> tuple[dict | None, dict[int, dict]]:
    """Global winner and one winner per horizon, each the better of the
    fold-averaged scan and the fold-averaged tuned configs (F07: never a
    single fold). Per-horizon export: `predict --live` needs an exported
    model for EVERY horizon's run_id, not only the global winner's.

    With `selection.one_se_rule`, the scan's choice AND the tuned choice are each the parsimony rule's pick (the tuned
    one is picked among the tuned configurations by the same rule): a plain maximum at this last step would undo the rule
    whenever tuning is active -- the tuned version of a bigger model almost always beats the untuned simple one."""
    group_cols = ["horizon", "regime", "N", "sampler", "algo"]
    one_se = st.config.selection.one_se_rule
    crit = st.board.usable_metric(_criterion(st.config))
    final_best = dict(best) if best else None
    if len(tuned_df):
        tuned_best = _best_tuned(tuned_df, group_cols, one_se, metric=crit)
        if tuned_best is not None and (final_best is None or _higher(tuned_best, final_best, crit)):
            final_best = tuned_best

    final_best_by_horizon: dict[int, dict] = {}
    for horizon in st.config.objective.horizons:
        best_h = _board_for_horizon(st.board, horizon).best(metric=crit, one_se=one_se)
        if len(tuned_df):
            tuned_h = _best_tuned(tuned_df, group_cols, one_se, horizon, metric=crit)
            if tuned_h is not None and (best_h is None or _higher(tuned_h, best_h, crit)):
                best_h = tuned_h
        if best_h is not None:
            final_best_by_horizon[horizon] = best_h
    return final_best, final_best_by_horizon


def _full_history_pool(st: _RunState) -> tuple[pd.DataFrame, list[str]]:
    """Pool of the final models (parametric fit on the whole history). CPCV
    already built it (single fit) -- reused as-is."""
    if not st.is_walkforward:
        return st.cpcv_full_pool, st.cpcv_interaction_formulas
    full_pool = pd.concat([st.base_pool, build_parametric_pool(st.raw, st.config, fit_end_idx=None,
                                                               conn=st.conn, snapshot_id=st.snapshot_id)], axis=1)
    full_pool = full_pool.loc[:, ~full_pool.columns.duplicated()]
    formulas = st.pool_builder.interaction_formulas
    if formulas:
        full_pool = pd.concat([full_pool, _apply_interaction_formulas(full_pool, formulas)], axis=1)
    return full_pool, formulas


def _export_one(args: tuple, kwargs: dict) -> tuple[str, dict[str, dict], float, float]:
    """Modèle final d'un horizon, ici ou dans un autre processus : `(fichier, références de dérive à écrire, début, fin)`."""
    t_start, references = time.time(), {}
    path = export_best_model(*args, **kwargs, drift_out=references)
    return path, references, t_start, time.time()


def _export_models(st: _RunState, final_best_by_horizon: dict[int, dict]) -> tuple[dict[int, str], dict[int, int]]:
    """One exported model per horizon with a winner (joblib + meta + drift
    reference), its trial marked `is_best`. Returns (model_paths,
    trial_id_by_horizon)."""
    full_pool, interaction_formulas = _full_history_pool(st)
    # The final models train on the whole history: so does their universe
    # reduction (never the decision of an earlier, shorter fold).
    export_features, reduction_info = st.feature_pool, None
    if st.universe is not None and st.universe.enabled:
        whole_history = np.ones(len(st.raw), dtype=bool)
        export_features = st.universe.features(st.feature_pool, whole_history, "final model (whole history)")
        reduction_info = {"corr_threshold": st.universe.threshold, "lookback": st.universe.lookback,
                          **st.universe.decision(whole_history).to_dict()}
    model_paths: dict[int, str] = {}
    trial_id_by_horizon: dict[int, int] = {}
    symbol = st.config.objective.target_symbol
    tasks = [(_export_one, ((full_pool, st.target_col, export_features, st.config, best_h, st.config.output.dir),
                            {"seed": st.seed, "interaction_formulas": interaction_formulas,
                             "universe_reduction": reduction_info, "run_id": st.run_ids[horizon]}), {})
             for horizon, best_h in final_best_by_horizon.items()]
    jobs = parallel.resolve_jobs(len(tasks), int(full_pool.memory_usage(index=False).sum()))
    # Un horizon par processus ; la base n'est écrite que d'ici, dans l'ordre des horizons.
    exported = parallel.run_ordered(tasks, jobs)
    for (horizon, best_h), (h_model_path, references, t_start, t_end) in zip(final_best_by_horizon.items(), exported, strict=True):
        st.drift_reference_before[horizon] = trackdb.get_drift_references(st.conn, symbol, horizon)
        for feature, reference in references.items():
            trackdb.save_drift_reference(st.conn, symbol, horizon, feature, reference)
        trackdb.record_phase_timing(st.conn, st.run_ids[horizon], "export", t_start, t_end)
        model_paths[horizon] = h_model_path

        h_best_key = (int(best_h["horizon"]), best_h["regime"], int(best_h["N"]), best_h["sampler"], best_h["algo"])
        h_trial_id = st.trial_ids.get(h_best_key)
        if h_trial_id is None and "best_params" in best_h:
            h_parsed_params = _parse_params(best_h["best_params"])
            h_trial_id = st.tuned_trial_ids.get(h_best_key + (json.dumps(h_parsed_params, sort_keys=True),))
        if h_trial_id is not None:
            trackdb.mark_best_trial(st.conn, h_trial_id, artifact_path=h_model_path)
            trial_id_by_horizon[horizon] = h_trial_id
    return model_paths, trial_id_by_horizon


def _final_holdout(st: _RunState, final_best: dict, best_trial_id: int | None) -> dict | None:
    """Phase 2.1 -- a single re-evaluation of the already-chosen config on the
    terminal holdout, never used to choose among several. Returns the whole
    evaluation (metrics, predictions, baselines' holdout predictions -- the
    latter feed the final Diebold-Mariano test, F08)."""
    if not st.has_holdout:
        return None
    holdout_eval = _evaluate_holdout(st.conn, st.snapshot_id, st.pool_builder, st.target_col, st.feature_pool,
                                     st.config, st.all_dates_full, st.n_wf, final_best, st.seed,
                                     universe=st.universe, purpose="final_eval",
                                     run_id=st.run_ids[int(final_best["horizon"])])
    if holdout_eval is None:
        return None
    persist_holdout(st, best_trial_id, holdout_eval)
    return holdout_eval


def persist_holdout(st: _RunState, trial_id: int | None, holdout_eval: dict) -> bool:
    """Écrit le holdout d'un essai (métriques + prédictions) une seule fois. Avant, seul le gagnant GLOBAL d'un lancement l'avait : sur un
    lancement de N horizons, N-1 runs n'avaient aucun holdout dans leur entête (0,85 horizon par lancement en moyenne), alors que le duel
    des champions évaluait chaque horizon. Renvoie vrai si quelque chose a été écrit."""
    if trial_id is None:
        return False
    if st.conn.execute("SELECT 1 FROM fold_metric WHERE trial_id = ? AND split = 'holdout' LIMIT 1", (trial_id,)).fetchone():
        return False
    trackdb.add_fold_metrics(st.conn, trial_id, fold_index=0, split="holdout", metrics=holdout_eval["metrics"])
    trackdb.add_predictions(st.conn, trial_id, fold_index=0, split="holdout",
                            ts=holdout_eval["test_dates"], y_true=holdout_eval["y_true"],
                            y_pred=holdout_eval["y_pred"], y_proba=holdout_eval["y_proba"],
                            p_up=holdout_eval.get("p_up"), proba4=holdout_eval.get("proba4"), y_value=holdout_eval.get("y_value"))
    return True


def _final_diebold_mariano(st: _RunState, final_best: dict, holdout_eval: dict | None) -> dict | None:
    """Phase 2.5 -- DM vs the class-specific and the common baseline, on the
    terminal holdout (F08), persisted in `dm_result` with its sample (P6.4,
    X5). Walk-forward only."""
    if not st.is_walkforward:
        return None
    dm_result = _evaluate_diebold_mariano(st.conn, st.snapshot_id, st.ctx, final_best, st.last_fold, st.seed,
                                          holdout_eval=holdout_eval)
    if dm_result is not None:
        run_id = st.run_ids[int(final_best["horizon"])]
        for kind in ("class_specific", "common"):
            if dm_result.get(kind) is not None:
                trackdb.save_dm_result(st.conn, run_id, dm_result[kind], kind=kind, sample=dm_result["sample"],
                                       loss=dm_result[kind].get("loss", "class4"))
    return dm_result


def _final_dm_brier(st: _RunState, final_best: dict, holdout_eval: dict | None) -> None:
    """DM sur le Brier (ADR 0010) et sur la log-loss de P(hausse), enregistrés dans `dm_brier_result` / `dm_logloss_result` ; des diagnostics
    de plus, jamais un échec de run."""
    if holdout_eval is None or not st.is_walkforward:
        return
    try:
        horizon = int(final_best["horizon"])
        result = dm_brier(holdout_eval["y_true"], holdout_eval.get("p_up"), holdout_eval.get("train_up_rate"), horizon)
        if result is not None:
            trackdb.save_dm_brier(st.conn, st.run_ids[horizon], result)
            log.info(f"  [DM-BRIER] h={horizon}d : Brier {result['brier_model']:.4f} contre {result['brier_baseline']:.4f} "
                     f"(taux de hausse de l'entraînement), p = {result['p_value']}")
        result = dm_logloss(holdout_eval["y_true"], holdout_eval.get("p_up"), holdout_eval.get("train_up_rate"), horizon)
        if result is not None:
            trackdb.save_dm_logloss(st.conn, st.run_ids[horizon], result)
            log.info(f"  [DM-LOGLOSS] h={horizon}d : log-loss {result['logloss_model']:.4f} contre {result['logloss_baseline']:.4f}, "
                     f"p = {result['p_value']}")
    except Exception:  # noqa: BLE001 -- diagnostic : il ne doit jamais empêcher un run de se terminer
        traceback.print_exc()


def _finish_runs(st: _RunState) -> None:
    """`finish_run` for every horizon, then the plain-text phase timing log
    (needs `run.finished_at` to compute totals, hence after)."""
    for horizon, run_id in st.run_ids.items():
        if st.n_trials_per_run[run_id] == 0:
            # Aucune configuration évaluée à cet horizon (tous les plis exclus : trop peu de lignes). 33 runs d'octobre 2026 (séries FRED
            # mensuelles à 1 jour, presque toujours sans variation) se terminaient « done » sans un mot ; ils sont maintenant en échec, avec la raison.
            reason = (f"aucune configuration évaluable à h={horizon} : tous les plis ont été exclus (lignes d'entraînement ou de test "
                      "insuffisantes ; série presque toujours inchangée à cet horizon ?)")
            log.warning(f"  [WARN] {reason}")
            trackdb.finish_run(st.conn, run_id, status="failed", n_trials=0, error=reason)
        else:
            trackdb.finish_run(st.conn, run_id, status="done", n_trials=st.n_trials_per_run[run_id])
    # D48 : coût de calcul de l'invocation (les horizons d'une même invocation partagent processus et calcul)
    cpu_s, peak = compute_cost.cpu_seconds() - st.cpu0, compute_cost.peak_rss_mb()
    for run_id in st.run_ids.values():
        trackdb.record_compute_cost(st.conn, run_id, cpu_s, peak)
    for run_id in st.run_ids.values():
        breakdown = trackhistory.phase_breakdown_for_run(st.conn, run_id)
        timing_log_path = phase_timing_log.write_phase_timing_log(st.config.output.dir, run_id, breakdown)
        log.info(f"[EXPORT] phase timing log -> {timing_log_path}")


def _model_params(config: RunConfig, algo: str, tuned: dict | None = None) -> dict:
    """Paramètres COMPLETS d'un modèle à rejouer (holdout, export, duel de champions) : ceux d'Optuna, plus, pour un réseau, les réglages du
    run (`models.deep`) -- sinon rejouer ce modèle depuis un autre run lui donnerait les réglages de CE run-là."""
    params = dict(tuned or {})
    if algo in D.ALL_DL_ALGOS and config.models.deep is not None:
        params = {**config.models.deep.model_dump(), **params}
    return params


def _prepare_deep_models(config: RunConfig) -> None:
    """Réseaux de neurones : refus immédiat (avant tout téléchargement) si PyTorch manque, puis réglages du run posés pour tous les
    appels de `get_classifier` du processus (scan, Optuna, holdout, export). Sans réseau dans `models.algos`, ne fait rien d'autre que
    réinitialiser les réglages du run précédent."""
    wanted = [a for a in config.models.algos if a in D.ALL_DL_ALGOS]
    registry.set_deep_defaults(config.models.deep.model_dump() if (wanted and config.models.deep is not None) else None)
    if wanted:
        deep_module.require_torch()


def run_pipeline(config: RunConfig, store: DataStore | None = None,
                  force_ingest: bool = False, db_path: str | None = None,
                  job_id: str | None = None, snapshot_id: str | None = None) -> dict:
    """Ingestion -> run registration -> base pool -> scan (walk-forward or
    CPCV) -> stability -> holdout diagnostic -> Optuna -> CSV exports ->
    final selection -> per-horizon model export -> holdout / Diebold-Mariano
    / cumulative trials / PBO -> finish. Each phase is a function of
    `_RunState`; the sequence is pinned by `tests/pipeline/test_run_pipeline_golden.py`.

    `snapshot_id` (`patrick resume`): replays exactly that snapshot from the
    local data lake (`data.ingest.load_snapshot`) instead of `ingest()` --
    which would load the LATEST snapshot of the key, i.e. possibly a newer
    FRED vintage than the one the interrupted run was launched on. `None`
    (default, every fresh run) keeps the regular `ingest()` path."""
    refuse_non_target(config, resumed=snapshot_id is not None)
    resumed = snapshot_id is not None
    mode = config.selection.screening_mode
    if mode in ("staged", "total_window") and config.validation.scheme != "walkforward":
        raise ValueError("La présélection progressive nécessite le schéma walk-forward.")
    if mode == "staged" and config.validation.n_wf_folds < 2:
        raise ValueError("La présélection progressive nécessite au moins deux folds walk-forward.")
    store = store or DataStore()
    seed = config.output.seed
    if snapshot_id is None:
        # Run neuf (une reprise rejoue la règle de son enregistrement) : règle d'alignement des séances d'aujourd'hui,
        # écrite dans la config pour que le live, l'explication et la reprise la rejouent (ADR 0007).
        config.objective.session_rule = CURRENT_SESSION_RULE
        # Au moins la méthode courante ; une méthode plus récente demandée explicitement (la 3, codée non activée, ADR 0011) est gardée.
        config.validation.method_version = max(config.validation.method_version, D.CURRENT_METHOD_VERSION)
        config.validation.drop_stale_returns = True
        config.validation.holdout_boundary_purge = True       # ADR 0045 : aucune étiquette d'entraînement ou de pli n'atteint le holdout
        config.validation.cpcv_thresholds_per_combo = True
        config.validation.sign_first_classes = True
        config.output.dir_in_hash = False                      # C18 : hachage indépendant du dossier de sortie
        config.data_quality.ingest_version = D.CURRENT_INGEST_VERSION      # A39/A32 : séances de la cible, cours positifs
        config.validation.metric_digits = None                 # A11 : mesures sans arrondi
        # C10/A6/C9 : l'ancien filtre de Kalman (échelle de lissage liée à la longueur du train, début comblé par le futur) cède la
        # place à `kalman_mm` (covariances par les moments, `features/kalman_variants.py`).
        config.features.vol_models = kalman_variants.new_run_models(config.features.vol_models)
        if config.validation.cpcv_post_test_purge_bars is None:
            # A12 : purge après chaque groupe de test du CPCV = plus longue fenêtre des familles de variables du run (au moins 252).
            config.validation.cpcv_post_test_purge_bars = feature_lookback.max_feature_lookback(config)
        if config.models.calibration and not config.models.calibration_min_class_rows:
            config.models.calibration_min_class_rows = D.CALIBRATION_MIN_CLASS_ROWS     # C44
        config.models.deep_skip_context_rows = True            # A22 : lignes à contexte approché hors des mesures des réseaux à fenêtre
    t0 = time.time()
    cpu0 = compute_cost.cpu_seconds()                          # D48 : CPU consommé par CETTE invocation
    _reset_calibration_skips()
    _prepare_deep_models(config)
    registry.set_stack_defaults(config.models.stack_settings() if config.models.stacking else None)
    registry.set_temporal_bags(config.models.temporal_bags)                  # I46

    # Ingestion runs before any run_id exists: timed here, written once the
    # run rows are created (same duplication as run.started_at).
    t_ingest_start = time.time()
    if snapshot_id is not None:
        raw = load_snapshot(config.objective, config.universe, snapshot_id, store)
    else:
        raw = ingest(config.objective, config.universe, store, force=force_ingest,
                     data_quality=config.data_quality)
        # Run neuf seulement (une reprise rejoue son instantané) : jamais d'entraînement sur une cible Yahoo arrêtée (MTF=F, ADR 0035)
        # ni sur une cible aux cours figés (STLAP.PA, ALI=F).
        raw = ensure_launchable_target(raw, config.objective, config.data_quality, forced=force_ingest,
                                       reingest=lambda: ingest(config.objective, config.universe, store, force=True,
                                                               data_quality=config.data_quality))
    _require_alpha_columns(raw, config)
    if snapshot_id is None:
        _apply_effective_holdout(raw, config)          # ADR 0046 : une reprise rejoue la durée enregistrée dans sa configuration
    raw = _align_raw(raw, config, resumed=snapshot_id is not None)
    t_ingest_end = time.time()

    conn = trackdb.connect(db_path)
    try:
        snapshot_id, config_hash, run_ids = _register_runs(conn, config, raw, seed, job_id)
        st = _RunState(config=config, conn=conn, raw=raw, target_col=clean_symbol(config.objective.target_symbol),
                       seed=seed, t0=t0, snapshot_id=snapshot_id, config_hash=config_hash, run_ids=run_ids,
                       all_dates_full=raw.index, cpu0=cpu0)
        st.universe = _FoldUniverse(raw, st.target_col, config)
        st.scan_checkpoint = _scan_checkpoint_for(config, snapshot_id, config_hash, seed, resumed)
        st.record_phase_all_runs("ingestion", t_ingest_start, t_ingest_end)

        t_pool_start = time.time()
        log.info("[FEATURES] building the base pool (causal, shared by all folds)...")
        st.base_pool = build_base_feature_pool(raw, config, st.target_col)
        log.info(f"[FEATURES] base pool: {st.base_pool.shape[1]} columns ({time.time()-t0:.1f}s)")
        assert (st.base_pool.index == st.all_dates_full).all(), "feature construction must not change the date index"

        if st.is_walkforward:
            _prepare_walkforward(st, t_pool_start)
            _scan_walkforward(st)
        else:
            _scan_cpcv(st)

        n_scan_fits = st.n_scan_evals or len(st.board.rows)  # CPCV does not count fits one by one
        log.info(f"\n[SCAN] {n_scan_fits} evaluations in {(time.time()-t0)/60:.1f}min")
        _report_calibration_skips(n_scan_fits)
        crit = st.board.usable_metric(_criterion(config))
        best = st.board.best(metric=crit, one_se=config.selection.one_se_rule)
        if best:
            log.info(f"[BEST before Optuna] h={best['horizon']}d {best['regime']} N={best['N']} "
                     f"{best['sampler']} {best['algo']} -> {crit}={best[crit]} F1_dir={best.get('F1_dir')}")

        _track_stability(st)
        _holdout_diagnostic(st)
        _tune(st)
        tuned_df = _export_tables(st)
        final_best, final_best_by_horizon = _select_finals(st, best, tuned_df)

        model_path, model_paths = None, {}
        holdout_result = dm_result = pbo_result = holdout_diagnostic_result = placebo_result = None
        cumulative_trials = 0
        effective_trials = None
        trial_id_by_horizon: dict[int, int] = {}
        known_holdout_evals: dict[int, dict] = {}
        if final_best is not None:
            final_horizon = int(final_best["horizon"])
            model_paths, trial_id_by_horizon = _export_models(st, final_best_by_horizon)
            model_path = model_paths.get(final_horizon)
            holdout_eval = _final_holdout(st, final_best, trial_id_by_horizon.get(final_horizon))
            holdout_result = holdout_eval["metrics"] if holdout_eval is not None else None
            if holdout_eval is not None and final_best_by_horizon.get(final_horizon) == final_best:
                known_holdout_evals[final_horizon] = holdout_eval
            dm_result = _final_diebold_mariano(st, final_best, holdout_eval)
            _final_dm_brier(st, final_best, holdout_eval)
            placebo_result = _placebo_lag(st, final_best, holdout_eval)
            # Phase 2.2/2.4 -- cumulative trials (registry, F03) and PBO over
            # the whole history of this target/horizon (CPCV paths when that
            # scheme is active).
            target = config.objective.run_label()
            cumulative_trials = trackstats.count_cumulative_trials(conn, target, final_horizon)
            # I40 : le même compteur en paris distincts, mesuré avant l'archivage des prédictions du scan (fin de job)
            effective_trials = trackstats.effective_cumulative_trials(conn, target, final_horizon, run_ids[final_horizon])
            if effective_trials["ratio"] is not None:
                log.info(f"[ESSAIS] {cumulative_trials} essais cumulés ≈ {effective_trials['effective']} paris distincts "
                         f"(les {effective_trials['run_trials']} essais du scan en valent ≈ {effective_trials['li_ji']:.1f} indépendants)")
            pbo_fn = trackstats.pbo_for_target if st.is_walkforward else trackstats.pbo_for_target_cpcv
            pbo_result = pbo_fn(conn, target, final_horizon, final_best["regime"])
            if st.is_walkforward:
                holdout_diagnostic_result = trackholdout.spearman_test_vs_holdout(
                    conn, run_ids[final_horizon], metric="F1_dir")

        _finish_runs(st)
        if st.ctx is not None:                             # A3 / A30 : ce que les caches bornés du run ont servi
            log.info(f"[CACHES] plis préparés {st.ctx._prepared.stats()} ; pools par coupure {st.ctx.pool_builder._cache.stats()}")
        if st.scan_checkpoint is not None:                 # A14 : run terminé, ses points de reprise ne servent plus
            if st.scan_checkpoint.hits:
                log.info(f"[REPRISE] {st.scan_checkpoint.hits} ajustement(s) du scan repris du lancement interrompu.")
            st.scan_checkpoint.clear()
        # KPI summary of this launch (per algorithm, per number of features,
        # ranking, best per horizon): printed in the worker log, returned for
        # the job summary and the web page. Never fails a finished run.
        kpi_summary_result = None
        try:
            kpi_summary_result = trackkpi.summarize(conn, list(run_ids.values()))
            log.info("\n" + trackkpi.format_text(kpi_summary_result) + "\n")
        except Exception:  # noqa: BLE001 -- reporting only: a failed summary must never fail a finished run
            traceback.print_exc()
        # Champion / challenger (option A): once the runs are finished, each
        # exported horizon's model duels the model in title on the same
        # holdout; the loser is archived then pruned. Never fails the run.
        champion_decisions = {}
        if trial_id_by_horizon:
            from patrick.pipeline.champion_duel import duel_and_promote
            champion_decisions = duel_and_promote(st, final_best_by_horizon, trial_id_by_horizon,
                                                  known_holdout_evals)
        return {
            "leaderboard": st.board.as_df(),
            "tuned": tuned_df,
            "best_before_tuning": best,
            "final_best": final_best,
            "model_path": model_path,
            "model_paths": model_paths,
            "elapsed_s": time.time() - t0,
            "holdout": holdout_result,
            "diebold_mariano": dm_result,
            "placebo": placebo_result,
            "cumulative_trials": cumulative_trials,
            "effective_trials": effective_trials,
            "pbo": pbo_result,
            "holdout_diagnostic": holdout_diagnostic_result,
            "champions": champion_decisions,
            "kpi_summary": kpi_summary_result,
        }
    finally:
        conn.close()
