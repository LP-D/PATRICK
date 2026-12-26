"""Ingestion orchestration: target + feature universe (yfinance + FRED),
aligned on a common index, cached in the local data lake.
"""
from __future__ import annotations

import os
import time

import pandas as pd

from patrick.config.schema import DataQualityConfig, ObjectiveConfig, UniverseConfig
from patrick.core.run_log import run_logger
from patrick.data import (
    freshness,
    history_repair,
    publication_lag,
    quarantine,
    requested_series,
    user_series,
)
from patrick.data import quality as quality_module
from patrick.data.session_calendar import session_lag_days, session_rule_tag
from patrick.data.sources import fred_source, yfinance_source
from patrick.data.sources.fred_source import FRED_API_KEY_ENV
from patrick.data.store import DataStore
from patrick.storage.cache_manager import LocalCache

log = run_logger()


def _apply_session_lag(yf_df: pd.DataFrame, tickers: list[str], objective: ObjectiveConfig) -> pd.DataFrame:
    """Shifts by one bar the columns whose asset class closes after the
    target's (Phase 0.4 — see `data/session_calendar.py`): a "same calendar
    date" join implicitly treats as simultaneous market closes that aren't
    (e.g. a US close used "for the day" for a target that already closed
    earlier the same UTC day).

    `objective.disable_session_lag` (correction report, C7): toggle added
    only for `patrick audit degradation`, never used in production (default
    False -- fix always applied)."""
    if objective.disable_session_lag:
        return yf_df
    reverse = {yfinance_source.clean_symbol(t): t for t in tickers}
    out = yf_df.copy()
    lagged = []
    for col in out.columns:
        original_symbol = reverse.get(col, col)
        if session_lag_days(original_symbol, "yfinance",
                             objective.target_symbol, objective.target_source, rule=objective.session_rule):
            out[col] = out[col].shift(1)
            lagged.append(original_symbol)
    if lagged:
        log.info(f"  [ALIGNMENT] {len(lagged)} tickers shifted by one bar "
                 f"(close later than the target's): {', '.join(lagged[:8])}"
                 f"{'...' if len(lagged) > 8 else ''}")
    return out


def _follow_served_bars(store: DataStore, yf_df: pd.DataFrame, yf_reported: pd.DataFrame, partial: dict, symbols: dict[str, str]) -> None:
    """Séries tronquées par le lot et gardées par le repli de `download_universe` : leur copie en cache a jusqu'à 7 jours, et le lot vient
    de servir la barre du jour. Elles suivent les vraies barres (`history_repair.known_bars`), sur place, avant le décalage de séance.
    Aucune requête de plus : les barres sont déjà là. Un échec laisse la copie telle quelle, il ne casse jamais une ingestion."""
    for col in [c for c in partial if c in yf_df.columns]:
        try:
            bars = history_repair.known_bars(store, col, symbols.get(col, col), partial[col])
            if bars.empty:
                continue
            yf_df[col] = history_repair.follow_bars(yf_df[col], bars, yf_df.index, lagged=False)
            yf_reported[col] = yf_reported[col].fillna(bars.reindex(yf_reported.index))
        except Exception as exc:  # noqa: BLE001 -- secours, jamais une cause d'échec
            log.info(f"  [REPAIR] {col}: cached copy kept as is ({type(exc).__name__}: {exc}).")


def _restore_lost_series(store: DataStore, cache_key: str, pit: str, lost: dict[str, str], partial: dict,
                         objective: ObjectiveConfig, requested_end: pd.Timestamp, calendar: pd.DatetimeIndex,
                         issues: list) -> dict[str, pd.Series]:
    """Reprend dans les instantanés du magasin l'historique des séries que le fournisseur ne sert plus en entier
    (`data/history_repair.py`) ; leurs exclusions sortent de `issues`. Une panne de la reprise ne casse jamais une ingestion :
    les séries restent alors exclues, comme avant."""
    lagged = set()
    if not objective.disable_session_lag:
        lagged = {c for c, t in lost.items() if session_lag_days(t, "yfinance", objective.target_symbol, objective.target_source,
                                                                 rule=objective.session_rule)}
    try:
        restored, observed = history_repair.restore(store, cache_key, pit, lost, partial, lagged, requested_end, calendar)
    except Exception as exc:  # noqa: BLE001 -- la reprise est un secours, jamais une cause d'échec
        log.warning(f"  [REPAIR] history repair failed ({type(exc).__name__}: {exc}) -- series stay excluded.")
        return {}
    if not restored:
        return {}
    store.record_series_observations(observed, source="yfinance")
    issues[:] = [i for i in issues if not (i.series in restored and i.reason in history_repair.PROVIDER_REASONS)]
    log.info(f"  [REPAIR] {len(restored)} series truncated by the provider restored from the data lake: "
             f"{', '.join(sorted(restored)[:8])}{'...' if len(restored) > 8 else ''}")
    return restored


