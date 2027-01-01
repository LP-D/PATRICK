"""Configuration schema for a run (loaded from a YAML) — pydantic for
validation + defaults, not for performance: a run loads its config only once.
"""
from __future__ import annotations

import json
import pathlib
from typing import Annotated, Literal

from pydantic import BaseModel, Field, model_serializer, model_validator

from patrick.config import defaults as D
from patrick.config.target_label import run_label


class AlignmentSpec(BaseModel):
    """Décalages temporels décidés pour UN run (`data/alignment.py`) et rejoués à l'identique par la prédiction live,
    l'explication et la reprise. `version == 0` (défaut, et valeur de tous les runs antérieurs) : aucun décalage ajouté,
    donc un ancien modèle reçoit exactement les entrées de son entraînement."""
    version: int = 0
    column_lags: dict[str, int] = Field(default_factory=dict)   # colonne -> nombre de barres de retard
    dropped: list[str] = Field(default_factory=list)            # colonnes retirées (fuite non corrigeable par un retard)
    drop_future: bool = False   # retire les lignes datées après aujourd'hui (une cible FRED publiée en différé en crée)
    reasons: dict[str, str] = Field(default_factory=dict)       # colonne -> motif lisible


class ObjectiveConfig(BaseModel):
    """The asset/indicator to predict and the target definition."""
    target_symbol: str
    target_source: Literal["yfinance", "fred"] = "yfinance"
    horizons: list[int] = Field(default_factory=lambda: list(D.DEFAULT_HORIZONS))
    flat_thr: float = D.DEFAULT_FLAT_THR
    regimes: list[str] = Field(default_factory=lambda: list(D.DEFAULT_REGIMES))
    # Correction report, C7 -- Phase 0.4 (per-asset-class as-of alignment,
    # `data/ingest.py::_apply_session_lag`) used to be unconditional, with no
    # toggle: added ONLY so that `patrick audit degradation` can selectively
    # disable it and measure its impact. False (default) = unchanged production
    # behavior (fix always applied) for every existing run.
    disable_session_lag: bool = False
    # Règle d'alignement des séances (`data/session_calendar.py::CURRENT_SESSION_RULE`, ADR 0007). 1 = règle d'origine, valeur
    # de tout run enregistré avant le champ (le live, l'explication et la reprise rejouent donc ses entrées d'origine) ;
    # 2 = barres de change au début de journée ; 3 = 2 + volatilités haut/bas de la cible retardées d'une barre. Un run neuf reçoit la règle courante dans `run_pipeline`.
    session_rule: int = 1
    # Garde anti-fuite (`data/alignment.py`) : décale les séries de marché dont la date recouvre déjà la fenêtre du label
    # (cible FRED publiée avec retard, séries cotées dans un autre fuseau). `False` = comportement antérieur, réservé aux
    # audits de dégradation. La décision prise est écrite dans `alignment` pour que le run reste reproductible.
    leak_guard: bool = True
    alignment: AlignmentSpec = Field(default_factory=AlignmentSpec)
    # Cible alpha (docs/superpowers/specs/2026-10-06-cible-alpha-beta-point-in-time-design.md) : "raw" = rendement
    # brut de la cible (défaut, comportement historique); "alpha" = rendement excédentaire `actif - β * benchmark`.
    # `benchmark` vide = déterminé automatiquement (features/benchmark.py), sinon choix manuel; le validateur de
    # `RunConfig` y écrit le benchmark retenu et sa provenance pour que le run reste reproductible.
    target_kind: Literal["raw", "alpha"] = "raw"
    benchmark: str | None = None
    benchmark_source: Literal["auto", "manual"] | None = None
    # Objectif du modèle (2026-11-24) : "direction" = la classe du rendement à l'horizon (4 classes, comportement historique) ;
    # "value" = la VALEUR exacte de ce rendement (régression, `models/value.py`), dont le modèle déduit aussi les probabilités des 4
    # classes par la distribution de ses erreurs hors échantillon : tout l'aval (prédictions, baselines, Diebold-Mariano, duels, live)
    # reste commun, et le run a ses propres champions (étiquette `symbole__val`, `config/target_label.py`).
    task: Literal["direction", "value"] = "direction"

    def run_label(self) -> str:
        """Étiquette de cible de ce run en base (`run.target`) : le symbole, ou `symbole__alpha_benchmark`, suivi de `__val` pour
        un modèle de valeur exacte (voir `config/target_label.py`)."""
        return run_label(self.target_symbol, self.target_kind, self.benchmark, self.task)

    def raw_cache_key(self) -> str:
        """Clé du snapshot de données de ce run dans le data lake. Une cible alpha a la sienne : le snapshot brut
        `raw_<cible>` ne contient pas le benchmark, et lui servir ce cache donnerait un run sans benchmark. L'objectif
        (direction ou valeur exacte) n'y entre pas : mêmes données."""
        return f"raw_{run_label(self.target_symbol, self.target_kind, self.benchmark)}"


