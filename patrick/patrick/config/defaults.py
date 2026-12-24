"""Defaults encoding the lessons learned from the VIX project (README) — can be
switched on differently, never removed from the code: SHAP beats RFE/LASSO in
direct testing, DL never beat classical ML, purge has a negligible effect,
calibration only helps outside STRESS regimes. These are MEASURED results
that set defaults, not design bans: DL and stacking are admissible model
families under the same validation protocol (docs/CONTRIBUTING.md).

Stacking: the VIX-project finding that stacking lost on 93% of (horizon,
fold) pairs applied to the single always-on `DEFAULT_STACKING_ENABLED`
toggle below (a meta-model blended into the SAME leaderboard as every other
candidate, never actually wired into `pipeline/engine.py`). That blanket
commitment is lifted: stacking is a real algorithm of the grid since
2026-10-23 (`models/stacking.py`, `DEFAULT_STACKING_N_MODELS` below), judged
on its own merits like every other candidate. The three-category comparison
(global / per-regime / stacking) that was sketched here was never wired into
the engine and was removed on 2026-11-02: the grid already compares a global
model with per-regime ones (`objective.regimes`) and with the stacking.
`DEFAULT_STACKING_ENABLED` below still governs the legacy single-toggle path
(unchanged, still off by default).
"""

DEFAULT_ML_ALGOS = ["XGBoost", "LightGBM", "RandomForest", "CatBoost"]
ALL_ML_ALGOS = ["XGBoost", "LightGBM", "RandomForest", "GradientBoosting", "CatBoost"]
DEFAULT_SAMPLER = ["SMOTE"]
DEFAULT_SELECTION_METHOD = "shap"
DEFAULT_N_FEATURES_GRID = list(range(5, 16))
DEFAULT_REGIMES = ["GLOBAL"]
DEFAULT_HORIZONS = [1, 2, 3, 5, 7, 10]

# Phase 1 (feature/expanded-horizons) -- additional horizon candidates
# offered in the `/launch` selector (`webapp/forms.py::SELECTABLE_HORIZONS`),
# never auto-selected: DEFAULT_HORIZONS above stays the actual default
# preselection (the only horizons validated so far against the VIX
# project's reference results). Long horizons in particular need far more
# history than DEFAULT_HORIZONS ever did to remain a statistically valid
# walk-forward (see `validation/feasibility.py`) -- exposed per-ticker with
# an eligibility check on `/launch` (`/api/horizon-feasibility`), rather than
# silently limited to whatever happens to already be ingested for the
# currently selected target.
MODERATE_HORIZONS = [15, 20, 30]
LONG_HORIZONS = [252, 504, 756]
SELECTABLE_HORIZONS = sorted(set(DEFAULT_HORIZONS) | set(MODERATE_HORIZONS) | set(LONG_HORIZONS))
# Decision of 2026-09-26 (docs/modelisation/horizons-longs.md): launchable for
# exploration but DESCRIPTIVE -- out of the cross-target Benjamini-Hochberg
# family (tracking/stats.fdr_across_targets) and of every portfolio signal
# (/portfolio, patrimoine signal replay), labelled "descriptif" everywhere.
# On real prices, beating "always up" significantly at these horizons would
# need ~98-100 % accuracy on the S&P 500 over its whole history.
# ADR 0045 (décision de Léon du 2026-12-18) : h252 aussi. Son holdout de 15 mois ne compte que 0,29 bloc indépendant et n'a
# qu'une direction dans 60 % des runs ; ses plis walk-forward restent sous 15 blocs. Aux horizons descriptifs, le duel ne compare
# plus les modèles (`champion_duel`, décision `descriptive_not_compared`) et le conseiller ne propose plus de relance.
DESCRIPTIVE_HORIZONS = frozenset({252, 504, 756})
DEFAULT_FEATURE_FAMILIES = ["technical", "interactions", "spike", "vol_models", "macro"]

# Phase 2 (feature/guida-features-full) -- the 14 lookback windows (trading
# days) used throughout Tony Guida's "Big Data and Machine Learning in
# Quantitative Investment" (CFA Institute Research Foundation) factor
# taxonomy. Reused verbatim (not re-derived) so every Guida-tagged feature in
# this codebase shares the exact same horizon grid, from ~2 weeks (10d) to
# 3 years (756d).
GUIDA_LOOKBACKS: tuple[int, ...] = (10, 22, 44, 66, 88, 130, 200, 252, 300, 382, 400, 504, 600, 756)

# Global opt-in switch (`FeaturesConfig.enable_guida_features`, config/schema.py):
# False by default -- the scan-cost impact of the 14-lookback grid (measured in
# `tests/features/test_guida_scan_cost.py`) has not been judged against a default-on
# activation; this is a research-platform toggle, not a production default.
DEFAULT_ENABLE_GUIDA_FEATURES = False
DEFAULT_POOL_PREFILTER = 450
DEFAULT_SHAP_SAMPLE = 500
# Version de la méthode d'évaluation d'un run neuf (`ValidationConfig.method_version`, ADR 0008).
CURRENT_METHOD_VERSION = 2
DEFAULT_N_WF_FOLDS = 5
DEFAULT_MIN_TRAIN_FRAC = 0.40
DEFAULT_FLAT_THR = 0.003
DEFAULT_SEED = 42

# Phase 2.1 (statistical validity): last months reserved as terminal holdout,
# never seen by feature selection/tuning/leaderboard ranking. The original plan
# leaves a range (12-24 months); 15 = reasonable midpoint. Configurable via
# validation.holdout_months in the YAML (range: 12-24, default: 15).
DEFAULT_HOLDOUT_MONTHS = 15

# ADR 0046 (décision de Léon du 2026-12-18) : durée minimale du holdout, en mois, selon l'horizon non descriptif le plus long du lot,
# pour que le holdout compte au moins `forecast_tests.MIN_BLOCKS` (15) blocs indépendants de h séances (environ 20 séances par mois).
# 15 mois en donnent 15,3 à h20 (24 % des holdouts sous le seuil) et 9,8 à h30 (tous sous le seuil) ; 18 mois en donnent 18,6 à h20,
# 24 mois environ 16,5 à h30. Jusqu'à h15, la valeur de la configuration est gardée. Au-delà de h30, 24 mois est le maximum du schéma.
# Paires (horizon minimal, mois), de la plus exigeante à la moins exigeante.
HOLDOUT_MONTHS_BY_HORIZON = ((30, 24), (20, 18))


def required_holdout_months(horizons) -> int | None:
    """ADR 0046 : mois de holdout requis par l'horizon non descriptif le plus long de `horizons` ; `None` quand aucun minimum ne
    s'applique (horizons jusqu'à h15, ou seulement descriptifs)."""
    longest = max((int(h) for h in horizons if int(h) not in DESCRIPTIVE_HORIZONS), default=0)
    return next((months for h_min, months in HOLDOUT_MONTHS_BY_HORIZON if longest >= h_min), None)

# Phase X5 -- mapping from asset class (`data/session_calendar.classify_asset_class`)
# -> "class-specific" baseline candidates for the Diebold-Mariano test (Phase 2.5).
# When several candidates are listed, the best one (highest F1_dir on the
# evaluated fold) is kept -- see `pipeline/engine.py::_evaluate_diebold_mariano`.
# Class-agnostic persistence is ALWAYS computed in addition, as a fixed common
# reference across classes (never part of this mapping). Not exhaustive: any
# class absent here falls back to ["persistence"] (historical, conservative
# behavior).
DEFAULT_BASELINE_BY_ASSET_CLASS: dict[str, list[str]] = {
    "volatility_index": ["har_rv"],
    "equities_us": ["persistence", "majority_by_regime"],
    "equities_americas_other": ["persistence", "majority_by_regime"],
    "equities_europe": ["persistence", "majority_by_regime"],
    "equities_asia_pacific": ["persistence", "majority_by_regime"],
    "fx": ["random_walk_no_drift"],
    "futures": ["momentum_20"],
    "crypto": ["persistence", "momentum_5"],
    "macro": ["random_walk_drift"],
    "other": ["persistence"],
}