def _restore_truncated_target(store: DataStore, cache_key: str, pit: str, objective: ObjectiveConfig, universe: UniverseConfig,
                              target: pd.Series, dq: DataQualityConfig, *, just_served: bool) -> tuple[pd.Series, bool]:
    """`(cible, reprise ?)`. Une cible Yahoo dont il ne reste que quelques barres retrouve son historique (`history_repair.restore_target`) ;
    toute autre est rendue telle quelle, sans lecture du magasin. Un échec laisse la cible telle que servie."""
    n_served = int(target.notna().sum())
    if objective.target_source != "yfinance" or n_served > history_repair.KEEP_BARS:
        return target, False
    try:
        rebuilt = history_repair.restore_target(store, cache_key, pit, objective.target_symbol, target, universe.start_date,
                                                own_days=dq.ingest_version >= 1, just_served=just_served)
    except Exception as exc:  # noqa: BLE001 -- secours, jamais une cause d'échec
        log.warning(f"  [REPAIR] target {objective.target_symbol}: history repair failed ({type(exc).__name__}: {exc}).")
        return target, False
    if rebuilt is None:
        return target, False
    log.info(f"  [REPAIR] target {objective.target_symbol}: only {n_served} bar(s) served, history restored from the data lake "
             f"({len(rebuilt)} sessions, {rebuilt.index[0].date()} -> {rebuilt.index[-1].date()}).")
    return rebuilt, True


def _last_date(s: pd.Series) -> str | None:
    valid = s.dropna().index
    return str(pd.Timestamp(valid.max()).date()) if len(valid) else None


def _attach_snapshot_context(df: pd.DataFrame, universe: UniverseConfig,
                              quality_issues: list | None = None) -> None:
    """Context metadata (Phase 1.6) carried via `DataFrame.attrs` — read by
    `pipeline/engine.py` to populate the `snapshot` table without changing
    `ingest()`'s signature (which stays "returns a DataFrame", which every
    existing test already monkeypatches).

    `quality_issues` (Phase 6.5, P6.5): `None` on the cache-hit path (the
    exclusions happened during the original fetch, not replayed here --
    same accepted limitation as `n_tickers`/`fred_source`, recomputed on
    every call rather than persisted with the data itself)."""
    df.attrs["pit_version"] = f"{publication_lag.PIT_VERSION}:{universe.fred_point_in_time}"
    df.attrs["n_tickers"] = len(universe.yf_tickers)
    df.attrs["n_fred_series"] = len(universe.fred_series)
    df.attrs["fred_source"] = "api" if os.environ.get(FRED_API_KEY_ENV) else "scrape"
    df.attrs["quality_issues"] = [i.to_dict() for i in quality_issues] if quality_issues is not None else []


# Dernière cotation RÉELLE de la cible, posée par `ingest()` sur `DataFrame.attrs` (même convention que `_attach_snapshot_context`) :
# le tableau rendu est joint à l'univers puis reporté, sa dernière ligne est celle de l'univers. MTF=F, plus cotée chez Yahoo depuis le
# 2025-12-26, finissait au 2026-12-02 dans son instantané et passait toutes les portes (ADR 0035).
TARGET_LAST_OBS_ATTR = "target_last_obs"

# Les derniers jours où une cible Yahoo a réellement coté (`AAAA-MM-JJ`, croissants), posés par une ingestion qui télécharge. Le tableau joint a
# une ligne par jour où UNE série cote, prolongée par report : week-end d'une crypto, jour férié de la cible, dernière barre que Yahoo n'a
# pas encore publiée. `predict_live` n'écrit de signal que sur ces jours (ADR 0050).
TARGET_DAYS_ATTR = "target_days"
TARGET_DAYS_KEPT = 90                    # au-delà des 30 barres de rattrapage au plus d'une prédiction


# Verdict de la porte « cours figés » sur la cible (`quality.check_frozen_target`), calculé par une ingestion qui télécharge, sur les
# cours RAPPORTÉS de la cible (jamais sur le tableau reporté, où un jour férié comblé passerait pour un cours figé). Noté sur l'entrée
# de l'instantané dans le magasin et dans le cache local, puis relu par les chemins du cache : `{"issue": None}` (contrôlée, saine),
# `{"issue": {...}}` (refusée), absent (instantané d'avant le contrôle, ou cible non contrôlée).
TARGET_FROZEN_ATTR = "target_frozen"

# La cible était tronquée par le fournisseur et son historique vient du magasin (`_restore_truncated_target`), posé par une ingestion qui
# télécharge. Ses clôtures sont complètes, son OHLC peut avoir des trous : la passe live les cherche (`live/ohlc_holes.py`).
TARGET_REPAIRED_ATTR = "target_repaired"