class UniverseConfig(BaseModel):
    """The pool of tickers/series that features are derived from (not the target)."""
    yf_tickers: list[str] = Field(default_factory=list)
    fred_series: dict[str, str] = Field(default_factory=dict)
    start_date: str = "2000-01-01"
    yf_coverage: float = 0.85
    # Correction report, C7 -- Phase 0.5 (ALFRED vintages, `data/sources/
    # fred_source.py`) existed as a capability but was called nowhere in
    # `ingest()`: added here so the config can trigger it, and so that
    # `patrick audit degradation` can measure its impact. None (default) =
    # unchanged production behavior (no vintage, series "as revised today").
    # Accepted limitation: a SINGLE global vintage date for the entire history
    # (not one vintage per walk-forward fold) -- protects against revisions
    # that happened AFTER this date, not against the revision look-ahead
    # specific to each fold cut. Documented, not resolved here (out of scope
    # for C7: measure the impact of existing fixes, not build a finer new one).
    vintage_realtime_date: str | None = None
    # F01 -- how FRED observations are placed in time (`data/ingest.py`):
    # "alfred" (`data/alfred.py`) uses the ALFRED first releases indexed on their true
    # publication date, where ALFRED archives them (needs FRED_API_KEY, falls back to
    # "publication_lag" with a warning). It is the default of every NEW run (web form,
    # YAML, `D.DEFAULT_FRED_POINT_IN_TIME`); the schema default stays "publication_lag" so
    # that a config stored before 2026-10-10 -- which has no such key, or an explicit
    # "publication_lag" -- is reloaded by predict/explain/resume with the alignment it was
    # trained with;
    # "publication_lag" re-indexes every observation on its estimated release date
    # (`data/publication_lag.py`, the series as revised today);
    # "reference_date" is the pre-F01, LEAKY behavior, kept only so that
    # `patrick audit degradation` can measure what F01 changes.
    fred_point_in_time: Literal["publication_lag", "alfred", "reference_date"] = "publication_lag"
    # Candidate-universe reduction (`selection/universe_reduction.py`):
    # hierarchical clustering on 1-|corr| of returns, one representative per
    # cluster, decided INSIDE each fold from its training bars only (walk-
    # forward fold, holdout, CPCV combination, final model). None (default)
    # = no reduction -- never a silent filter; values below
    # `AGGRESSIVE_CORR_THRESHOLD` are accepted but warned about.
    reduction_corr_threshold: float | None = Field(default=None, gt=0.0, le=1.0)
    reduction_lookback: int = Field(default=252, ge=20)
    # IM18 : fichiers importés sur /donnees, `{clé user_<nom>: délai de publication en jours ouvrés}` (`data/user_series.py`). Le délai n'a pas
    # de valeur par défaut et vaut au moins 1 jour : une valeur datée du jour J n'est jamais lue par une décision prise le jour J.
    # Vide (tout run d'avant le champ) : hors du hachage (`pipeline/identity.py`).
    user_series: dict[Annotated[str, Field(pattern=r"^user_[a-z0-9_]+$")], Annotated[int, Field(ge=1, le=400)]] = Field(default_factory=dict)


class DataQualityConfig(BaseModel):
    """Phase 6.5 (P6.5) -- data quality gates at ingestion
    (`data/quality.py`). `enabled=False` restores pre-P6.5 behavior (no
    exclusion beyond the coverage filter already in place) -- never the
    default: an inactive quality gate that doesn't say so would be exactly
    the same class of defect as the silent FRED fallback already fixed (see
    cross-cutting constraint, phase-6 correction report)."""
    enabled: bool = True
    max_frozen_run: int = D.DEFAULT_QUALITY_MAX_FROZEN_RUN
    max_gap_bdays: int = D.DEFAULT_QUALITY_MAX_GAP_BDAYS
    max_robust_z: float = D.DEFAULT_QUALITY_MAX_ROBUST_Z
    max_universe_exclusion_frac: float = D.DEFAULT_QUALITY_MAX_UNIVERSE_EXCLUSION_FRAC
    # CHANTIER (feature/equity-asset-class, suite) -- anciennete minimale
    # d'historique (annees) exigee a l'ingestion (`data/ingest.py`), remplace
    # le 20 fige en dur. Validee sur la valeur SOUMISE uniquement
    # (`webapp/forms.py::_parse... ` / `cli.py --min-history-years`), jamais
    # ici (pas de bounds pydantic, meme convention que le reste de RunConfig).
    min_history_years: int = D.DEFAULT_MIN_HISTORY_YEARS
    # ADR 0035 : années récentes (avant la dernière séance de la cible) sur lesquelles se mesurent la couverture d'une série Yahoo
    # (`UniverseConfig.yf_coverage`) et ses trous de cotation / cours figés. `None` = tout l'historique depuis `start_date` : le
    # comportement de tout run d'avant le champ, relu tel quel (hors du hachage tant qu'il est `None`, `pipeline/identity.py`).
    # Le formulaire met `D.DEFAULT_QUALITY_WINDOW_YEARS` pour tout nouveau run.
    window_years: int | None = None
    # Version de l'ingestion (`D.CURRENT_INGEST_VERSION`), 0 pour tout run d'avant le champ (hors du hachage tant qu'elle vaut 0) :
    # - A39 (200 idées) : l'univers est joint à la cible par une jointure externe puis reporté (`ffill`) ; un jour où seule une autre place
    #   cote (4 juillet, Thanksgiving pour ^GSPC ; 1er mai, lundi de Pâques, 26 décembre pour le CAC 40) ajoutait une ligne où la cible a
    #   son cours de la veille (label « plat » à tort la veille). Version 1 : seules les séances de la cible restent (cible Yahoo) ;
    # - A32 : les cours ajustés de Yahoo sont négatifs au début de certaines séries (AF.PA 2004-2005, 000660.KS 2000-2002 : la
    #   correction des dividendes passe sous zéro). Version 1 : une série cotée (hors contrats à terme `=F`, dont le cours peut être
    #   négatif) commence après son dernier cours négatif ou nul ; la cible aussi.
    ingest_version: int = 0


class TechnicalLookbacksConfig(BaseModel):
    """Phase 3 (feature/hyperparams-lookbacks): rolling-window lookbacks for
    `features/technical.py`, previously fixed function-default parameters
    never threaded through `RunConfig` (`feature/hyperparams-ui` exposed
    n_trials/top_k/cv_splits/algos/optuna_bounds but explicitly left this
    out). Defaults are IDENTICAL to the historical hardcoded values -- an
    unmodified run keeps computing exactly the same technical features as
    before this field existed.

    Like the rest of `RunConfig` (no bounds/validators enforced by pydantic
    here, per the module docstring), range validation happens in
    `webapp/forms.py::_parse_technical_lookbacks` before this ever reaches
    `model_validate` from the web form, AND defensively again in
    `pipeline/engine.py::_sanitize_lookback_windows` right before
    `features/technical.py` is called -- the second guard also protects a
    hand-edited YAML/CLI run, which never goes through the web form. Both
    exist because a window<=0 is not merely "wasteful" here: `returns()`
    silently computes a look-ahead (future-leaking) value for a NEGATIVE
    window (pandas `Series.pct_change(periods=negative)` never raises), and
    `ohlc_vol_windows` values below 2 raise `ZeroDivisionError` inside
    `yang_zhang_vol` (`(window - 1)` in its denominator) -- see
    `tests/features/test_technical_lookbacks.py` for both measured behaviors."""
    returns_windows: list[int] = Field(default_factory=lambda: list(D.DEFAULT_RETURNS_WINDOWS))
    zscore_windows: list[int] = Field(default_factory=lambda: list(D.DEFAULT_ZSCORE_WINDOWS))
    ma_ratio_windows: list[int] = Field(default_factory=lambda: list(D.DEFAULT_MA_RATIO_WINDOWS))
    rolling_vol_windows: list[int] = Field(default_factory=lambda: list(D.DEFAULT_ROLLING_VOL_WINDOWS))
    ohlc_vol_windows: list[int] = Field(default_factory=lambda: list(D.DEFAULT_OHLC_VOL_WINDOWS))