# Optuna is part of the loop by default (explicit requirement): selecting the
# best model without tuning it does not fulfill "return the best model".
DEFAULT_TUNING_ENABLED = True
DEFAULT_TUNING_TOP_K = 1
DEFAULT_TUNING_N_TRIALS = 100
DEFAULT_TUNING_CV_SPLITS = 3
# A37 (200 idées, 2026-12-09) : élagage des essais Optuna -- « median » (MedianPruner, le comportement d'avant) ou « hyperband ».
DEFAULT_TUNING_PRUNER = "median"
TUNING_PRUNERS = ("median", "hyperband")
# Audit report, C3: `top_k` used to be selected GLOBALLY across all horizons --
# a multi-horizon run could see 100% of the Optuna budget concentrated on a
# single horizon (whichever had the dominant best SCAN trial), the others
# getting none. True = each horizon receives its own top_k/n_trials,
# independently of the others (fixed behavior, default).
DEFAULT_TUNING_OPTUNA_SELECT_TOP_K_PER_HORIZON = True

# CHANTIER (feature/equity-asset-class) -- fondamentaux actions (fiscalDate
# Ending + valeur, `data/sources/fundamentals_source.py`) : collecte HORS
# pipeline ML par defaut, meme pattern que `DEFAULT_ENABLE_GUIDA_FEATURES`
# ci-dessus -- False = comportement inchange pour tout run existant, un
# simple opt-in de recherche.
DEFAULT_ENABLE_FUNDAMENTALS_FEATURES = False

# Features de contexte de marche des actions (`features/equity_context.py`) : le schema reste a False (un run enregistre avant ce champ
# se rejoue -- predict, explain, resume -- avec exactement les colonnes sur lesquelles il a ete entraine, meme principe que
# `fred_point_in_time`), mais tout run NEUF (formulaire, lots de lancement) l'active. Sans effet sur une cible qui n'est pas une action.
DEFAULT_ENABLE_EQUITY_CONTEXT_FEATURES = True

# ADR 0035 : même principe pour le contexte crypto, la tension de marché croisée et le calendrier (`config/schema.py::FeaturesConfig`).
DEFAULT_ENABLE_CRYPTO_CONTEXT_FEATURES = True
DEFAULT_ENABLE_CROSS_MARKET_FEATURES = True
DEFAULT_ENABLE_CALENDAR_FEATURES = True

# CHANTIER (feature/equity-asset-class, suite) -- seuil GLOBAL, parametrable,
# d'anciennete minimale d'historique (en annees) exige a l'ingestion pour
# TOUTE cible (`data/ingest.py`) -- remplace le 20 fige en dur. Ramene a 10
# ans par defaut (moins conservateur que l'ancien 20, mais toujours >
# `validation/feasibility.py`'s exigence horizon-proportionnelle pour les
# horizons courts/moyens deja en production). Modifiable au lancement
# (`webapp/forms.py` : champ formulaire ; `cli.py` : --min-history-years ;
# `config.schema.DataQualityConfig.min_history_years` : cle YAML) --
# validation sur la valeur SOUMISE uniquement (jamais sur ce defaut),
# bornes `MIN_HISTORY_YEARS_BOUNDS` ci-dessous. Meme parametre lu par le
# badge d'insuffisance de donnees actions (`validation/equity_sufficiency.
# py`, converti en jours de bourse) -- il n'y a plus qu'UN seul seuil
# d'anciennete minimale dans tout le projet, pas deux qui pourraient diverger.
DEFAULT_MIN_HISTORY_YEARS = 10
MIN_HISTORY_YEARS_BOUNDS: dict[str, int] = {"min_allowed": 3, "max_allowed": 40}
# Défaut propre à une classe d'actifs (clé de `config/asset_classes.py`), appliqué quand le seuil demandé est le défaut global
# (`config/targets.py::min_history_years_for`). Les cryptos n'ont pas 10 ans chez Yahoo (BTC et LTC depuis 2014, les autres depuis
# novembre 2017 ou plus tard) : au défaut global, 11 des 13 « Crypto (majeures) » n'avaient jamais pu tourner (audit du 2026-12-03).
MIN_HISTORY_YEARS_BY_CLASS: dict[str, int] = {"crypto": 5}

# Phase 6.5 (P6.5) -- data quality gates at ingestion: thresholds MEASURED by
# simulation, not chosen by convention -- see detailed justification in
# `data/quality.py` (module docstring).
DEFAULT_QUALITY_MAX_FROZEN_RUN = 4
DEFAULT_QUALITY_MAX_GAP_BDAYS = 10
DEFAULT_QUALITY_MAX_ROBUST_Z = 40.0
DEFAULT_QUALITY_MAX_UNIVERSE_EXCLUSION_FRAC = 0.30
# Fenêtre récente (années) sur laquelle se mesurent la couverture d'une série Yahoo et ses trous / cours figés, pour tout NOUVEAU run
# (`DataQualityConfig.window_years`, ADR 0035). Mesurées sur tout l'historique depuis le 2000-01-01, ces portes écartaient à presque
# chaque run une série sur trois du pool de variables (audit du 2026-12-03) : tout ce qui commence après ~2004 (BTC, ETH, GLD, HYG, UUP,
# DBC, Brent, Euro Stoxx 50, ^MOVE, ^VIX9D, EUR/USD à 84,9 %) et toute série avec un trou de 2008 (USD/JPY, platine, palladium).
# Avant son début, une série est absente (0 à l'entrée des modèles, `features/sanitize.py`) : aucune ligne n'est retirée.
DEFAULT_QUALITY_WINDOW_YEARS = 10
# Version de l'ingestion (200 idées, 2026-12-11) : 0 = tout run d'avant ; 1 = séances de la cible seules (A39) et historique d'une série
# cotée coupé après son dernier cours négatif ou nul (A32). Mise par `run_pipeline` sur tout run neuf.
CURRENT_INGEST_VERSION = 1

# Phase 6.1 (P6.1) -- CPCV: minimal (N, k=2) pair that makes PBO satisfiable
# (guard C5, MIN_BLOCKS=6) without superfluous combinatorial computation --
# see detailed justification in `validation/cpcv.py`.
DEFAULT_CPCV_N_GROUPS = 7
DEFAULT_CPCV_K_TEST_GROUPS = 2