def _target_frozen_verdict(target: pd.Series, objective: ObjectiveConfig, dq: DataQualityConfig,
                           requested_end: pd.Timestamp) -> dict | None:
    """Le verdict à noter, `None` quand la cible n'est pas contrôlée : portes coupées (`dq.enabled=False`) ou cible FRED (pas de
    porte « cours figés » sur une série publiée à son propre calendrier, cf. `check_fred_series`). Sur la fenêtre récente des
    portes (`window_years`), tout l'historique sinon."""
    if not dq.enabled or objective.target_source != "yfinance":
        return None
    start = quality_window_start(dq, requested_end)
    recent = target if start is None else target.loc[target.index >= start]
    issue = quality_module.check_frozen_target(recent.rename(objective.target_symbol), max_run=dq.max_frozen_run,
                                               max_long_run=dq.max_gap_bdays)
    return {"issue": issue.to_dict() if issue is not None else None,
            "window_start": str(start.date()) if start is not None else None}


def _cached_target_last_obs(store: DataStore, objective: ObjectiveConfig) -> str | None:
    """Chemins du cache : la dernière observation enregistrée de la cible (`_series_observations.json`, la plus récente jamais vue,
    relevée avant tout report). Jamais la fin de l'instantané, qui est celle de l'univers joint. Sans enregistrement, rien n'est jugé :
    c'est le cas des instantanés synthétiques des essais, que le worker relit dans un autre processus (un retéléchargement y irait
    chercher le vrai marché)."""
    return (store.series_observation(objective.target_symbol) or {}).get("date_max")


def stale_target(raw: pd.DataFrame, objective: ObjectiveConfig, dq: DataQualityConfig) -> freshness.StaleTargetError | None:
    """L'erreur de fraîcheur d'une cible Yahoo dont la dernière cotation réelle date de plus de `dq.max_gap_bdays` jours ouvrés,
    `None` sinon. Rien pour une cible FRED (calendrier de publication propre, portes de `check_fred_series`) ni pour un tableau qui ne
    porte pas la date (instantané rejoué, doublure d'essai)."""
    if objective.target_source != "yfinance":
        return None
    return freshness.stale_target_error(objective.target_symbol, raw.attrs.get(TARGET_LAST_OBS_ATTR), dq.max_gap_bdays)


def check_target_fresh(raw: pd.DataFrame, objective: ObjectiveConfig, dq: DataQualityConfig) -> None:
    """Lève `freshness.StaleTargetError` pour une cible arrêtée (prédiction du jour : l'ingestion y est déjà forcée)."""
    error = stale_target(raw, objective, dq)
    if error is not None:
        raise error


def frozen_target(raw: pd.DataFrame, objective: ObjectiveConfig, dq: DataQualityConfig) -> quality_module.FrozenTargetError | None:
    """L'erreur d'une cible dont l'ingestion a relevé des cours figés (`TARGET_FROZEN_ATTR`), `None` sinon, sans verdict ou portes
    coupées (un verdict noté par un run aux portes actives peut se relire sur le même instantané)."""
    if not dq.enabled:
        return None
    verdict = raw.attrs.get(TARGET_FROZEN_ATTR) or {}
    issue = verdict.get("issue")
    if not issue:
        return None
    return quality_module.FrozenTargetError(objective.target_symbol, issue["detail"], verdict.get("window_start"))


def _frozen_verdict_missing(raw: pd.DataFrame, objective: ObjectiveConfig, dq: DataQualityConfig) -> bool:
    """Instantané en cache sans verdict alors que la cible devrait en avoir un : construit avant le contrôle. Seulement pour une cible
    Yahoo dont une cotation réelle est enregistrée : les instantanés synthétiques des essais n'en ont pas, et un retéléchargement y
    irait chercher le vrai marché (même règle que `_cached_target_last_obs`)."""
    return (dq.enabled and objective.target_source == "yfinance" and bool(raw.attrs.get(TARGET_LAST_OBS_ATTR))
            and TARGET_FROZEN_ATTR not in raw.attrs)