class FeaturesConfig(BaseModel):
    """Which feature families to build (all reused from the VIX project)."""
    families: list[str] = Field(default_factory=lambda: list(D.DEFAULT_FEATURE_FAMILIES))
    vol_models: list[str] = Field(default_factory=lambda: list(D.DEFAULT_VOL_MODELS))
    interact_top_base: int = 40
    interact_top_pairs: int = 20
    interact_final_n: int = 30
    pool_prefilter: int = D.DEFAULT_POOL_PREFILTER
    # Phase 2 (feature/guida-features-full) -- master switch for the Guida
    # factor taxonomy: the 14-lookback grid (`config.defaults.GUIDA_LOOKBACKS`)
    # applied to technical/spike/macro, plus the three "estimated" families
    # (carry, cross-sectional momentum, idiosyncratic volatility -- see
    # `features/guida.py`). False (default): exactly the pre-existing feature
    # pool, unchanged -- this is a research toggle (scan-cost impact measured,
    # not yet judged for a default-on switch), never flipped on here.
    enable_guida_features: bool = D.DEFAULT_ENABLE_GUIDA_FEATURES
    # CHANTIER (feature/equity-asset-class) -- master switch for equity
    # fundamentals features (`features/equity_fundamentals.py`,
    # `data/sources/fundamentals_source.py`): fiscalDateEnding + value,
    # reindexed onto the daily pool. False (default): exactly the
    # pre-existing feature pool, unchanged -- same "off by default research
    # toggle" convention as `enable_guida_features` above. Only has an
    # effect when the run's target is an equity symbol
    # (`config.equity_universe.EQUITY_UNIVERSE`); a no-op otherwise.
    enable_fundamentals_features: bool = D.DEFAULT_ENABLE_FUNDAMENTALS_FEATURES
    # Equity market-context features (`features/equity_context.py`): relative return, beta, correlation and idiosyncratic volatility
    # against the stock's home index and, for European stocks, a euro-area composite. A no-op for a target that is not a stock.
    # The schema default is False so that a run stored before this field is replayed (predict/explain/resume) with exactly the
    # columns it was trained on; every NEW run (web form, launch batches) sets it to `D.DEFAULT_ENABLE_EQUITY_CONTEXT_FEATURES`.
    enable_equity_context_features: bool = False
    # A4 (2026-11-25) : variables texte point-in-time (`features/text_features.py`) -- sentiment des nouvelles rattachées à la cible et ton
    # des banques centrales, agrégés par séance sans information postérieure. Refusé tant que l'historique de nouvelles est trop court
    # (`text/readiness.py` : 250 séances, 60 jours avec nouvelles). Faux par défaut et hors du hachage tant qu'il est faux : aucun run
    # existant ne change d'identité.
    enable_text_features: bool = False
    # ADR 0035 (2026-12-04) : contexte d'une cible crypto (`features/crypto_context.py` : Bitcoin, Ether, Nasdaq), tension de marché
    # croisée (`features/cross_market.py` : structure du VIX, prime de variance, écart de crédit) et calendrier (`features/calendar.py`).
    # Faux dans le schéma et hors du hachage comme de la clé du cache de variables tant qu'ils sont faux (le contexte crypto aussi pour
    # une cible hors classe crypto) : un run existant se rejoue à l'identique. Tout run NEUF du formulaire les active (`config/defaults.py`).
    enable_crypto_context_features: bool = False
    enable_cross_market_features: bool = False
    enable_calendar_features: bool = False
    # I29 (200 idées, 2026-12-11) : rang de la cible parmi ses pairs de l'univers (`features/cross_section.py`) ; sur option, hors hachage.
    enable_cross_sectional_features: bool = False
    # I31 (200 idées, 2026-12-11) : positionnement des spéculateurs (CFTC COT, `features/cot.py`) ; sur option, hors hachage.
    enable_cot_features: bool = False
    # I30 (200 idées, 2026-12-11) : surprises macro américaines (`features/macro_surprise.py`) ; sur option, hors hachage.
    enable_macro_surprise_features: bool = False
    technical_lookbacks: TechnicalLookbacksConfig = Field(default_factory=TechnicalLookbacksConfig)