# Phase 1 (feature/hyperparams-ui) -- the Optuna search space itself (per-algo,
# per-hyperparameter [low, high] bounds, `tuning/optuna_runner.py::
# suggest_params`) used to be fixed in code with NO configuration surface at
# all -- not even a RunConfig field, unlike n_trials/top_k/cv_splits/algos
# which were already exposed on `/launch`. `OPTUNA_PARAM_SPECS` is the
# STRUCTURE of the search (int vs float, log-scale, and the outer sanity
# envelope enforced by `webapp/forms.py::_parse_optuna_bounds`) -- fixed, not
# itself user-configurable: only the [low, high] pair inside that envelope is
# (`RunConfig.tuning.optuna_bounds`, defaulting to `DEFAULT_OPTUNA_BOUNDS`
# below).
OPTUNA_PARAM_SPECS: dict[str, dict[str, dict]] = {
    "XGBoost": {
        "n_estimators": {"type": "int", "min_allowed": 10, "max_allowed": 2000},
        "max_depth": {"type": "int", "min_allowed": 1, "max_allowed": 20},
        "learning_rate": {"type": "float", "log": True, "min_allowed": 0.0001, "max_allowed": 1.0},
        "subsample": {"type": "float", "min_allowed": 0.01, "max_allowed": 1.0},
        "colsample_bytree": {"type": "float", "min_allowed": 0.01, "max_allowed": 1.0},
        "min_child_weight": {"type": "int", "min_allowed": 1, "max_allowed": 50},
    },
    "LightGBM": {
        "n_estimators": {"type": "int", "min_allowed": 10, "max_allowed": 2000},
        "max_depth": {"type": "int", "min_allowed": 1, "max_allowed": 20},
        "learning_rate": {"type": "float", "log": True, "min_allowed": 0.0001, "max_allowed": 1.0},
        "num_leaves": {"type": "int", "min_allowed": 2, "max_allowed": 512},
        "min_child_samples": {"type": "int", "min_allowed": 1, "max_allowed": 500},
        "subsample": {"type": "float", "min_allowed": 0.01, "max_allowed": 1.0},
    },
    "RandomForest": {
        "n_estimators": {"type": "int", "min_allowed": 10, "max_allowed": 2000},
        "max_depth": {"type": "int", "min_allowed": 1, "max_allowed": 50},
        "min_samples_leaf": {"type": "int", "min_allowed": 1, "max_allowed": 200},
    },
    "GradientBoosting": {
        "n_estimators": {"type": "int", "min_allowed": 10, "max_allowed": 2000},
        "learning_rate": {"type": "float", "log": True, "min_allowed": 0.0001, "max_allowed": 1.0},
        "max_depth": {"type": "int", "min_allowed": 1, "max_allowed": 20},
        "min_samples_leaf": {"type": "int", "min_allowed": 1, "max_allowed": 200},
        "subsample": {"type": "float", "min_allowed": 0.01, "max_allowed": 1.0},
    },
    "CatBoost": {
        "iterations": {"type": "int", "min_allowed": 10, "max_allowed": 2000},
        "depth": {"type": "int", "min_allowed": 1, "max_allowed": 16},
        "learning_rate": {"type": "float", "log": True, "min_allowed": 0.0001, "max_allowed": 1.0},
    },
}

# Default [low, high] bounds -- IDENTICAL to the values historically hardcoded
# in `tuning/optuna_runner.py::suggest_params` (VIX_FINAL_OPTUNA methodology):
# a run that does not customize `tuning.optuna_bounds` must search EXACTLY
# the same space as before this config surface existed (see
# `tests/models/test_optuna_bounds.py::
# test_default_bounds_match_the_ranges_historically_hardcoded_in_suggest_params`).
DEFAULT_OPTUNA_BOUNDS: dict[str, dict[str, list[float]]] = {
    "XGBoost": {
        "n_estimators": [100, 400], "max_depth": [3, 8], "learning_rate": [0.01, 0.2],
        "subsample": [0.6, 1.0], "colsample_bytree": [0.6, 1.0], "min_child_weight": [1, 10],
    },
    "LightGBM": {
        "n_estimators": [100, 400], "max_depth": [3, 8], "learning_rate": [0.01, 0.2],
        "num_leaves": [15, 63], "min_child_samples": [5, 50], "subsample": [0.6, 1.0],
    },
    "RandomForest": {
        "n_estimators": [100, 500], "max_depth": [3, 10], "min_samples_leaf": [1, 20],
    },
    "GradientBoosting": {
        "n_estimators": [100, 400], "learning_rate": [0.01, 0.2], "max_depth": [3, 8],
        "min_samples_leaf": [1, 20], "subsample": [0.6, 1.0],
    },
    "CatBoost": {
        "iterations": [100, 400], "depth": [3, 8], "learning_rate": [0.01, 0.2],
    },
}

# ---------------------------------------------------------------------------------------------------------------------
# Deep learning (patrick/models/deep.py) -- réseaux de neurones traités comme des ALGOS DE PLUS du pipeline (walk-forward, purge,
# embargo, sélection, Optuna, calibration, duel de champions : rien de nouveau). Séparé de `ALL_ML_ALGOS` / `OPTUNA_PARAM_SPECS` /
# `DEFAULT_OPTUNA_BOUNDS` à dessein : ces trois-là entrent dans la configuration par défaut de TOUT run (`TuningConfig.optuna_bounds`)
# et dans le hachage de configuration ; y ajouter des réseaux changerait la reprise des runs existants.
# ---------------------------------------------------------------------------------------------------------------------
ALL_DL_ALGOS = ["MLP", "GRU", "LSTM", "CNN1D", "Transformer"]
DEFAULT_DL_ALGOS = ["MLP", "GRU"]
SEQUENCE_DL_ALGOS = ("GRU", "LSTM", "CNN1D", "Transformer")      # lisent une fenêtre de `lookback` lignes consécutives

DEFAULT_DEEP: dict = {
    "hidden_size": 64, "n_layers": 2, "dropout": 0.2, "lookback": 20,
    "epochs": 30, "batch_size": 128, "learning_rate": 1e-3, "weight_decay": 1e-4,
    "patience": 5, "val_fraction": 0.15, "grad_clip": 1.0, "class_weight": "balanced",
    "n_seeds": 1, "device": "auto", "n_heads": 4, "kernel_size": 3, "threads": 1,
}
# (min, max) permis, appliqués par `DeepConfig` (schéma) et par le formulaire.
DEEP_BOUNDS: dict[str, tuple[float, float]] = {
    "hidden_size": (4, 512), "n_layers": (1, 6), "dropout": (0.0, 0.8), "lookback": (2, 252),
    "epochs": (1, 500), "batch_size": (8, 4096), "learning_rate": (1e-5, 0.1), "weight_decay": (0.0, 0.1),
    "patience": (0, 100), "val_fraction": (0.0, 0.4), "grad_clip": (0.0, 100.0),
    "n_seeds": (1, 10), "n_heads": (1, 16), "kernel_size": (2, 9), "threads": (1, 64),
}
DEEP_DEVICES = ("auto", "cpu", "cuda")
DEEP_CLASS_WEIGHTS = ("balanced", "none")

# Structure de la recherche Optuna des réseaux (même forme que `OPTUNA_PARAM_SPECS`). Les autres réglages (époques, taille de lot,
# patience...) restent ceux du run (`DEFAULT_DEEP` / `models.deep`) : seule la capacité du réseau et son pas d'apprentissage sont explorés.
DL_OPTUNA_PARAM_SPECS: dict[str, dict[str, dict]] = {
    algo: {
        "hidden_size": {"type": "int", "min_allowed": 4, "max_allowed": 512},
        "n_layers": {"type": "int", "min_allowed": 1, "max_allowed": 6},
        "dropout": {"type": "float", "min_allowed": 0.0, "max_allowed": 0.8},
        "learning_rate": {"type": "float", "log": True, "min_allowed": 1e-5, "max_allowed": 0.1},
        "weight_decay": {"type": "float", "log": True, "min_allowed": 1e-8, "max_allowed": 0.1},
        **({"lookback": {"type": "int", "min_allowed": 2, "max_allowed": 252}} if algo in SEQUENCE_DL_ALGOS else {}),
    }
    for algo in ALL_DL_ALGOS
}
DL_DEFAULT_OPTUNA_BOUNDS: dict[str, dict[str, list[float]]] = {
    algo: {
        "hidden_size": [16, 128], "n_layers": [1, 3], "dropout": [0.0, 0.5],
        "learning_rate": [3e-4, 5e-3], "weight_decay": [1e-6, 1e-2],
        **({"lookback": [5, 40]} if algo in SEQUENCE_DL_ALGOS else {}),
    }
    for algo in ALL_DL_ALGOS
}