def ensure_launchable_target(raw: pd.DataFrame, objective: ObjectiveConfig, dq: DataQualityConfig, *, forced: bool,
                             reingest) -> pd.DataFrame:
    """Porte d'un NOUVEAU run (`run_pipeline` sans `snapshot_id`, `run_rl`) : jamais d'entraînement sur une cible Yahoo arrêtée
    (fraîcheur) ni sur une cible aux cours figés (`quality.check_frozen_target`).

    `reingest()` : la même ingestion, forcée. Elle est appelée une fois, et seulement si l'ingestion n'était pas forcée, quand :
    - la cible paraît périmée : elle peut seulement ne pas avoir été retéléchargée depuis longtemps (dernière cotation enregistrée
      ancienne, cache de 7 jours) ;
    - l'instantané en cache n'a pas de verdict « cours figés » (construit avant ce contrôle) : une fois par cible, ensuite le verdict
      est noté sur l'instantané.
    Sans changement de configuration (le hachage reste celui d'avant) ; une reprise ne passe pas ici et rejoue son instantané tel
    quel."""
    stale = stale_target(raw, objective, dq) is not None
    unjudged = _frozen_verdict_missing(raw, objective, dq)
    if (stale or unjudged) and not forced:
        why = (f"last recorded quote {raw.attrs.get(TARGET_LAST_OBS_ATTR)}" if stale
               else "cached snapshot predates the frozen-price check on the target")
        log.info(f"[FRESHNESS] {objective.target_symbol}: {why} -- re-downloading.")
        raw = reingest()
    check_target_fresh(raw, objective, dq)
    error = frozen_target(raw, objective, dq)
    if error is not None:
        raise error
    return raw


def quality_window_start(dq: DataQualityConfig, requested_end: pd.Timestamp) -> pd.Timestamp | None:
    """Début de la fenêtre récente des portes de qualité (ADR 0035) : `window_years` années avant la dernière séance de la cible ;
    `None` quand le champ l'est (tout l'historique, runs d'avant le champ)."""
    if dq.window_years is None:
        return None
    return pd.Timestamp(requested_end) - pd.DateOffset(years=int(dq.window_years))


def trades_weekends(series: pd.Series) -> bool:
    """La série cote-t-elle le week-end (crypto) ? Plus de 5 % de ses observations un samedi ou un dimanche."""
    idx = series.dropna().index
    return bool(len(idx)) and float((idx.dayofweek >= 5).mean()) > 0.05


def ingest_version_tag(dq: DataQualityConfig) -> str:
    """Suffixe de version du cache d'un snapshot : vide pour la version 0 (les snapshots d'avant restent valides pour leurs runs)."""
    return f":iv{int(dq.ingest_version)}" if dq.ingest_version else ""


def is_futures(symbol: str) -> bool:
    return str(symbol).upper().endswith("=F")


def cut_before_non_positive(s: pd.Series) -> tuple[pd.Series, pd.Timestamp | None]:
    """A32 : la série à partir de la séance qui suit son dernier cours négatif ou nul (l'ajustement des dividendes de Yahoo passe sous
    zéro au début de certaines séries) ; renvoie aussi la date de ce dernier cours, None s'il n'y en a pas."""
    bad = s.index[(s <= 0).to_numpy()]
    if not len(bad):
        return s, None
    last = bad.max()
    return s.where(s.index > last), last


def keep_target_days(df: pd.DataFrame, target: pd.Series) -> pd.DataFrame:
    """A39 : seules les séances où la cible a coté (dates de sa propre série) ; une ligne créée par une autre place (jour férié de la
    cible) disparaît après le report, ses valeurs passent à la séance suivante de la cible. Les lignes APRÈS la dernière cotation de la
    cible restent : une cible qui ne cote plus doit être vue comme telle par la porte de fraîcheur (`check_target_fresh`), pas raccourcie."""
    own = pd.DatetimeIndex(target.dropna().index)
    if own.empty:
        return df
    out = df.loc[df.index.isin(own) | (df.index > own.max())]
    out.attrs = dict(df.attrs)
    return out


def quality_window_tag(dq: DataQualityConfig) -> str:
    """Suffixe de la version de cache d'un snapshot brut : un snapshot construit sous une autre fenêtre (ou sans) n'est jamais
    resservi. Vide pour `window_years=None` : les snapshots d'avant le champ restent valides pour les runs d'avant le champ.
    Le « f » final marque la porte adaptative des cours figés (`check_frozen_prices_adaptive`), qui accompagne la fenêtre."""
    return f":qw{int(dq.window_years)}f" if dq.window_years is not None else ""