class ValidationConfig(BaseModel):
    # Phase 6.1 (P6.1) -- CPCV as an ALTERNATIVE to walk-forward, never a
    # replacement: "walkforward" remains the default, unchanged behavior for
    # every existing run. See patrick/validation/cpcv.py for the computed
    # justification of the default n_groups/k_test_groups (makes PBO
    # satisfiable per guard C5, MIN_BLOCKS=6).
    scheme: Literal["walkforward", "cpcv"] = "walkforward"
    n_groups: int = D.DEFAULT_CPCV_N_GROUPS
    k_test_groups: int = D.DEFAULT_CPCV_K_TEST_GROUPS
    n_wf_folds: int = Field(default=D.DEFAULT_N_WF_FOLDS, ge=1)
    min_train_frac: float = D.DEFAULT_MIN_TRAIN_FRAC
    purge: bool = D.DEFAULT_PURGE_ENABLED
    embargo_enabled: bool = D.DEFAULT_EMBARGO_ENABLED
    embargo_bars: int | None = D.DEFAULT_EMBARGO_BARS
    min_train_rows: int = 100
    # Version de la méthode d'évaluation (ADR 0008). 1 = méthode d'origine, valeur de tout run enregistré avant le champ (le live,
    # l'explication, la reprise et le duel de champions lui rejouent donc ses définitions). 2 = test de Diebold-Mariano sur la
    # DIRECTION, SHAP classé sur les lignes les plus RÉCENTES, régimes par volatilité réalisée, jours plats retirés de
    # l'entraînement mais gardés dans l'évaluation. Un run neuf reçoit la version courante dans `run_pipeline`.
    method_version: int = 1
    # Rendement EXACTEMENT nul à l'horizon (cours figé : source en panne, dernière valeur recopiée) : le réel ne le juge pas
    # (`live/predict._realised_outcome`) ; avec `drop_stale_returns`, l'évaluation non plus (même population que le réel, ADR 0008).
    # Faux pour tout run enregistré avant le champ (relu tel quel, hachage inchangé) ; vrai pour un run neuf (`run_pipeline`).
    drop_stale_returns: bool = False
    # ADR 0045, décision 4 (2026-12-18) : frontière du holdout fermée. L'entraînement du holdout perd les h lignes dont l'étiquette
    # atteint le holdout (purge, `engine._evaluate_holdout`), et le dernier pli de test s'arrête h lignes avant lui
    # (`engine._FoldContext`). Faux pour tout run enregistré avant le champ (relu tel quel, hachage inchangé) ; vrai pour un run
    # neuf (`run_pipeline`).
    holdout_boundary_purge: bool = False
    # CPCV : seuils de classe et régimes ajustés sur l'entraînement de CHAQUE combinaison (complément purgé de ses groupes de test),
    # au lieu du seul groupe 0, groupe de test de 6 combinaisons sur 21 (ADR 0004, approximation documentée jusqu'au 24/11).
    # Faux pour tout run enregistré (relu tel quel, hors hachage), vrai pour un run neuf.
    cpcv_thresholds_per_combo: bool = False
    # Classes de la cible : le signe du rendement donne la direction, les bornes seulement la force (`features/target.classify_return`).
    # Faux pour tout run enregistré (relu tel quel, hors hachage), vrai pour un run neuf.
    sign_first_classes: bool = False
    # CPCV : largeur de la purge de l'entraînement APRÈS un groupe de test. `None` = l'horizon (règle de tout run enregistré, relu tel
    # quel, hors hachage) ; un run neuf prend la plus longue fenêtre de variables (`validation.cpcv.CPCV_FEATURE_LOOKBACK_BARS`).
    cpcv_post_test_purge_bars: int | None = Field(default=None, ge=0)
    # Décimales des mesures (A11 des 200 idées, 2026-12-08) : 4 pour tout run enregistré (relu tel quel, hors hachage) ; aucun arrondi
    # (`None`) pour un run neuf -- l'arrondi à 4 décimales créait des ex-aequo artificiels (classement, règle 1-SE, PBO).
    metric_digits: int | None = Field(default=4, ge=0)
    # Régimes CALM / NORMAL / STRESS (I21 des 200 idées, 2026-12-11) : « terciles » (tout run, hors hachage) ou « hmm », l'état le plus
    # probable d'un modèle de Markov caché à 3 états, FILTRÉ (causal), ajusté sur l'entraînement. Sur option ([S] : à mesurer).
    regime_method: Literal["terciles", "hmm"] = "terciles"
    # Étiquette (I8 des 200 idées, 2026-12-11) : « horizon » (rendement à h séances, tout run, hors hachage) ou « triple_barrier »
    # (première barrière touchée, ramenée aux 4 classes : `features/target.py::apply_triple_barrier`). Cible brute seulement.
    label_method: Literal["horizon", "triple_barrier"] = "horizon"
    # Correction report, D3: fold-size guard that already existed (verified,
    # not added) -- `_FoldContext.prepare`/`_evaluate_holdout` exclude (now
    # with an explicit warning, see `pipeline/engine.py`) any fold below this
    # threshold rather than computing metrics on too few rows. 20 kept
    # (already the value in place): the target has 4 classes
    # (DOWN_FORT/DOWN_FAIBLE/UP_FAIBLE/UP_FORT), roughly balanced by
    # construction (quartile thresholds fitted on train) -- the usual rule of
    # at least ~5 observations per category so that a per-class MCC/F1/AUC
    # one-vs-rest isn't degenerate (zero count in a class) gives 5 x 4 = 20,
    # exactly the value already in place.
    min_test_rows: int = 20
    holdout_months: int = Field(
        default=D.DEFAULT_HOLDOUT_MONTHS,
        ge=12,
        le=24,
        description="Holdout terminal window (months). Valid range: 12-24, default 15."
    )
    # Phase X5 -- Diebold-Mariano baseline selection per asset class of the
    # TARGET (`data/session_calendar.py::classify_asset_class`), rather than a
    # single "best on this fold" baseline across all classes. Each target
    # receives two DM comparisons: the best one (highest F1_dir on this fold)
    # among the candidates listed here for its class, AND class-agnostic
    # persistence (fixed common reference, never configurable here -- see
    # `pipeline/engine.py::_evaluate_diebold_mariano`) to compare classes on
    # an equal footing. Exposed in YAML (not hardcoded) to allow tuning
    # without code changes -- default values matching the per-class
    # literature (see block X report, consolidation session).
    baseline_by_asset_class: dict[str, list[str]] = Field(
        default_factory=lambda: dict(D.DEFAULT_BASELINE_BY_ASSET_CLASS)
    )
    # CHANTIER A (feature/regime-detection-hmm) -- HMM volatility regime
    # detection (features/regime_detection.py::detect_regime). Off by
    # default, same stance as purge/calibration/stacking. threshold_mode
    # ("quantile" derives cutoffs from the train-only distribution of
    # P(highest-variance state); "fixed" uses threshold_values verbatim as
    # absolute probability cutoffs) and threshold_values are exposed here
    # rather than hardcoded, same pattern as dm_alpha/fdr_alpha on the web
    # routes.
    regime_detection_enabled: bool = D.DEFAULT_REGIME_DETECTION_ENABLED
    regime_threshold_mode: Literal["quantile", "fixed"] = D.DEFAULT_REGIME_THRESHOLD_MODE
    regime_threshold_values: tuple[float, float] = D.DEFAULT_REGIME_THRESHOLD_VALUES