# ---------------------------------------------------------------------------------------------------------------------
# Référence linéaire (I1 des 200 idées, `models/linear.py`) : régression logistique à filet élastique. Hors `ALL_ML_ALGOS`,
# `OPTUNA_PARAM_SPECS` et `DEFAULT_OPTUNA_BOUNDS` pour la même raison que les réseaux (configuration par défaut et hachage de tout run).
# ---------------------------------------------------------------------------------------------------------------------
LINEAR_ALGOS = ["LogisticRegression", "OrdinalLogit", "AdditiveModel", "GaussianProcess"]      # QT34, QT35 (`models/additive.py`) ; I2 : logit ordinal (Frank et Hall), proposé, jamais coché
LINEAR_OPTUNA_PARAM_SPECS: dict[str, dict[str, dict]] = {
    "LogisticRegression": {
        "C": {"type": "float", "log": True, "min_allowed": 1e-5, "max_allowed": 1e3},
        "l1_ratio": {"type": "float", "min_allowed": 0.0, "max_allowed": 1.0},
    },
    "OrdinalLogit": {"C": {"type": "float", "log": True, "min_allowed": 1e-5, "max_allowed": 1e3}},
    "AdditiveModel": {"C": {"type": "float", "log": True, "min_allowed": 1e-6, "max_allowed": 1e2},
                      "n_knots": {"type": "int", "min_allowed": 1, "max_allowed": 12}},
    "GaussianProcess": {"length_scale": {"type": "float", "log": True, "min_allowed": 0.05, "max_allowed": 20.0},
                        "noise": {"type": "float", "log": True, "min_allowed": 1e-2, "max_allowed": 1e3}},
}
LINEAR_DEFAULT_OPTUNA_BOUNDS: dict[str, dict[str, list[float]]] = {"LogisticRegression": {"C": [1e-3, 10.0], "l1_ratio": [0.0, 1.0]},
                                                              "OrdinalLogit": {"C": [1e-3, 10.0]},
                                                              "AdditiveModel": {"C": [1e-4, 1.0], "n_knots": [2, 8]},
                                                              "GaussianProcess": {"length_scale": [0.3, 3.0], "noise": [0.3, 100.0]}}

# ---------------------------------------------------------------------------------------------------------------------
# Reinforcement learning (patrick/rl/) : un agent apprend une POSITION (court / à plat / long, ou une fraction) sur la cible, par
# essais et récompenses, dans un environnement qui rejoue l'historique SANS regard vers l'avenir (la décision en t ne voit que
# l'information de t ; le rendement de t à t+1 n'est payé qu'après). Évalué en walk-forward hors échantillon, coûts compris, contre
# « acheter et garder », « à plat » et un momentum simple. Séparé du pipeline de classification : autre objectif (un P&L, pas un F1),
# autre configuration (`RLRunConfig`), même file d'attente et même worker (`job.config_json` avec `"kind": "rl"`).
# ---------------------------------------------------------------------------------------------------------------------
RL_ALGOS = ["PPO", "A2C", "DQN", "SAC"]
RL_DISCRETE_ONLY = ("DQN",)                 # exigent des actions discrètes
RL_CONTINUOUS_ONLY = ("SAC",)               # exigent une action continue
RL_ACTION_SPACES = ("discrete", "continuous")
# excess : log-croissance AU-DELÀ de l'achat-conservation (même politique optimale que « log », la part du rendement que l'action ne change
# pas est retirée : bien moins de bruit dans le signal d'apprentissage) ; log-croissance ; P&L net de coûts ; Sharpe différentiel (Moody & Saffell)
RL_REWARDS = ("excess", "log", "pnl", "dsr")
RL_FEATURE_SELECTION = ("correlation", "none")
RL_ACTIVATIONS = ("tanh", "relu")
RL_RETRAIN = ("expanding", "rolling")
RL_FEATURE_FAMILIES = ("technical", "spike", "macro", "long_cycle")   # familles CAUSALES (fenêtres glissantes) ; pas d'EGARCH/HMM/interactions

# Moteur 2 (refonte du 2026-11-16, ADR 0022, analyse `docs/modelisation/analyse-rl-2026-11-16.md`) : sur 456 runs du moteur 1 (tous PPO, court
# autorisé, décision quotidienne), le RL battait l'achat-conservation 1 fois sur 5. Le signal de timing existait (+4 %/an brut) mais la rotation
# (66 fois le capital par an) le rendait en frais, et la jambe courte perdait la dérive des actions. D'où : positions longues seulement, une
# décision tous les 5 jours, des frais doublés à l'entraînement, un point de contrôle choisi sur une validation et le repli sur
# l'achat-conservation quand l'agent ne la bat pas en validation.
DEFAULT_RL: dict = {
    # --- environnement
    "action_space": "discrete", "n_levels": 3, "allow_short": False, "max_leverage": 1.0,
    "cost_bps": 5.0, "slippage_bps": 2.0, "reward": "excess", "risk_aversion": 0.0, "dsr_eta": 0.01,
    "obs_lookback": 1, "include_position": True, "episode_length": 252, "random_start": True,
    "rebalance_every": 5,          # une décision toutes les 5 barres, position tenue entre deux (moins de rotation, récompense moins bruitée)
    "train_cost_mult": 2.0,        # frais multipliés à l'ENTRAÎNEMENT seulement (régularise contre la sur-rotation) ; évaluation aux vrais frais
    "max_features": 20, "feature_selection": "correlation",
    # --- agent
    "algo": "PPO", "policy_layers": 2, "policy_units": 64, "activation": "tanh",
    "learning_rate": 3e-4, "gamma": 0.99, "total_timesteps": 30000,
    "n_steps": 512, "batch_size": 64, "n_epochs": 10, "ent_coef": 0.01, "clip_range": 0.2, "gae_lambda": 0.95,
    "buffer_size": 50000, "learning_starts": 1000, "train_freq": 4, "target_update_interval": 500,
    "exploration_fraction": 0.3, "tau": 0.005,
    # 3 agents (graines) dont la position est moyennée : un agent seul est une réalisation du hasard de l'entraînement (audit du 2026-10-16 : « 1 graine par défaut »).
    # Coût x3 par pli ; les profils rapides peuvent redescendre à 1 (le formulaire garde le réglage).
    "n_seeds": 3, "device": "auto", "threads": 1,
    # --- validation
    "n_folds": 4, "min_train_frac": 0.5, "retrain": "expanding", "rolling_bars": 1500, "bootstrap_samples": 1000,
    "val_frac": 0.2,               # fin de la fenêtre d'entraînement réservée à la validation (choix du point de contrôle, garde-fou) ; 0 = aucune
    "gate": True,                  # pli où l'agent ne bat pas l'achat-conservation en validation : on tient l'achat-conservation
}
# Valeurs du moteur 1, appliquées aux réglages ABSENTS d'une configuration enregistrée avant la refonte (`RLSettings._legacy`) : relancer un
# ancien run rejoue son moteur, pas le nouveau.
RL_LEGACY_SETTINGS: dict = {"allow_short": True, "reward": "log", "rebalance_every": 1, "train_cost_mult": 1.0, "val_frac": 0.0, "gate": False}
RL_ENGINE_VERSION = 2
# (min, max) permis : appliqués par `RLSettings` (schéma) et par le formulaire.
RL_BOUNDS: dict[str, tuple[float, float]] = {
    "n_levels": (2, 9), "max_leverage": (0.1, 5.0), "cost_bps": (0.0, 200.0), "slippage_bps": (0.0, 200.0),
    "risk_aversion": (0.0, 1000.0), "dsr_eta": (0.0005, 0.2), "obs_lookback": (1, 60), "episode_length": (0, 5000),
    "max_features": (1, 200), "policy_layers": (1, 5), "policy_units": (8, 512), "learning_rate": (1e-6, 0.1),
    "gamma": (0.0, 0.9999), "total_timesteps": (1000, 5_000_000), "n_steps": (16, 8192), "batch_size": (8, 4096),
    "n_epochs": (1, 50), "ent_coef": (0.0, 1.0), "clip_range": (0.01, 0.5), "gae_lambda": (0.0, 1.0),
    "buffer_size": (1000, 2_000_000), "learning_starts": (0, 100_000), "train_freq": (1, 1000),
    "target_update_interval": (1, 100_000), "exploration_fraction": (0.01, 1.0), "tau": (0.0001, 1.0),
    "n_seeds": (1, 10), "threads": (1, 64), "n_folds": (1, 12), "min_train_frac": (0.2, 0.9), "rolling_bars": (200, 20000),
    "bootstrap_samples": (200, 20000), "rebalance_every": (1, 63), "train_cost_mult": (1.0, 10.0), "val_frac": (0.0, 0.4),
}
DEFAULT_RL_START_DATE = "2005-01-01"
RL_MIN_ROWS = 600            # lignes minimales après les fenêtres de calcul des variables (sinon refus avant tout entraînement)