def _run_extra_quality_checks(df_cols: pd.DataFrame, requested_end: pd.Timestamp,
                               dq: DataQualityConfig, issues: list, *, prefilled: bool,
                               fred_ids: dict[str, str] | None = None,
                               obs_index: dict | None = None,
                               window_start: pd.Timestamp | None = None) -> list[str]:
    """P6.5 checks BEYOND coverage (already handled by `download_universe`/
    `download_fred_universe` themselves, see their `issues` parameter).

    `prefilled`: whether `df_cols` was forward-filled (only the frozen-
    price and aberrant-return gates then apply). `ingest` no longer passes a
    filled frame: yfinance series are checked on their REPORTED closes
    (`download_universe(return_unfilled=True)`) -- on a filled frame a
    holiday bridge reads as frozen prices, which excluded GC=F, ^VIX,
    EURUSD=X and every other future on real data.

    `fred_ids` ({column: FRED id}): FRED columns go through
    `quality.check_fred_series` instead -- the same gates on the series'
    own publication calendar (frequency-aware gap/tail thresholds, no
    frozen-price gate, see its docstring).

    `window_start` (ADR 0035, Yahoo seulement) : les cours figés et les trous de cotation se cherchent depuis cette date ; plus
    ancien, un trou est comblé par le report de la dernière valeur comme les autres. Les rendements aberrants se cherchent toujours
    sur tout l'historique (une valeur fausse reste dans les données d'entraînement), la fin de série précoce sur la fin."""
    to_drop = []
    for col in df_cols.columns:
        s = df_cols[col]
        if fred_ids is not None:
            issue = quality_module.check_fred_series(
                s.rename(col), fred_ids.get(col, col), requested_end,
                max_gap_bdays=dq.max_gap_bdays, max_robust_z=dq.max_robust_z,
                reference_dates=(obs_index or {}).get(col))
            if issue is not None:
                issues.append(issue)
                to_drop.append(col)
            continue
        if window_start is None:
            recent = s
            frozen = (quality_module.check_frozen_prices, {"max_run": dq.max_frozen_run}, recent)
        else:
            recent = s.loc[s.index >= window_start]
            frozen = (quality_module.check_frozen_prices_adaptive,
                      {"max_run": dq.max_frozen_run, "max_long_run": dq.max_gap_bdays}, recent)
        checks = (
            frozen,
            (quality_module.check_aberrant_returns, {"max_robust_z": dq.max_robust_z}, s),
        ) if prefilled else (
            frozen,
            (quality_module.check_aberrant_returns, {"max_robust_z": dq.max_robust_z}, s),
            (quality_module.check_quote_gaps, {"max_gap_bdays": dq.max_gap_bdays}, recent),
            (quality_module.check_stale_tail, {"requested_end": requested_end, "max_gap_bdays": dq.max_gap_bdays}, s),
        )
        issue = None
        for check, kwargs, values in checks:
            issue = check(values, **kwargs)
            if issue is not None:
                break
        if issue is not None:
            issues.append(issue)
            to_drop.append(col)
    return to_drop


def load_snapshot(objective: ObjectiveConfig, universe: UniverseConfig, snapshot_id: str,
                  store: DataStore | None = None) -> pd.DataFrame:
    """Exact replay of an already-ingested snapshot (`patrick resume`): loads
    `snapshot_id` from the local data lake, never the latest snapshot of the
    key and never the network. Raises `FileNotFoundError` if that snapshot
    is not (or no longer) in the store -- silently falling back to `latest`
    would train the resumed run on a different FRED vintage / Yahoo
    revision than the trials already persisted for it."""
    store = store or DataStore()
    df = store.load(objective.raw_cache_key(), snapshot_id=snapshot_id)
    _attach_snapshot_context(df, universe)
    log.info(f"[REPLAY] {objective.raw_cache_key()}: snapshot {snapshot_id} {df.shape}.")
    return df