class SelectionConfig(BaseModel):
    method: Literal["shap", "rfe", "lasso", "mda_cluster", "knockoff"] = D.DEFAULT_SELECTION_METHOD
    n_features_grid: list[int] = Field(default_factory=lambda: list(D.DEFAULT_N_FEATURES_GRID))
    shap_sample: int = D.DEFAULT_SHAP_SAMPLE
    # exhaustive: every candidate on every fold. staged: whole grid on the FIRST fold, then the finalists on the
    # later folds. total_window: every candidate fitted ONCE and scored on the whole out-of-sample window (split
    # 'valid', fold 0), then only the finalists on the walk-forward folds.
    screening_mode: Literal["exhaustive", "staged", "total_window"] = "exhaustive"
    screening_finalists_per_group: int = Field(default=8, ge=1, le=100)
    # Phase 6.3 (P6.3) -- selection stability across folds (Jaccard +
    # selection frequency, `selection/stability.py`). True (default): never a
    # silently disabled default (cross-cutting constraint, phase 6).
    track_stability: bool = True
    # Parsimony rule: among the configurations within one standard error (over the folds) of the best mean, keep the
    # simplest (fewest features). On by default since 2026-10-20: the plain maximum over hundreds of near-equal candidates
    # is noise. A config that turns it off keeps the pre-field hash (`engine._config_hash`).
    one_se_rule: bool = True
    # Critère qui CLASSE les candidats (examen, réglage, choix final) : `AUC_dir` (défaut depuis le 2026-10-31) ou `F1_dir` (le critère
    # d'avant). Le F1 dépend de la décision (classe la plus probable parmi 4 puis direction) et d'un seuil ; sur 130 runs à 36 essais
    # comparés le classement par F1 en validation croisée prédit à peine le holdout (corrélation de rang +0,11) contre +0,37 pour l'AUC
    # de direction (`validation/direction.py`). Walk-forward seulement : le schéma CPCV agrège des F1 par chemin et garde `F1_dir`. Un
    # run enregistré avant le champ est relu avec `F1_dir` (`RunConfig.from_stored_json`) et son hachage ne change pas.
    # Objectif « valeur exacte » : `IC` (corrélation de rang entre rendement prédit et réalisé, défaut) ou `R2_oos` (part de l'erreur
    # quadratique gagnée sur la prévision « rendement nul ») ; un critère de direction y est remplacé par `IC` (`engine._criterion`).
    criterion: Literal["F1_dir", "AUC_dir", "IC", "R2_oos"] = "AUC_dir"
    # CO31 et OP33 (`selection/preselect.py`) : faux = sélection d'avant, absents du JSON et du hachage.
    drop_constant: bool = False
    correlation_prefilter: bool = False

    @model_serializer(mode="wrap")
    def _omit_inactive(self, handler):
        data = handler(self)
        for name in ("drop_constant", "correlation_prefilter"):
            if isinstance(data, dict) and not data.get(name):
                data.pop(name, None)
        return data


class SamplerConfig(BaseModel):
    candidates: list[str] = Field(default_factory=lambda: list(D.DEFAULT_SAMPLER))


class SamplingConfig(BaseModel):
    """Phase 6.2 (P6.2) -- uniqueness weights + sequential bootstrap
    (`models/uniqueness.py`, `models/sequential_forest.py`). True (default):
    never a silently disabled default (cross-cutting constraint, phase 6).
    Concretely only applies (sample_weight passed to the classifier,
    sequential-bootstrap RandomForest) when `sampler_name="none"` -- SMOTE and
    the other oversamplers synthesize observations with no real date/span,
    to which a uniqueness weight cannot be properly attached (accepted
    limitation, documented in `pipeline/engine.py`). The effective sample
    size itself is ALWAYS computed and reported (a property of the label
    structure, independent of the sampler)."""
    uniqueness_weights: bool = True


class DeepConfig(BaseModel):
    """Réglages communs des réseaux de neurones (`models/deep.py`) : MLP, GRU, LSTM, CNN1D, Transformer. Absent (`None`) pour tout run
    de machine learning : un run qui n'en parle pas garde exactement son hachage de configuration d'avant (`pipeline/engine.py::
    _config_hash`). Bornes : `config.defaults.DEEP_BOUNDS`."""
    hidden_size: int = Field(D.DEFAULT_DEEP["hidden_size"], ge=4, le=512)       # largeur des couches / taille de l'état caché
    n_layers: int = Field(D.DEFAULT_DEEP["n_layers"], ge=1, le=6)
    dropout: float = Field(D.DEFAULT_DEEP["dropout"], ge=0.0, le=0.8)
    lookback: int = Field(D.DEFAULT_DEEP["lookback"], ge=2, le=252)             # fenêtre des modèles séquentiels (barres)
    epochs: int = Field(D.DEFAULT_DEEP["epochs"], ge=1, le=500)                 # plafond ; l'arrêt anticipé peut s'arrêter avant
    batch_size: int = Field(D.DEFAULT_DEEP["batch_size"], ge=8, le=4096)
    learning_rate: float = Field(D.DEFAULT_DEEP["learning_rate"], ge=1e-5, le=0.1)
    weight_decay: float = Field(D.DEFAULT_DEEP["weight_decay"], ge=0.0, le=0.1)
    patience: int = Field(D.DEFAULT_DEEP["patience"], ge=0, le=100)             # 0 = pas d'arrêt anticipé
    val_fraction: float = Field(D.DEFAULT_DEEP["val_fraction"], ge=0.0, le=0.4) # fin (temporelle) de l'entraînement gardée en validation
    grad_clip: float = Field(D.DEFAULT_DEEP["grad_clip"], ge=0.0, le=100.0)     # 0 = pas de coupure
    class_weight: Literal["balanced", "none"] = D.DEFAULT_DEEP["class_weight"]
    n_seeds: int = Field(D.DEFAULT_DEEP["n_seeds"], ge=1, le=10)                # réseaux moyennés (graines différentes)
    device: Literal["auto", "cpu", "cuda"] = D.DEFAULT_DEEP["device"]
    n_heads: int = Field(D.DEFAULT_DEEP["n_heads"], ge=1, le=16)                # Transformer
    kernel_size: int = Field(D.DEFAULT_DEEP["kernel_size"], ge=2, le=9)         # CNN1D
    threads: int = Field(D.DEFAULT_DEEP["threads"], ge=1, le=64)