# Options disabled by default but wired into the pipeline (not an appendix):
# purge (VIX_PURGED_CV: negligible F1_dir delta), calibration (VIX_CALIBRATED_THRESHOLD:
# regime-conditional gain, hurts in STRESS). Stacking (VIX_STACKING_WF: lost
# 28/30 as a single blended toggle) is no longer a blanket "off" verdict --
# see the module docstring above: it is now a real algorithm of the grid
# (`models/stacking.py`), not assumed inferior a priori. DEFAULT_STACKING_ENABLED
# below is unchanged (still gates only the legacy single-toggle path, still off
# by default).
DEFAULT_PURGE_ENABLED = False
DEFAULT_CALIBRATION_ENABLED = False
# Méthode 3 (ADR 0011) : un run lancé depuis l'interface part avec la calibration cochée. Les probabilités brutes d'un run « rapide » sont sur-confiantes (Brier 0,269 ;
# 0,25 est celui d'une probabilité constante) et le fonds s'en sert pour dimensionner. Le schéma garde False : les fichiers de configuration, les tests de référence
# (golden master) et les runs déjà enregistrés ne bougent pas ; la case reste décochable.
DEFAULT_FORM_CALIBRATION = True
# C44 : en dessous de ce nombre de lignes de calibration pour une classe du modèle, la carte isotonique (un escalier à travers ces
# lignes) cède la place à Platt pour cet ajustement (`models/calibration.py::effective_method`). Posé sur les runs neufs calibrés
# (`pipeline/engine.py::run_pipeline`) ; 0 dans le schéma = runs enregistrés avant la règle.
CALIBRATION_MIN_CLASS_ROWS = 10
# Méthodes de calibration proposées (`models/calibration.py`, `models/multiclass_calibration.py`) ; température et Venn-Abers :
# I16, I17 des 200 idées (2026-12-08). Le formulaire de lancement les propose toutes.
CALIBRATION_METHODS = ("isotonic", "sigmoid", "temperature", "venn_abers")
# Décision du 2026-12-11 (ADR 0038) : méthode préremplie d'un run lancé depuis l'interface (et des relances « calibrer » du conseiller) :
# la température, seule calibration mesurée qui ne dégrade pas le Brier de P(hausse) sur les ~67 à 135 lignes de calibration d'un pli
# (l'isotone le dégradait de +0,005 à +0,020 et rendait des probabilités nulles, paquet 7). Le schéma garde « isotonic » : la méthode
# entre dans le hachage, un fichier de configuration ou un run enregistré ne change pas d'identité.
DEFAULT_FORM_CALIBRATION_METHOD = "temperature"
# Décision du 2026-12-11 (ADR 0038) : variables du paquet 16, sur option, proposées décochées dans le formulaire de lancement (rang de la
# cible parmi ses pairs I29, surprises macro I30, positionnement CFTC I31). Non mesurées sur la base : jamais activées d'office.
OPTIONAL_FEATURE_FLAGS = ("enable_cross_sectional_features", "enable_macro_surprise_features", "enable_cot_features")
DEFAULT_STACKING_ENABLED = False
# Empilement (`models/stacking.py`) : nombre de modèles de base, SAISI à la main (formulaire). Bornes : en dessous de 3 le méta-modèle n'a
# rien à pondérer ; au-dessus de 60, 2 N ajustements par candidat de la grille rendent le run inabordable.
DEFAULT_STACKING_N_MODELS = 12
STACKING_N_MODELS_BOUNDS = (3, 60)

# Embargo (Phase 0 correctness, distinct from the purge above): removes from the
# TEST set the first `embargo_bars` bars following the train/test cut, against
# rolling windows (rolling mean/std...) computed right after the cut that are
# still correlated with train. Unlike purge (measured negligible effect in the
# original VIX project), there is not yet an empirical measurement for embargo
# on this generalized framework -- enabled by default out of caution (low cost:
# a few fewer test bars per fold), unlike purge.
DEFAULT_EMBARGO_ENABLED = True
DEFAULT_EMBARGO_BARS = None  # None -> derived from the current horizon (e = horizon)

# CHANTIER A (feature/regime-detection-hmm) -- HMM-based volatility regime
# detection (features/regime_detection.py). Off by default like
# purge/calibration/stacking above: a new research toggle, not yet judged
# for a default-on switch, never flipped on here. threshold_mode/values
# follow the dm_alpha/fdr_alpha pattern (exposed, validated query-param-style
# defaults) rather than being hardcoded inside the detection module itself.
DEFAULT_REGIME_DETECTION_ENABLED = False
DEFAULT_REGIME_THRESHOLD_MODE = "quantile"  # "quantile" | "fixed"
DEFAULT_REGIME_THRESHOLD_VALUES = (1 / 3, 2 / 3)

# Phase 3 (feature/hyperparams-lookbacks) -- rolling-window lookbacks for
# `features/technical.py` (returns/zscore/ma_ratio/rolling_vol/ohlc_vol) used
# to be fixed FUNCTION-DEFAULT parameters, never threaded through RunConfig
# nor `pipeline/engine.py` (left out of `feature/hyperparams-ui`, documented
# there only as "deeper plumbing, left to a separate phase"). Defaults below
# are IDENTICAL to those hardcoded function defaults -- an unmodified run
# computes exactly the same technical features as before this field existed
# (see tests/features/test_technical_lookbacks.py::
# test_default_lookback_windows_match_technical_py_hardcoded_defaults).
DEFAULT_RETURNS_WINDOWS = [1, 5, 10, 20]
DEFAULT_ZSCORE_WINDOWS = [10, 20, 60]
DEFAULT_MA_RATIO_WINDOWS = [10, 20, 50]
DEFAULT_ROLLING_VOL_WINDOWS = [10, 20]
DEFAULT_OHLC_VOL_WINDOWS = [10, 20]

# Validation envelope for each lookback list, applied in
# `webapp/forms.py::_parse_technical_lookbacks` (web path) AND defensively
# again in `pipeline/engine.py::_sanitize_lookback_windows` (YAML/CLI path --
# `RunConfig` itself has no pydantic-level bounds here, same convention as
# `TuningConfig.optuna_bounds` above). `min_allowed=1` for
# returns/zscore/ma_ratio/rolling_vol_windows: `features/technical.py::
# returns` calls `safe_pct_change(series, w)`, and pandas'
# `Series.pct_change(periods=w)` accepts a NEGATIVE w with NO error at all --
# it silently shifts the OTHER direction and returns a forward-looking
# (look-ahead leak) value instead of raising (measured, see
# tests/features/test_technical_lookbacks.py::
# test_returns_silently_looks_ahead_on_negative_window_undocumented_bug).
# The other three functions use `.rolling(w)`, which pandas already rejects
# for w<0 (ValueError) but lets w=0 through silently as an all-NaN
# (zscore/rolling_vol) or degenerate constant-0 (ma_ratio) column -- wasteful,
# not a leak, but still rejected here for one uniform floor across all four.
# `min_allowed=2` for ohlc_vol_windows specifically: `yang_zhang_vol` divides
# by `(window - 1)`, so window=1 raises ZeroDivisionError deep in the
# pipeline instead of a clean validation error at config time (measured, see
# tests/features/test_technical_lookbacks.py::test_yang_zhang_vol_crashes_on_window_of_one).
# `max_allowed` is a generous typo guard only (same role as
# `OPTUNA_PARAM_SPECS`'s envelope) -- an overly large window is already
# harmless on its own (rolling window just produces NaN for insufficient
# history, no crash), consistent with this session's guiding principle of
# not blocking exploration without a hard technical reason.
TECHNICAL_LOOKBACK_BOUNDS: dict[str, dict[str, int]] = {
    "returns_windows": {"min_allowed": 1, "max_allowed": 5000},
    "zscore_windows": {"min_allowed": 1, "max_allowed": 5000},
    "ma_ratio_windows": {"min_allowed": 1, "max_allowed": 5000},
    "rolling_vol_windows": {"min_allowed": 1, "max_allowed": 5000},
    "ohlc_vol_windows": {"min_allowed": 2, "max_allowed": 5000},
}