def ingest(objective: ObjectiveConfig, universe: UniverseConfig,
           store: DataStore | None = None, force: bool = False,
           data_quality: DataQualityConfig | None = None, any_universe: bool = False) -> pd.DataFrame:
    """Un instantané en cache n'est resservi que s'il vient des mêmes séries demandées (`data/requested_series.py`) ; `any_universe=True` lève
    ce contrôle, pour une page qui relit la dernière version sans jamais déclencher un téléchargement parce que l'univers a changé.

    `cache_key` only depends on `target_symbol`, not on `universe.
    vintage_realtime_date`/`objective.disable_session_lag` (correction
    report, C7): an existing cache can therefore mask a change to these two
    toggles. Callers that vary them for the same `target_symbol` (e.g.
    `patrick audit degradation`) MUST pass `force=True`.

    `data_quality` (Phase 6.5, P6.5): `None` -> `DataQualityConfig()` (gates
    active by default, never a silently disabled default)."""
    dq = data_quality if data_quality is not None else DataQualityConfig()
    store = store or DataStore()
    cache_key = objective.raw_cache_key()
    local_cache = LocalCache()
    cached_local = local_cache.load_dataframe(f"{cache_key}_local", max_age_days=30)
    # F01: a cached frame built under another point-in-time rule (or before
    # F01 -- no version recorded: FRED series on their reference dates) is
    # stale whatever its age, never served.
    pit = (f"{publication_lag.PIT_VERSION}:{universe.fred_point_in_time}"
           + session_rule_tag(objective.target_symbol, objective.target_source, objective.session_rule)
           + quality_window_tag(dq) + ingest_version_tag(dq))
    latest = store.latest_entry(cache_key)
    wanted = requested_series.digest(universe, store)
    other_universe = requested_series.differs(latest, wanted)
    if not force and latest is not None and latest.get("pit_version") == pit and other_universe:
        same = requested_series.matching_entry(store.list_snapshots(cache_key), pit, wanted)
        if same is not None:
            latest, other_universe = same, False
        elif any_universe:
            other_universe = False
    if not force and latest is not None and latest.get("pit_version") == pit and not other_universe:
        df = store.load(cache_key, latest["snapshot_id"])
        _attach_snapshot_context(df, universe)
        df.attrs[TARGET_LAST_OBS_ATTR] = _cached_target_last_obs(store, objective)
        if TARGET_FROZEN_ATTR in latest:
            df.attrs[TARGET_FROZEN_ATTR] = latest[TARGET_FROZEN_ATTR]
        log.info(f"[CACHE] {cache_key}: {df.shape} already cached (force=True to refresh).")
        return df
    local_meta = local_cache.read_meta(f"{cache_key}_local") if cached_local is not None else {}
    # Une copie locale d'avant le contrôle ne dit pas de quel univers elle vient : servie, sauf si le magasin sait déjà que l'univers a changé.
    local_ok = wanted in local_meta.get(requested_series.META, []) or (not other_universe and not requested_series.differs(local_meta, wanted))
    if not force and cached_local is not None and local_meta.get("pit_version") == pit and local_ok:
        df = cached_local.copy()
        frozen_meta = {TARGET_FROZEN_ATTR: local_meta[TARGET_FROZEN_ATTR]} if TARGET_FROZEN_ATTR in local_meta else {}
        # Registered in the data lake (content-deduplicated): the run then
        # records a real snapshot_id that `/simulate` and `explain` can
        # reload, never an ad hoc one that exists nowhere on disk.
        # L'empreinte est celle de la copie (aucune si elle ne la connaît pas), jamais celle de la demande.
        marks = {requested_series.META: local_meta[requested_series.META]} if local_meta.get(requested_series.META) else {}
        df = store.save_or_reuse(cache_key, df, meta={"pit_version": pit, **marks, **frozen_meta})
        _attach_snapshot_context(df, universe)
        df.attrs[TARGET_LAST_OBS_ATTR] = _cached_target_last_obs(store, objective)
        df.attrs.update(frozen_meta)
        log.info(f"[CACHE_LOCAL] {cache_key}: {df.shape} reused from local cache (missing rows only).")
        return df
    if not force and latest is not None and latest.get("pit_version") == pit:
        log.info(f"[CACHE] {cache_key}: cached snapshot was built for another list of series -- refetching.")
    elif not force and latest is not None:
        log.info(f"[CACHE] {cache_key}: cached snapshot built without point-in-time alignment "
                 f"({latest.get('pit_version') or 'pre-F01'}) -- refetching.")

    t0 = time.time()
    target_issue = None
    target_repaired = False
    if objective.target_source == "yfinance":
        if force:
            # la cible d'une ingestion forcée ne sort jamais du cache de 7 jours (voir `yfinance_source.request_fresh`)
            yfinance_source.request_fresh(objective.target_symbol, universe.start_date)
        target = yfinance_source.download_target(objective.target_symbol, universe.start_date)
        target, target_repaired = _restore_truncated_target(store, cache_key, pit, objective, universe, target, dq, just_served=force)
        if dq.ingest_version >= 1 and not is_futures(objective.target_symbol):
            target, last_bad = cut_before_non_positive(target)
            if last_bad is not None:
                target = target.dropna()
                target_issue = quality_module.QualityIssue(objective.target_symbol, "prix_non_positif",
                                            f"cible : historique coupé après le cours négatif ou nul du {last_bad.date()}")
    else:
        target = None
        if universe.fred_point_in_time == "alfred" and os.environ.get(fred_source.FRED_API_KEY_ENV):
            # ALFRED par défaut (`data/alfred.py`) : la cible aussi est la première publication de chaque observation,
            # sur sa date de sortie réelle (NFCI révisé après coup : le label ne voit plus les révisions).
            from patrick.data import alfred

            result = alfred.alfred_series(objective.target_symbol, universe.start_date, name=objective.target_symbol)
            target = result.series if not result.series.empty else None
            if target is not None:
                log.info(f"  [ALFRED] target {objective.target_symbol}: {result.mode} "
                         f"({result.info['n_alfred']} first releases, {result.info['n_backfilled']} dated by the lag table).")
        if target is None:
            target = fred_source.download_series(objective.target_symbol, objective.target_symbol,
                                                   universe.start_date)
            if target is None:
                raise RuntimeError(f"Could not fetch FRED target '{objective.target_symbol}'.")
            # F01: a FRED target is placed on its publication dates too -- the
            # label then predicts the next PUBLISHED values, the only thing
            # observable at each decision date.
            if universe.fred_point_in_time != "reference_date":
                target = publication_lag.to_availability_index(target, objective.target_symbol)

    suspects: dict[str, list[dict]] = {}                       # barres aberrantes à valider à la main (`data/quarantine.py`), jamais écartées ici
    if objective.target_source == "yfinance":
        for days in quarantine.rejected_days(store, {objective.target_symbol: target}).values():
            target = target.drop(days)
        if dq.enabled:
            suspects[objective.target_symbol] = quarantine.find(target, dq.max_robust_z)

    df = target.to_frame()
    store.record_series_observations({objective.target_symbol: _last_date(target)},
                                     source=objective.target_source)
    issues: list = [target_issue] if target_issue is not None else []
    n_requested = len(universe.yf_tickers) + len(universe.fred_series)
    requested_end = pd.Timestamp(df.index.max()) if len(df) else pd.Timestamp.today()

    repaired: dict[str, pd.Series] = {}
    if universe.yf_tickers:
        partial: dict = {}
        window_start = quality_window_start(dq, requested_end)
        yf_df, yf_reported = yfinance_source.download_universe(
            universe.yf_tickers, universe.start_date, universe.yf_coverage, t0=t0,
            issues=issues if dq.enabled else None, return_unfilled=True, rejected=partial, window_start=window_start)
        reverse = {yfinance_source.clean_symbol(t): t for t in universe.yf_tickers}
        # Séries que le fournisseur ne sert plus (ou plus en entier) : relevées AVANT les portes de qualité, qui écartent pour une
        # autre raison (contenu de la série) et dont les exclusions ne sont jamais reprises.
        lost = {c: t for c, t in reverse.items() if c not in yf_df.columns and c != target.name}
        _follow_served_bars(store, yf_df, yf_reported, partial, reverse)
        store.record_series_observations(
            {reverse.get(c, c): _last_date(yf_reported[c]) for c in yf_reported.columns}, source="yfinance")
        for symbol, days in quarantine.rejected_days(store, {reverse.get(c, c): yf_reported[c] for c in yf_reported.columns}).items():
            col = yfinance_source.clean_symbol(symbol)
            yf_reported[col] = yf_reported[col].mask(yf_reported.index.isin(days))
            yf_df[col] = yf_df[col].mask(yf_df.index.isin(days)).ffill()
        if dq.ingest_version >= 1:
            for col in list(yf_df.columns):
                if is_futures(reverse.get(col, col)):
                    continue
                yf_df[col], last_bad = cut_before_non_positive(yf_df[col])
                if last_bad is not None:
                    if col in yf_reported.columns:           # les portes de qualité lisent les cours rapportés : coupés de même
                        yf_reported[col] = yf_reported[col].where(yf_reported.index > last_bad)
                    issues.append(quality_module.QualityIssue(reverse.get(col, col), "prix_non_positif",
                                               f"historique coupé après le cours négatif ou nul du {last_bad.date()}"))
        yf_df = _apply_session_lag(yf_df, universe.yf_tickers, objective)
        if dq.enabled and len(yf_df.columns):
            # Gates on the closes as REPORTED, never on the forward-filled
            # frame: a filled holiday bridge reads as "frozen prices" (see
            # `download_universe(return_unfilled=True)`), and real quoting
            # gaps are only visible before the fill.
            to_drop = _run_extra_quality_checks(yf_reported, requested_end, dq, issues, prefilled=False,
                                                window_start=window_start)
            for issue in issues:
                if issue.reason == "rendement_aberrant" and issue.series in to_drop:
                    suspects[reverse.get(issue.series, issue.series)] = quarantine.find(yf_reported[issue.series], dq.max_robust_z)
            yf_df = yf_df.drop(columns=[c for c in to_drop if c in yf_df.columns])
        if lost:
            repaired = _restore_lost_series(store, cache_key, pit, lost, partial, objective, requested_end,
                                            yf_df.index if len(yf_df) else df.index, issues)
            for series in repaired.values():
                yf_df = yf_df.join(series, how="outer")
        df = df.join(yf_df, how="outer")

    if universe.fred_series:
        use_alfred = universe.fred_point_in_time == "alfred"
        fred_df = fred_source.download_fred_universe(
            universe.fred_series, universe.start_date, realtime_date=universe.vintage_realtime_date,
            issues=issues if dq.enabled else None, first_release=use_alfred)
        already_pit = bool(fred_df.attrs.get("point_in_time"))
        if not already_pit:
            store.record_series_observations(
                {universe.fred_series.get(c, c): _last_date(fred_df[c]) for c in fred_df.columns}, source="fred")
        elif fred_df.attrs.get("last_obs"):
            # ALFRED : les lignes sont datées par la publication ; la fraîcheur se lit sur la dernière OBSERVATION.
            store.record_series_observations(
                {universe.fred_series.get(c, c): pd.Timestamp(d) for c, d in fred_df.attrs["last_obs"].items() if d},
                source="fred")
        if use_alfred and not already_pit:
            log.warning("  [WARN] fred_point_in_time='alfred' requires FRED_API_KEY: falling back to the "
                        "publication-lag table (data/publication_lag.py).")
        if dq.enabled and len(fred_df.columns):
            # FRED series not pre-filled at this stage: all 4 checks apply.
            to_drop = _run_extra_quality_checks(fred_df, requested_end, dq, issues, prefilled=False,
                                                fred_ids=universe.fred_series, obs_index=fred_df.attrs.get("obs_index"))
            fred_df = fred_df.drop(columns=to_drop)
        if len(fred_df):
            # F01: every observation enters on its availability date, series
            # by series (see `publication_lag.align_to_calendar` for why not
            # one `reindex(method="ffill")` on the concatenated frame).
            fred_df = publication_lag.align_fred_frame(
                fred_df, universe.fred_series, df.index,
                already_point_in_time=already_pit or universe.fred_point_in_time == "reference_date")
            df = pd.concat([df, fred_df], axis=1)

    if universe.user_series:
        df = pd.concat([df, user_series.columns(store, universe.user_series, df.index)], axis=1)

    try:
        quarantine.report(store, suspects)
    except (OSError, TimeoutError) as exc:                     # une liste à relire, jamais une cause d'échec
        log.info(f"  [QUARANTINE] not recorded ({type(exc).__name__}).")

    if dq.enabled and n_requested > 0:
        exclusion_frac = len(issues) / n_requested
        if issues:
            log.info(f"  [QUALITY] {len(issues)}/{n_requested} series excluded from the universe "
                     f"({exclusion_frac:.0%}):")
            for i in issues:
                log.info(f"    - {i.series}: {i.reason} -- {i.detail}")

    # Patrick's local business rule: no longer requiring a rejection threshold on
    # the percentage of excluded universe. The only real condition to start is
    # having sufficiently old historical data, without blocking a run over a
    # slightly degraded but still usable ticker list.
    #
    # CHANTIER (feature/equity-asset-class, suite): the threshold itself used
    # to be a hardcoded 20 years, with zero test coverage of this branch
    # (confirmed by grep, see the chantier's investigation report) --
    # `dq.min_history_years` (config.schema.DataQualityConfig, default
    # `D.DEFAULT_MIN_HISTORY_YEARS`) makes it a parameter instead, set by the
    # web form/CLI/YAML per run, the effective value cited in the message.
    earliest = df.index.min() if len(df) else pd.Timestamp.today()
    min_history = pd.Timestamp.today() - pd.Timedelta(days=dq.min_history_years * 365.25)
    if earliest > min_history:
        raise RuntimeError(
            f"[QUALITY] Insufficient history: data must go back at least {dq.min_history_years} years "
            f"(earliest observation {earliest.date()} > {min_history.date()})."
        )

    if dq.window_years is not None and not trades_weekends(target):
        # ADR 0035 : une série qui cote le week-end (BTC, ETH, que la fenêtre récente garde désormais dans l'univers) ajoutait à une
        # cible cotée en semaine des lignes de samedi et dimanche où celle-ci est reportée (cours figé, label « plat ») : 1 136 lignes sur
        # un snapshot de ^GSPC qui gardait BTC. Les runs d'avant le champ gardent leurs lignes (leurs modèles ont été entraînés ainsi).
        df = df.loc[df.index.dayofweek < 5]
    df = df.sort_index().ffill().dropna(subset=[target.name])
    if dq.ingest_version >= 1 and objective.target_source == "yfinance":
        df = keep_target_days(df, target)
    log.info(f"[INGEST] {df.shape} ({time.time()-t0:.1f}s) | cible={target.name}")
    verdict = _target_frozen_verdict(target, objective, dq, requested_end)
    frozen_meta = {TARGET_FROZEN_ATTR: verdict} if verdict is not None else {}
    if verdict is not None and verdict["issue"] is not None:
        log.info(f"  [QUALITY] target {objective.target_symbol}: prix_figes -- {verdict['issue']['detail']}")
    meta = {"pit_version": pit, requested_series.META: [requested_series.remember(store, universe)], **frozen_meta}
    df = store.save_or_reuse(cache_key, df, meta=meta)
    local_cache.save_dataframe(f"{cache_key}_local", df, max_age_days=30, extra_meta=meta)
    _attach_snapshot_context(df, universe, quality_issues=issues if dq.enabled else None)
    df.attrs["history_repaired"] = sorted(repaired)
    df.attrs[TARGET_REPAIRED_ATTR] = target_repaired
    df.attrs[TARGET_LAST_OBS_ATTR] = _last_date(target)
    if objective.target_source == "yfinance":
        df.attrs[TARGET_DAYS_ATTR] = [str(d.date()) for d in target.dropna().index[-TARGET_DAYS_KEPT:]]
    df.attrs.update(frozen_meta)
    return df