class ModelOptions(BaseModel):
    """Options d'ajustement (`models/fit_options.py`), désactivées par défaut et non mesurées en grand : aucune n'est posée d'office sur un run
    neuf. Seules les options activées sont enregistrées : un champ ajouté plus tard ne change pas l'identité d'un run qui en utilise une autre."""
    # AM31 : arbres boostés, arrêt après N arbres sans progrès sur la fin du train, séparée du reste par un horizon. 0 = nombre d'arbres fixe.
    early_stopping_rounds: int = Field(0, ge=0, le=500)
    early_stopping_fraction: float = Field(0.15, ge=0.05, le=0.4)
    # AM31, réseaux : leur validation interne suit l'entraînement sans trou, les étiquettes se recouvrent sur un horizon. Vrai = trou d'un horizon.
    deep_purged_validation: bool = False
    # AM29 : demi-vie (en lignes d'entraînement) du poids des observations. 0 = toutes les années pèsent autant.
    recency_half_life: int = Field(0, ge=0, le=10000)
    # LightGBM ignore `subsample` tant que `subsample_freq` vaut 0 : le tirage de lignes demandé (0,8) n'a jamais eu lieu. 1 = à chaque arbre.
    lgbm_subsample_freq: int = Field(0, ge=0, le=50)
    # AM30 : signes économiques imposés (`models/monotone.py`), objectif « valeur exacte » seulement.
    monotone: bool = False
    # QT37 : poids du coût d'une erreur de direction dans la perte de XGBoost (`models/cost_loss.py`). 0 = perte d'origine.
    cost_loss: float = Field(0.0, ge=0.0, le=20.0)

    @model_serializer(mode="wrap")
    def _only_active(self, handler):
        data = handler(self)
        return {k: v for k, v in data.items() if v != type(self).model_fields[k].default} if isinstance(data, dict) else data


class ModelsConfig(BaseModel):
    algos: list[str] = Field(default_factory=lambda: list(D.DEFAULT_ML_ALGOS))
    deep: DeepConfig | None = None
    options: ModelOptions | None = None

    @model_serializer(mode="wrap")
    def _omit_absent_deep(self, handler):
        """Un run de machine learning garde EXACTEMENT sa configuration sérialisée d'avant (`config_json` en base, exports) : la clé
        `deep` n'apparaît que lorsqu'elle porte des réglages de réseaux."""
        data = handler(self)
        if isinstance(data, dict) and data.get("deep") is None:
            data.pop("deep", None)
        if isinstance(data, dict) and not data.get("options"):
            data.pop("options", None)                   # aucune option active : même JSON et même hachage qu'avant le champ
        if isinstance(data, dict) and not data.get("stacking"):
            data.pop("stacking_n_models", None)         # sans empilement, le nombre de modèles n'existe pas : même JSON qu'avant le champ
        if isinstance(data, dict) and not data.get("calibration_min_class_rows"):
            data.pop("calibration_min_class_rows", None)  # C44 : 0 = run d'avant la règle, même JSON (et même hachage) qu'avant le champ
        return data
    calibration: bool = D.DEFAULT_CALIBRATION_ENABLED
    # Roadmap bloc 3: isotonic (non-parametric, needs more rows) or sigmoid
    # (Platt, 2 parameters per class, stabler on the ~7% of a fold's train
    # it is fitted on). Only used when `calibration` is True.
    calibration_method: Literal["isotonic", "sigmoid", "temperature", "venn_abers"] = "isotonic"
    # C44 : minimum de lignes de calibration par classe du modèle pour garder l'isotonique (sinon Platt pour cet ajustement).
    # 0 = pas de minimum (runs enregistrés avant la règle) ; un run neuf calibré reçoit `D.CALIBRATION_MIN_CLASS_ROWS`.
    calibration_min_class_rows: int = Field(0, ge=0)
    # I27 (200 idées, 2026-12-11), objectif « valeur exacte » : probabilités de classe tirées des erreurs hors échantillon (« residuals »,
    # même loi pour toutes les lignes) ou de quantiles conditionnels (« quantile » : LightGBM, une forêt par quantile). Hors hachage par défaut.
    value_distribution: Literal["residuals", "quantile"] = "residuals"
    # I46 (200 idées, 2026-12-11) : bagging temporel (`models/temporal_bagging.py`), N fenêtres de départ par ajustement. 1 = désactivé
    # (hors hachage). [S] : coût multiplié par N, Optuna compris.
    temporal_bags: int = Field(1, ge=1, le=8)
    # A22 (200 idées, 2026-12-11) : réseaux à fenêtre (GRU, LSTM, CNN1D, Transformer), les `lookback − 1` premières lignes de chaque pli
    # de prédiction (contexte pris dans la fin du train, à travers la purge) sont écartées des mesures du pli. Faux = runs d'avant
    # (hors hachage) ; un run neuf reçoit Vrai. Les prédictions de ces lignes restent enregistrées.
    deep_skip_context_rows: bool = False
    # Empilement (`models/stacking.py`) : ajoute « Stacking » à la grille du scan. `stacking_n_models` = nombre de modèles de base,
    # saisi à la main ; ils sont tirés au hasard parmi les algorithmes à arbres de `algos` (rigueur allégée : pas d'Optuna, pas de
    # sélection), puis un méta-modèle pondère leurs probabilités hors-échantillon.
    stacking: bool = D.DEFAULT_STACKING_ENABLED
    stacking_n_models: int = Field(D.DEFAULT_STACKING_N_MODELS, ge=D.STACKING_N_MODELS_BOUNDS[0], le=D.STACKING_N_MODELS_BOUNDS[1])

    def stack_settings(self) -> dict:
        """Réglages passés au classifieur « Stacking » (`registry.set_stack_defaults`) : N et les algorithmes à arbres du run."""
        from patrick.models.stacking import STACK_BASE_ALGOS
        return {"n_models": self.stacking_n_models, "algos": [a for a in self.algos if a in STACK_BASE_ALGOS]}