# Models in the "vol_models" family (patrick/features/vol_models.py), individually
# selectable from the web interface. The first 5 are the ones from the original VIX
# pipeline (always computed together until now) — kept enabled by default so as not
# to change the already-validated F1_dir≈0.610 reference. AR/MA/ARMA/ARIMA are new,
# never tested in walk-forward: disabled by default.
# HMM removed from both lists on 2026-09-26: it serves regime models
# (features/regime_detection.py) and market-state analysis only, no longer as an
# ML feature -- 64 % of the feature build time for 0 feature kept on the real
# ^GSPC run (docs/audits/audit-vitesse-2026-09-25.md). `features/vol_models.py`
# still builds it when a STORED config asks for it (predict/explain of models
# exported before that date).
# A3 : "gjr", "aparch" et "har" proposés en option (hors des défauts : les empreintes des runs existants ne changent pas)
ALL_VOL_MODELS = ["egarch", "kalman", "kalman_em", "heston_proxy", "vrp_proxy", "ar", "ma", "arma", "arima", "gjr", "aparch", "har"]
DEFAULT_VOL_MODELS = ["egarch", "kalman", "heston_proxy", "vrp_proxy"]

# Open list of targets proposed by the web form ("what to predict?"), grouped
# by category for a browsable dropdown despite their number — no more free-text
# field. Each entry also fixes its source (yfinance except for the
# "Macro (FRED)" group), so there is no separate source choice to make anymore.
# Manually maintained blocklist: tickers already known to be delisted, malformed
# for yfinance, or renamed since — to exclude if ever reinjected into
# YF_TICKERS_RAW/MANUAL_YF_NAMES above during a future extension.
BAD_TICKERS = {
    "XXIV", "TVIX", "ZIV", "^MIB", "CELG", "AET", "HES", "GPS", "JWN", "DFS",
    "SPX", "EON", "EDF", "RWE", "SZR", "ICN", "CEIX", "MXEA", "SQ", "SHELL", "K",
}

FRED_TARGET_GROUP = "Macro (FRED)"

# Depuis le 2026-10-31 les séries macro (FRED) ne sont PLUS des cibles : elles restent des variables d'entraînement (les colonnes de
# l'univers ci-dessous, inchangées) et la page Macro. Sur 341 runs à cible FRED, des séries dérivées du même taux (T10Y3M, T10Y2Y,
# T10YIE...) recouvraient le label du jour (DGS10 à 1 jour : AUC 0,95 ; SP500 : 1,00) et gonflaient le F1 moyen de l'application.
# `DEFAULT_TARGET_GROUPS` garde le groupe : c'est le CATALOGUE des séries (page Macro, exploration, variables croisées de
# `features/guida.py`) ; ce qui s'offre au lancement en est le catalogue privé de ces groupes (`webapp/forms.py::TARGET_GROUPS`).
NON_TARGET_GROUPS = (FRED_TARGET_GROUP,)
NON_TARGET_SOURCES = ("fred",)
NON_TARGET_MESSAGE = ("Les séries macro (FRED) ne sont plus des cibles : elles restent des variables d'entraînement "
                      "(page Macro). Choisis un actif coté.")
# Actifs cotés rétrogradés en variables d'entraînement (ADR 0035) : `{symbole: raison}`. Ils restent dans leur groupe du catalogue (leur
# page, leur historique) et entrent dans l'univers de variables de chaque autre run (`webapp/forms.universe_excluding`), mais ne s'offrent
# plus au lancement, leurs signaux ne sont plus suivis (fonds, signaux du jour, santé) et un nouveau run sur eux est refusé
# (`config/targets.py`). Liste de l'audit du 2026-12-04 (`docs/audits/univers-des-cibles-2026-12-04.md`), validée par Léon le même jour :
# doublons à plus de 0,99 de corrélation sur 5 ans (on garde le négociable, puis le plus long historique) et indices sans produit.
DEMOTED_TARGETS: dict[str, str] = {
    "BND": "doublon d'AGG, corrélation 0,996, historique plus court",
    "^BSESN": "doublon du Nifty 50 (^NSEI), corrélation 0,993",
    "^IXIC": "doublon du Nasdaq-100 (^NDX), corrélation 0,992, non négociable",
    "XLRE": "doublon de VNQ, corrélation 0,992, historique plus court",
    "^SOX": "doublon de l'ETF SMH, corrélation 0,991, indice non négociable",
    "^VIX9D": "le VIX sur 9 jours au lieu de 30, non négociable",
    "^VVIX": "volatilité du VIX, aucun produit négociable",
    "^VXD": "volatilité du Dow Jones, aucun produit négociable",
    "^SKEW": "risque de queue, aucun produit négociable",
}
DEMOTED_TARGET_MESSAGE = ("{symbol} n'est plus une cible ({reason}) : il reste une variable d'entraînement. Choisis un autre actif.")
# Séries inexploitables : plus publiées, ou dont l'historique est largement figé. Ni cible ni variable (une série figée est écartée par
# les portes de qualité). Mêmes effets qu'une rétrogradation pour les pages, mais dans les fonds le pilote automatique SUPPRIME les règles
# de ces cibles avec leurs ordres (`fund/autopilot.purge_dead_target_rules`) : des modèles entraînés sur des cours figés n'ont rien
# gagné ni perdu de réel, leur P&L et leurs frais sortent du fonds (décision de Léon, 2026-12-04). Vérifié sur le cache Yahoo le
# 2026-12-04 (`docs/audits/univers-des-cibles-2026-12-04.md`).
DEAD_TARGETS: dict[str, str] = {
    "MTF=F": "plus de cotation chez Yahoo depuis le 26/12/2025",
    "STLAP.PA": "1 600 clôtures identiques d'octobre 2014 à janvier 2021 : l'historique d'avant Stellantis n'est pas le sien",
    "ALI=F": "aluminium COMEX figé : 96 % de séances inchangées en 2018, jusqu'à 90 clôtures identiques",
    "HRC=F": "acier, contrat peu liquide : 20 à 38 % de séances inchangées chaque année",
}
DEAD_TARGET_MESSAGE = "{symbol} n'est plus une cible ({reason}). Choisis un autre actif."

DEFAULT_TARGET_GROUPS = {
    # Univers reduit (feature/universe-reduction) : commodites + macro + 4
    # actifs conserves explicitement (VIX, EUR/USD, S&P500, BTC). Ancien
    # univers (550 cibles, 13 groupes) retire -- aucune dependance technique
    # trouvee (UniverseConfig est un pool dynamique par run, "tout sauf la
    # cible", pas un graphe de dependances entre tickers precis ; verifie par
    # grep sur data/session_calendar.py et patrick/audit/degradation.py, cf. rapport de
    # cette phase). Les groupes retires en integralite : Actions France &
    # Europe (80), ETFs larges & style (31), ETFs sectoriels & thematiques
    # (27), Obligataire & taux ETFs (18), Matieres premieres & devises ETFs
    # (24), Volatilite (6), International ETFs pays (29), Actions
    # individuelles (182) -- 397 tickers, aucun n'etait une commodite future,
    # un macro FRED, ni l'un des 4 actifs conserves.
    "Indices": [
        ("^GSPC", "SP500_Price"),
        ("^VIX", "VIX_Price"),
    ],
    "Devises": [
        ("EURUSD=X", "EUR_USD"),
        # DX-Y.NYB (US Dollar Index) : ticker yfinance de l'ancien univers
        # (pre-reduction), reintroduit a la demande -- classe avec les devises
        # plutot qu'un nouveau groupe a une seule entree ; ne doit PAS aller
        # dans "Macro (FRED)" (source y serait a tort "fred").
        ("DX-Y.NYB", "USD_Index"),
    ],
    "Matières premières (futures)": [
        ("GC=F", "Gold_Futures"),
        ("SI=F", "Silver_Futures"),
        ("HG=F", "Copper_Futures"),
        ("CL=F", "WTI_Futures"),
        ("BZ=F", "Brent_Futures"),
        ("NG=F", "NatGas_Futures"),
        ("ZC=F", "Corn_Futures"),
        ("ZO=F", "Oats_Futures"),
        ("KE=F", "Wheat_KC_Futures"),
        ("ZR=F", "Rice_Futures"),
        ("ZS=F", "Soybeans_Futures"),
        ("GF=F", "FeederCattle_Futures"),
        ("HE=F", "LeanHogs_Futures"),
        ("LE=F", "LiveCattle_Futures"),
        ("CC=F", "Cocoa_Futures"),
        ("KC=F", "Coffee_Futures"),
        ("CT=F", "Cotton_Futures"),
        # LBS=F (lumber) removed 2026-09-26: Yahoo serves no quote since the
        # CME contract was replaced by LBR=F (2022), too short for the pool.
        ("OJ=F", "OrangeJuice_Futures"),
        ("SB=F", "Sugar_Futures"),
    ],
    "Crypto": [
        ("BTC-USD", "Bitcoin_Spot"),
    ],
    "Macro (FRED)": [
        ("BAMLC0A0CM", "IG_OAS"),
        ("BAMLC0A4CBBB", "BBB_OAS"),
        ("BAMLH0A0HYM2", "HY_OAS"),
        ("CPIAUCSL", "CPI"),
        ("CPILFESL", "Core_CPI"),
        ("DCOILBRENTEU", "Brent_Oil_FRED"),
        ("DCOILWTICO", "WTI_Oil_FRED"),
        ("DFF", "DFF"),
        ("DGS1", "US1Y_Rate"),
        ("DGS10", "US10Y_Rate"),
        ("DGS2", "US2Y_Rate"),
        ("DGS20", "US20Y_Rate"),
        ("DGS3", "US3Y_Rate"),
        ("DGS30", "US30Y_Rate"),
        ("DGS5", "US5Y_Rate"),
        ("DGS7", "US7Y_Rate"),
        # DTB1 (1-month bill) discontinued 2001-08-24: replaced on 2026-09-26 by
        # DTB4WK, the 4-week bill FRED still publishes daily. New label: a
        # different series must not reuse the old column name.
        ("DTB4WK", "US4W_Rate"),
        ("DTB3", "US3M_Rate"),
        ("DTB6", "US6M_Rate"),
        ("EFFR", "EFFR"),
        ("FEDFUNDS", "FedFunds"),
        ("GDP", "GDP"),
        ("INDPRO", "Industrial_Production"),
        ("NFCI", "NFCI"),
        # OILPRICE removed 2026-09-26: discontinued since 2013-07-01 (empty for
        # any later start date); oil stays covered by DCOILWTICO/DCOILBRENTEU.
        ("PAYEMS", "NonfarmPayrolls"),
        ("PCE", "PCE"),
        ("PCEPILFE", "Core_PCE"),
        ("RSAFS", "Retail_Sales"),
        ("SOFR", "SOFR_SecuredOIS"),
        ("SP500", "SP500_Level"),
        ("STLFSI4", "STLFSI4"),
        ("T10Y2Y", "T10Y2Y_Spread"),
        ("T10Y3M", "T10Y3M_Spread"),
        ("T10YIE", "T10Y_Inflation_Expectation"),
        ("T5YIE", "T5Y_Inflation_Expectation"),
        ("T5YIFR", "T5Y5Y_Inflation_Forward"),
        ("TEDRATE", "TED_Spread"),
        ("UMCSENT", "Michigan_Sentiment"),
        ("UNRATE", "Unemployment"),
        ("VIXCLS", "VIX"),
    ],
}

def _flatten_target_choices():
    out = []
    for group, items in DEFAULT_TARGET_GROUPS.items():
        src = "fred" if group == FRED_TARGET_GROUP else "yfinance"
        for sym, label in items:
            out.append((sym, label, src))
    return out


# (symbol, label, source) — "flattened" view of DEFAULT_TARGET_GROUPS, for any
# code that doesn't need the grouping (resolving a symbol's source, etc.)
DEFAULT_TARGET_CHOICES = _flatten_target_choices()

# "Large" universe automatically used to build features (no more manual ticker
# selection): union of everything available above, both yfinance and FRED side.
# The chosen target is removed from it when building the config (see
# webapp/forms.py) to avoid a ticker predicting itself.
DEFAULT_UNIVERSE_YF_TICKERS = [s for s, _, src in DEFAULT_TARGET_CHOICES if src == "yfinance"]
# FRED series used as FEATURES only, never offered as targets: the ECB deposit
# facility rate is a step function moved at policy meetings -- as a target
# almost every label would be "flat". It gives EUR/USD carry its euro leg
# (`features/guida.py::eurusd_carry_features`). FRED dates it on the EFFECTIVE
# date, after the announcement: a lag, never a look-ahead.
FEATURE_ONLY_FRED_SERIES = {"EUR_DFR_Rate": "ECBDFR"}

# Alignement des séries FRED pour tout NOUVEAU run : première publication d'ALFRED (`data/alfred.py`), repli sur FRED + date
# de publication estimée quand ALFRED ne couvre pas la série ou que la clé FRED_API_KEY manque. Les configurations déjà
# enregistrées ne sont pas concernées (voir `UniverseConfig.fred_point_in_time`).
DEFAULT_FRED_POINT_IN_TIME = "alfred"