class TuningConfig(BaseModel):
    enabled: bool = D.DEFAULT_TUNING_ENABLED
    top_k: int = D.DEFAULT_TUNING_TOP_K
    n_trials: int = D.DEFAULT_TUNING_N_TRIALS
    cv_splits: int = D.DEFAULT_TUNING_CV_SPLITS
    # A37 (200 idées) : élagage des essais, « median » (défaut, hors du hachage : tout run d'avant le champ) ou « hyperband ».
    pruner: str = D.DEFAULT_TUNING_PRUNER
    # OP30 : l'étude s'arrête après N essais sans gain. OP31 : elle commence par les réglages du champion (même algorithme). 0 et faux = réglage
    # d'avant, absents du JSON et du hachage.
    patience: int = Field(0, ge=0, le=1000)
    warm_start: bool = False
    # True (default) = select `top_k` independently for each horizon. Since
    # scores across horizons are not directly comparable, this guarantees each
    # horizon gets its own tuning budget. `top_k=1` tunes only its best scan
    # model by default; larger values retain broader exploratory searches.
    optuna_select_top_k_per_horizon: bool = D.DEFAULT_TUNING_OPTUNA_SELECT_TOP_K_PER_HORIZON
    # Phase 1 (feature/hyperparams-ui): per-algo Optuna search-space bounds
    # (`{algo: {param: [low, high]}}`), forwarded to
    # `tuning/optuna_runner.py::suggest_params`. Used to have NO config
    # surface at all -- fixed in code. Defaults to `D.DEFAULT_OPTUNA_BOUNDS`,
    # identical to those former hardcoded values, so an unmodified run keeps
    # searching exactly the same space. Like the rest of `RunConfig` (no
    # bounds/validators enforced by pydantic here, per the module docstring),
    # range/shape validation happens in `webapp/forms.py::
    # _parse_optuna_bounds` before this ever reaches `model_validate` from
    # the web form; `suggest_params` itself falls back to the default for any
    # algo/param missing or malformed here, so a hand-edited YAML with a
    # partial override degrades gracefully rather than raising deep inside a
    # run.
    optuna_bounds: dict[str, dict[str, list[float]]] = Field(
        default_factory=lambda: {a: dict(p) for a, p in D.DEFAULT_OPTUNA_BOUNDS.items()}
    )

    @model_serializer(mode="wrap")
    def _omit_inactive(self, handler):
        data = handler(self)
        for name in ("patience", "warm_start"):
            if isinstance(data, dict) and not data.get(name):
                data.pop(name, None)
        return data

    @model_validator(mode="after")
    def _known_pruner(self) -> TuningConfig:
        if self.pruner not in D.TUNING_PRUNERS:
            raise ValueError(f"tuning.pruner : {self.pruner!r} inconnu ({', '.join(D.TUNING_PRUNERS)})")
        return self


class OutputConfig(BaseModel):
    dir: str = "runs"
    seed: int = D.DEFAULT_SEED
    # C18 (200 idées) : le dossier de sortie entre-t-il dans `config_hash` ? Vrai pour tout run enregistré (relu tel quel, hachage et noms
    # d'études Optuna inchangés) ; un run neuf reçoit Faux (`run_pipeline`) : deux configurations identiques ont alors le même hachage
    # quel que soit le dossier (le nom du run sépare déjà leurs études). Retiré du JSON quand il est vrai : même JSON qu'avant le champ.
    dir_in_hash: bool = True

    @model_serializer(mode="wrap")
    def _omit_legacy_dir_flag(self, handler):
        data = handler(self)
        if isinstance(data, dict) and data.get("dir_in_hash", True):
            data.pop("dir_in_hash", None)
        return data


class Preregistration(BaseModel):
    """I44 (200 idées, 2026-12-11) : hypothèse et critère de succès saisis AVANT le lancement, figés dans la configuration enregistrée du
    run (pré-enregistrement à la manière des essais cliniques). Le verdict se lit au holdout (`analysis/hypotheses.py`, page
    /hypotheses). Hors hachage : la note ne change rien au calcul."""
    hypothesis: str = Field("", max_length=2000)
    metric: Literal["AUC_dir", "Brier_up", "F1_dir"] = "AUC_dir"
    comparator: Literal[">=", "<="] = ">="
    threshold: float = 0.52
    registered_at: str = ""