# Extended FRED data (2026-10-07): series used for TRAINING ONLY -- never a
# target (the target dropdown only shows `DEFAULT_TARGET_GROUPS`). They are
# displayed on the /macro page, grouped by domain (`MACRO_PAGE_SECTIONS`
# below). Each id was checked against the FRED API
# (exists, still published, history back to 2008 at the latest) and its
# publication delay is in `data/publication_lag.py` (point-in-time alignment,
# no look-ahead); `tests/data/test_extended_fred_series.py` keeps the three tables
# (this one, `data/freshness.py`, `data/publication_lag.py`) in sync.
# Rejected on purpose: ICE BofA sub-indices (FRED serves 3 years of history
# only), EVZCLS (discontinued 2025-03), and anything already covered by a
# yfinance ticker (copper, natural gas, DXY, VIX itself).
#
# These columns go through the "macro" feature family only (level, return,
# vol, lags). The per-column families (technical, spike, vol_models,
# long_cycle) skip them -- `MACRO_ONLY_COLUMNS` -- since EGARCH/Kalman on a
# monthly step series is meaningless and ~50 more columns would otherwise
# double the parametric build time.
MACRO_ONLY_FRED_SERIES = {
    # Labor
    "Participation_Rate": "CIVPART",
    "Employment_Population_Ratio": "EMRATIO",
    "U6_Unemployment": "U6RATE",
    "Avg_Hourly_Earnings": "AHETPI",
    "Avg_Weekly_Hours_Manufacturing": "AWHMAN",
    "Avg_Unemployment_Duration": "UEMPMEAN",
    "Job_Openings": "JTSJOL",
    "Initial_Jobless_Claims": "ICSA",
    "Continued_Jobless_Claims": "CCSA",
    # Prices and inflation expectations
    "CPI_Energy": "CPIENGSL",
    "CPI_Food": "CPIUFDSL",
    "CPI_Medical": "CPIMEDSL",
    "CPI_Shelter": "CUSR0000SAH1",
    "Sticky_CPI": "STICKCPIM159SFRBATL",
    "PPI_All_Commodities": "PPIACO",
    "PCE_Price_Index": "PCEPI",
    "Michigan_Inflation_Expectation": "MICH",
    "US_Gasoline_Price": "GASREGW",
    # Income, activity, housing
    "Saving_Rate": "PSAVERT",
    "Real_Disposable_Income": "DSPIC96",
    "Real_GDP": "GDPC1",
    "Real_GDP_Growth": "A191RL1Q225SBEA",
    "Housing_Starts": "HOUST",
    "Building_Permits": "PERMIT",
    "Durable_Goods_Orders": "DGORDER",
    "Mfg_New_Orders": "AMTMNO",
    "Capacity_Utilization": "TCU",
    "Industrial_Production_Mfg": "IPMAN",
    "Vehicle_Sales": "TOTALSA",
    "Case_Shiller_Home_Prices": "CSUSHPINSA",
    "Chicago_Fed_Activity": "CFNAI",
    # Money and liquidity
    "M2_Money_Supply": "M2SL",
    "Fed_Total_Assets": "WALCL",
    "Treasury_General_Account": "WTREGEN",
    "Bank_Reserves": "WRESBAL",
    "Commercial_Industrial_Loans": "TOTCI",
    # Rates and credit
    "US10Y_Real_Rate": "DFII10",
    "US5Y_Real_Rate": "DFII5",
    "Moodys_Aaa_Yield": "DAAA",
    "Moodys_Baa_Yield": "DBAA",
    "Aaa_10Y_Spread": "AAA10Y",
    "Baa_10Y_Spread": "BAA10Y",
    "T10Y_FedFunds_Spread": "T10YFF",
    "T5Y_FedFunds_Spread": "T5YFF",
    "Prime_Rate": "DPRIME",
    "Mortgage_30Y_Rate": "MORTGAGE30US",
    "Mortgage_15Y_Rate": "MORTGAGE15US",
    "Germany_10Y_Yield": "IRLTLT01DEM156N",
    # Euro area (2026-10-30): sovereign yields (the Italy / France spreads over Germany are the euro stress gauge), HICP inflation,
    # real GDP, German unemployment and the ECB main refinancing rate (the deposit rate is the feature-only `EUR_DFR_Rate`).
    "France_10Y_Yield": "IRLTLT01FRM156N",
    "Italy_10Y_Yield": "IRLTLT01ITM156N",
    "Euro_HICP": "CP0000EZ19M086NEST",
    "Euro_Real_GDP": "CLVMNACSCAB1GQEA19",
    "Germany_Unemployment": "LRHUTTTTDEM156S",
    "ECB_MRO_Rate": "ECBMRRFR",
    "Japan_10Y_Yield": "IRLTLT01JPM156N",
    "UK_10Y_Yield": "IRLTLT01GBM156N",
    # Financial conditions and volatility indices
    "NFCI_Risk": "NFCIRISK",
    "NFCI_Credit": "NFCICREDIT",
    "NFCI_Leverage": "NFCILEVERAGE",
    "Nasdaq_Vol_VXN": "VXNCLS",
    "Russell2000_Vol_RVX": "RVXCLS",
    "Oil_Vol_OVX": "OVXCLS",
    "Gold_Vol_GVZ": "GVZCLS",
    # Exchange rates (Fed H.10)
    "USD_JPY": "DEXJPUS",
    "GBP_USD": "DEXUSUK",
    "USD_CNY": "DEXCHUS",
    "USD_CHF": "DEXSZUS",
    "USD_CAD": "DEXCAUS",
}
MACRO_ONLY_COLUMNS = frozenset(MACRO_ONLY_FRED_SERIES)

# /macro page layout: sections by domain, most important first (the headline
# indicators open the page, then each domain in decreasing order of weight;
# inside a section, series are ordered the same way). Every FRED series of the
# universe -- targetable ("Macro (FRED)" group), feature-only or macro-only --
# appears in exactly one section, listed by FRED id
# (`tests/data/test_extended_fred_series.py` enforces it). Display only: being
# listed here never makes a series a target.
MACRO_PAGE_SECTIONS: list[tuple[str, list[str]]] = [
    ("key", ["GDP", "A191RL1Q225SBEA", "UNRATE", "PAYEMS", "CPIAUCSL", "PCEPILFE",
             "FEDFUNDS", "DGS10", "T10Y2Y", "VIXCLS"]),
    ("growth", ["GDPC1", "INDPRO", "IPMAN", "TCU", "CFNAI", "DGORDER", "AMTMNO"]),
    ("labor", ["ICSA", "U6RATE", "JTSJOL", "EMRATIO", "CIVPART", "AHETPI", "CCSA", "AWHMAN", "UEMPMEAN"]),
    ("inflation", ["CPILFESL", "PCEPI", "PPIACO", "CPIENGSL", "CPIUFDSL", "CUSR0000SAH1", "CPIMEDSL",
                   "STICKCPIM159SFRBATL", "MICH", "T10YIE", "T5YIE", "T5YIFR"]),
    ("policy", ["DFF", "EFFR", "SOFR", "DPRIME", "ECBDFR", "DTB4WK", "DTB3", "DTB6"]),
    ("curve", ["DGS2", "DGS5", "DGS30", "T10Y3M", "DGS1", "DGS3", "DGS7", "DGS20", "T10YFF", "T5YFF",
               "DFII10", "DFII5"]),
    ("credit", ["BAMLH0A0HYM2", "BAMLC0A0CM", "BAMLC0A4CBBB", "NFCI", "STLFSI4", "BAA10Y", "AAA10Y",
                "DBAA", "DAAA", "NFCIRISK", "NFCICREDIT", "NFCILEVERAGE", "TEDRATE"]),
    ("consumption", ["RSAFS", "PCE", "UMCSENT", "PSAVERT", "DSPIC96", "TOTALSA"]),
    ("housing", ["HOUST", "PERMIT", "CSUSHPINSA", "MORTGAGE30US", "MORTGAGE15US"]),
    ("liquidity", ["M2SL", "WALCL", "WRESBAL", "WTREGEN", "TOTCI"]),
    ("markets", ["SP500", "VXNCLS", "RVXCLS", "OVXCLS", "GVZCLS"]),
    ("commodities", ["DCOILWTICO", "DCOILBRENTEU", "GASREGW"]),
    ("international", ["DEXJPUS", "DEXUSUK", "DEXCHUS", "DEXSZUS", "DEXCAUS", "IRLTLT01JPM156N", "IRLTLT01GBM156N"]),
    ("euro", ["IRLTLT01DEM156N", "IRLTLT01FRM156N", "IRLTLT01ITM156N", "CP0000EZ19M086NEST", "CLVMNACSCAB1GQEA19",
              "LRHUTTTTDEM156S", "ECBMRRFR"]),
]
MACRO_DISPLAY_IDS = frozenset(sid for _, ids in MACRO_PAGE_SECTIONS for sid in ids)


def macro_page_sections() -> list[tuple[str, list[tuple[str, str]]]]:
    """`MACRO_PAGE_SECTIONS` with each FRED id paired with its column label:
    `[(section_key, [(fred_id, label), ...]), ...]`."""
    labels = {sym: label for sym, label in DEFAULT_TARGET_GROUPS[FRED_TARGET_GROUP]}
    labels.update({sid: label for label, sid in {**FEATURE_ONLY_FRED_SERIES, **MACRO_ONLY_FRED_SERIES}.items()})
    return [(key, [(sid, labels[sid]) for sid in ids]) for key, ids in MACRO_PAGE_SECTIONS]

DEFAULT_UNIVERSE_FRED_SERIES = {
    **{label: s for s, label, src in DEFAULT_TARGET_CHOICES if src == "fred"},
    **FEATURE_ONLY_FRED_SERIES,
    **MACRO_ONLY_FRED_SERIES,
}