class RunConfig(BaseModel):
    name: str = ""
    objective: ObjectiveConfig
    universe: UniverseConfig = Field(default_factory=UniverseConfig)
    data_quality: DataQualityConfig = Field(default_factory=DataQualityConfig)
    features: FeaturesConfig = Field(default_factory=FeaturesConfig)
    validation: ValidationConfig = Field(default_factory=ValidationConfig)
    selection: SelectionConfig = Field(default_factory=SelectionConfig)
    sampler: SamplerConfig = Field(default_factory=SamplerConfig)
    sampling: SamplingConfig = Field(default_factory=SamplingConfig)
    models: ModelsConfig = Field(default_factory=ModelsConfig)
    tuning: TuningConfig = Field(default_factory=TuningConfig)
    output: OutputConfig = Field(default_factory=OutputConfig)
    preregistration: Preregistration | None = None                       # I44 ; absent du JSON quand vide

    @classmethod
    def from_stored_json(cls, text: str) -> RunConfig:
        """Relit la configuration enregistrée d'un run. Un champ absent de l'enregistrement date d'avant son ajout : il prend la
        valeur qui reproduit le run d'alors, pas le défaut d'aujourd'hui (`selection.one_se_rule` : activée par défaut, mais un run
        lancé avant le champ a tourné sans elle ; le reprendre avec la règle changerait son hachage, donc ses études Optuna)."""
        data = json.loads(text)
        if isinstance(data, dict):
            selection = data.setdefault("selection", {})
            if isinstance(selection, dict):
                selection.setdefault("one_se_rule", False)
                selection.setdefault("criterion", "F1_dir")
        return cls.model_validate(data)

    @model_serializer(mode="wrap")
    def _omit_absent_preregistration(self, handler):
        data = handler(self)
        if isinstance(data, dict) and data.get("preregistration") is None:
            data.pop("preregistration", None)            # même JSON qu'avant le champ pour un run sans hypothèse
        return data

    @model_validator(mode="before")
    @classmethod
    def _default_name(cls, data):
        if isinstance(data, dict):
            target = data.get("objective", {}).get("target_symbol") if isinstance(data.get("objective"), dict) else None
            if not data.get("name"):
                target_name = str(target or "run")
                slug = target_name.replace("^", "IDX_").replace("-", "_").replace("/", "_").replace(" ", "_")
                data["name"] = f"{slug}_run"
        return data

    @model_validator(mode="after")
    def _resolve_alpha_benchmark(self):
        from patrick.features.benchmark import resolve_benchmark

        obj = self.objective
        if obj.target_kind != "alpha":
            if obj.benchmark or obj.benchmark_source:
                raise ValueError("benchmark n'a de sens que pour target_kind='alpha'")
            return self
        if obj.target_source != "yfinance":
            raise ValueError("cible alpha : seules les cibles yfinance sont prises en charge (cible FRED refusée)")
        if obj.benchmark_source:                       # config déjà résolue (run relancé, repris) : on ne la réinterprète pas
            if not obj.benchmark or obj.benchmark.strip().upper() == obj.target_symbol.strip().upper():
                raise ValueError("benchmark enregistré invalide")
            choice_symbol, choice_source = obj.benchmark, obj.benchmark_source
        else:
            choice = resolve_benchmark(obj.target_symbol, obj.benchmark, obj.target_source)
            choice_symbol, choice_source = choice.symbol, choice.source
        obj.benchmark, obj.benchmark_source = choice_symbol, choice_source
        if choice_symbol not in self.universe.yf_tickers:     # téléchargé, décalé et nettoyé comme tout l'univers
            self.universe.yf_tickers = [*self.universe.yf_tickers, choice_symbol]
        return self

    @model_validator(mode="after")
    def _check_deep_models(self):
        """Réseaux de neurones : le DL n'a ni sa propre validation ni ses propres échantillonneurs, il hérite de ceux du run, avec deux
        incompatibilités explicites. Un modèle à fenêtre lit des lignes CONSÉCUTIVES : un échantillonneur qui réordonne ou synthétise
        des lignes (SMOTE...) comme la validation CPCV (groupes non contigus) en détruiraient le sens."""
        algos = set(self.models.algos)
        sequence = algos & set(D.SEQUENCE_DL_ALGOS)
        if sequence:
            if any(name != "none" for name in self.sampler.candidates):
                raise ValueError(f"les modèles à fenêtre ({', '.join(sorted(sequence))}) exigent le sampler « none » : un "
                                 "sur-échantillonneur réordonne et synthétise des lignes")
            if self.validation.scheme == "cpcv":
                raise ValueError(f"les modèles à fenêtre ({', '.join(sorted(sequence))}) ne tournent pas en CPCV (lignes non contiguës)")
        return self

    @model_validator(mode="after")
    def _check_value_task(self):
        """Valeur exacte : un régresseur n'a pas de classes à rééquilibrer (sampler « none » seulement) et l'empilement est un
        méta-classifieur ; les critères IC / R² hors échantillon n'existent que pour cet objectif."""
        if self.objective.task != "value":
            if self.selection.criterion in ("IC", "R2_oos"):
                raise ValueError("les critères IC et R² hors échantillon sont ceux de l'objectif « valeur exacte »")
            return self
        if any(name != "none" for name in self.sampler.candidates):
            self.sampler.candidates = ["none"]
        if self.validation.scheme == "cpcv":
            raise ValueError("l'objectif « valeur exacte » se valide en walk-forward (pas en CPCV)")
        if self.models.stacking:
            raise ValueError("l'empilement n'existe pas pour l'objectif « valeur exacte » (méta-classifieur)")
        return self

    @model_validator(mode="after")
    def _check_model_options(self):
        """L'arrêt anticipé et la pondération récente lisent l'ordre des dates : un sur-échantillonneur ajoute des lignes sans date à la fin."""
        options = self.models.options
        if options is None:
            return self
        if options == ModelOptions():
            self.models.options = None
            return self
        if (options.early_stopping_rounds or options.recency_half_life) and any(name != "none" for name in self.sampler.candidates):
            raise ValueError("l'arrêt anticipé et la pondération récente exigent le sampler « none » : un sur-échantillonneur ajoute des lignes sans date")
        if options.recency_half_life and any(a in D.ALL_DL_ALGOS for a in self.models.algos):
            raise ValueError("la pondération récente n'est pas branchée sur les réseaux de neurones")
        if options.monotone and self.objective.task != "value":
            raise ValueError("les signes imposés aux arbres n'existent que pour l'objectif « valeur exacte » : sur quatre classes, la contrainte "
                             "porterait sur chaque classe séparément et ne dirait rien de la hausse")
        return self

    @model_validator(mode="after")
    def _check_stacking(self):
        """L'empilement coupe l'entraînement en deux par le temps (modèles de base | méta-modèle) : il lui faut des lignes contiguës dans
        l'ordre du temps (walk-forward ; la CPCV recolle des groupes non contigus) et au moins un algorithme à arbres pour ses modèles de base."""
        if not self.models.stacking:
            return self
        if self.validation.scheme == "cpcv":
            raise ValueError("l'empilement ne tourne pas en CPCV (groupes d'entraînement non contigus) : choisir le walk-forward")
        if not self.models.stack_settings()["algos"]:
            raise ValueError("l'empilement exige au moins un algorithme à arbres (XGBoost, LightGBM, RandomForest, GradientBoosting, CatBoost)")
        return self

    @property
    def family(self) -> str:
        """« dl » si tous les algorithmes du run sont des réseaux de neurones, sinon « ml » (page de lancement d'origine)."""
        algos = self.models.algos
        return "dl" if algos and all(a in D.ALL_DL_ALGOS for a in algos) else "ml"

    @classmethod
    def from_yaml(cls, path: str) -> RunConfig:
        import yaml

        from patrick.config import defaults as D

        # CO9 : sans `encoding`, Windows lisait en cp1252 et un YAML UTF-8 accentué devenait « MÃ©thode » ; repli cp1252 pour un
        # ancien fichier écrit par un éditeur Windows
        data = pathlib.Path(path).read_bytes()
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("cp1252")
        raw = yaml.safe_load(text)
        if isinstance(raw, dict):                   # un YAML neuf suit le défaut des nouveaux runs (ALFRED)
            raw.setdefault("universe", {}).setdefault("fred_point_in_time", D.DEFAULT_FRED_POINT_IN_TIME)
        return cls.model_validate(raw)
