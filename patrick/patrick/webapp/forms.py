"""HTML form <-> `RunConfig` translation -- replaces manual YAML editing. No
constraint enforced by `RunConfig` itself (a pydantic schema with no bounds
or validators, per exploration), so basic checks (non-empty lists...) are
done here, before `model_validate`, to avoid a run starting with an empty
grid.

`VOL_MODEL_LABELS` and the `errors` validation strings below stay in French,
matching the rest of the French-language product surface (form labels,
error messages shown directly in the web UI)."""
from __future__ import annotations

import datetime
import re
from pathlib import Path

from patrick.config import crypto_context as CC
from patrick.config import defaults as D
from patrick.config import equity_context as EC
from patrick.config import universe_extension as UX
from patrick.config.targets import (
    min_history_years_for,
    withdrawn_message,
    withdrawn_symbols,
)
from patrick.features import kalman_variants
from patrick.features.benchmark import BenchmarkError, resolve_benchmark
from patrick.validation import feasibility, history_length

# Equities are selectable as a run's TARGET like every other symbol of the verified extended universe
# (config/universe_extension.py), but not merged into D.DEFAULT_UNIVERSE_YF_TICKERS: no run's default FEATURE pool
# ever gains an equity column just because a stock exists. A stock target gets its own market-context tickers
# instead (`universe_excluding`, `config/equity_context.py`).
TARGET_SOURCE_BY_SYMBOL = {sym: src for sym, _, src in D.DEFAULT_TARGET_CHOICES}
# Roadmap bloc 4: verified extended universe (config/universe_extension.py), targets only.
TARGET_SOURCE_BY_SYMBOL.update({sym: src for sym, _, src in UX.extended_target_choices()})

_SLUG_RE = re.compile(r"[^A-Za-z0-9]+")


def slug_target(symbol: str) -> str:
    """`^VIX` -> `VIX`, `EURUSD=X` -> `EURUSD_X`, `000001.SS` -> `000001_SS`
    -- derives a safe run name/output directory (no special characters)
    from a target symbol."""
    return _SLUG_RE.sub("_", symbol).strip("_")




def universe_excluding(target_symbol: str, scope: str = "extended") -> tuple[list[str], dict[str, str]]:
    """The feature universe is always "everything we have" (no more manual
    ticker/source selection) -- except the target itself, so it isn't fed
    back in as an input feature (trivial leak). Since 2026-10-23 the web form
    ALWAYS uses `scope="extended"` (no choice left): the default universe
    plus the verified feature candidates of `universe_extension`.
    `scope="default"` stays reachable from code (tests, YAML-free callers)."""
    base = UX.extended_candidate_yf_tickers() if scope == "extended" else D.DEFAULT_UNIVERSE_YF_TICKERS
    yf_tickers = [t for t in base if t != target_symbol]
    # A stock target also gets the indices it is compared with (`config/equity_context.py`): its home index and, in Europe, the
    # national indices behind the euro-area composite. Nothing is added for any other target.
    yf_tickers += [t for t in EC.context_tickers(target_symbol) if t not in yf_tickers]
    # A crypto-class target gets Bitcoin, Ether and the Nasdaq (`config/crypto_context.py`), and the form's universe gets the assets demoted
    # from targets to features (ADR 0035: "retiré des cibles" never means "retiré des données d'entraînement"); the schema's default pool
    # (`scope="default"`) stays as it is.
    yf_tickers += [t for t in CC.context_tickers(target_symbol) if t not in yf_tickers]
    if scope == "extended":
        yf_tickers += [t for t in D.DEMOTED_TARGETS if t != target_symbol and t not in yf_tickers]
    fred_series = {k: v for k, v in D.DEFAULT_UNIVERSE_FRED_SERIES.items() if v != target_symbol}
    return yf_tickers, fred_series


def default_config_dict(family: str = "ml") -> dict:
    """Configuration de départ du formulaire. `family="dl"` : réseaux de neurones (MLP + GRU), échantillonneur « none » (obligatoire pour
    les modèles à fenêtre), grille de variables plus étroite et réglage Optuna allégé ; tout le reste est celui du machine learning."""
    cfg = _default_ml_config_dict()
    if family == "dl":
        cfg["name"] = "mon_run_dl"
        cfg["output"]["dir"] = "runs/mon_run_dl"
        cfg["sampler"] = {"candidates": ["none"]}
        cfg["selection"].update({"n_features_grid": [8, 12], "screening_mode": "total_window", "screening_finalists_per_group": 1})
        cfg["models"] = {"algos": list(D.DEFAULT_DL_ALGOS), "deep": dict(D.DEFAULT_DEEP),
                         "calibration": D.DEFAULT_FORM_CALIBRATION, "calibration_method": D.DEFAULT_FORM_CALIBRATION_METHOD,
                         "stacking": D.DEFAULT_STACKING_ENABLED}
        cfg["tuning"].update({"enabled": True, "top_k": 1, "n_trials": 15, "cv_splits": 3})
    return cfg


def _default_ml_config_dict() -> dict:
    target_symbol = "^VIX"
    yf_tickers, fred_series = universe_excluding(target_symbol)
    return {
        "name": "mon_run",
        "objective": {
            "target_symbol": target_symbol,
            "target_source": TARGET_SOURCE_BY_SYMBOL.get(target_symbol, "yfinance"),
            "horizons": list(D.DEFAULT_HORIZONS),
            "flat_thr": D.DEFAULT_FLAT_THR,
            "regimes": list(D.DEFAULT_REGIMES),
        },
        "universe": {
            "yf_tickers": yf_tickers,
            "fred_series": fred_series,
            "start_date": "2000-01-01",
            "yf_coverage": 0.85,
            "fred_point_in_time": D.DEFAULT_FRED_POINT_IN_TIME,
        },
        "data_quality": {
            "enabled": True,
            "max_frozen_run": D.DEFAULT_QUALITY_MAX_FROZEN_RUN,
            "max_gap_bdays": D.DEFAULT_QUALITY_MAX_GAP_BDAYS,
            "max_robust_z": D.DEFAULT_QUALITY_MAX_ROBUST_Z,
            "max_universe_exclusion_frac": D.DEFAULT_QUALITY_MAX_UNIVERSE_EXCLUSION_FRAC,
            "min_history_years": D.DEFAULT_MIN_HISTORY_YEARS,
            "window_years": D.DEFAULT_QUALITY_WINDOW_YEARS,
        },
        "features": {
            "families": list(D.DEFAULT_FEATURE_FAMILIES),
            "vol_models": list(D.DEFAULT_VOL_MODELS),
            "interact_top_base": 40,
            "interact_top_pairs": 20,
            "interact_final_n": 30,
            "pool_prefilter": D.DEFAULT_POOL_PREFILTER,
            "enable_equity_context_features": D.DEFAULT_ENABLE_EQUITY_CONTEXT_FEATURES,
            "enable_crypto_context_features": D.DEFAULT_ENABLE_CRYPTO_CONTEXT_FEATURES,
            "enable_cross_market_features": D.DEFAULT_ENABLE_CROSS_MARKET_FEATURES,
            "enable_calendar_features": D.DEFAULT_ENABLE_CALENDAR_FEATURES,
            "technical_lookbacks": {
                "returns_windows": list(D.DEFAULT_RETURNS_WINDOWS),
                "zscore_windows": list(D.DEFAULT_ZSCORE_WINDOWS),
                "ma_ratio_windows": list(D.DEFAULT_MA_RATIO_WINDOWS),
                "rolling_vol_windows": list(D.DEFAULT_ROLLING_VOL_WINDOWS),
                "ohlc_vol_windows": list(D.DEFAULT_OHLC_VOL_WINDOWS),
            },
        },
        "validation": {
            "scheme": "walkforward",
            "n_groups": D.DEFAULT_CPCV_N_GROUPS,
            "k_test_groups": D.DEFAULT_CPCV_K_TEST_GROUPS,
            "n_wf_folds": D.DEFAULT_N_WF_FOLDS,
            "min_train_frac": D.DEFAULT_MIN_TRAIN_FRAC,
            "purge": D.DEFAULT_PURGE_ENABLED,
            "embargo_enabled": D.DEFAULT_EMBARGO_ENABLED,
            "embargo_bars": D.DEFAULT_EMBARGO_BARS,
            "min_train_rows": 100,
            "min_test_rows": 20,
            "holdout_months": D.DEFAULT_HOLDOUT_MONTHS,
            "regime_detection_enabled": D.DEFAULT_REGIME_DETECTION_ENABLED,
            "regime_threshold_mode": D.DEFAULT_REGIME_THRESHOLD_MODE,
            "regime_threshold_values": list(D.DEFAULT_REGIME_THRESHOLD_VALUES),
            "regime_method": "terciles",
            "label_method": "horizon",
        },
        "selection": {
            "method": D.DEFAULT_SELECTION_METHOD,
            "n_features_grid": list(D.DEFAULT_N_FEATURES_GRID),
            "shap_sample": D.DEFAULT_SHAP_SAMPLE,
            # Default exploration logic (2026-10-02): every candidate fitted ONCE and scored on the whole
            # out-of-sample window, then ONLY the best candidate of each horizon on the walk-forward folds
            # (and on Optuna, `top_k=1`). The schema default stays exhaustive: CLI/YAML runs and the golden
            # master are unchanged.
            "screening_mode": "total_window",
            "screening_finalists_per_group": 1,
            "track_stability": True,
        },
        "sampler": {"candidates": list(D.DEFAULT_SAMPLER)},
        "sampling": {"uniqueness_weights": True},
        "models": {
            "algos": list(D.DEFAULT_ML_ALGOS),
            "calibration": D.DEFAULT_FORM_CALIBRATION,
            "calibration_method": D.DEFAULT_FORM_CALIBRATION_METHOD,
            "stacking": D.DEFAULT_STACKING_ENABLED,
        },
        "tuning": {
            "enabled": D.DEFAULT_TUNING_ENABLED,
            "top_k": D.DEFAULT_TUNING_TOP_K,
            "n_trials": D.DEFAULT_TUNING_N_TRIALS,
            "cv_splits": D.DEFAULT_TUNING_CV_SPLITS,
            "optuna_select_top_k_per_horizon": D.DEFAULT_TUNING_OPTUNA_SELECT_TOP_K_PER_HORIZON,
        },
        "output": {"dir": "runs/mon_run", "seed": D.DEFAULT_SEED},
    }


ALL_FEATURE_FAMILIES = ["technical", "interactions", "spike", "vol_models", "macro", "long_cycle", "realized_moments", "jumps", "overnight", "amihud",
                        "permutation_entropy", "dispersion", "variance_premium", "wavelets"]
ALL_SAMPLERS = ["SMOTE", "BorderlineSMOTE", "ADASYN", "SMOTETomek", "SMOTEENN", "none"]
ALL_ALGOS = list(D.ALL_ML_ALGOS) + list(D.LINEAR_ALGOS)      # I1 : la référence linéaire est proposée, jamais cochée par défaut
ALL_DL_ALGOS = list(D.ALL_DL_ALGOS)
ALL_VOL_MODELS = list(D.ALL_VOL_MODELS)
# Phase 1 (feature/expanded-horizons): the multi-select in index.html now
# offers every candidate horizon (`D.SELECTABLE_HORIZONS` = the original
# short DEFAULT_HORIZONS + moderate 15/20/30j + long 252/504/756j), not only
# `DEFAULT_HORIZONS` (which stays the actual pipeline default preselection,
# unchanged). A horizon infeasible for the currently selected target(s) is
# disabled client-side (`/api/horizon-feasibility`, `app.js`) and rejected
# server-side regardless (`build_config_dict` below) -- never a fixed
# "exhaustive set the pipeline can process" the way it used to be.
ALL_HORIZONS = list(D.SELECTABLE_HORIZONS)
# CHANTIER (feature/equity-asset-class): equity choices/group appended
# (never merged into D.DEFAULT_TARGET_GROUPS itself, see
# TARGET_SOURCE_BY_SYMBOL's comment above) -- keeps
# `test_universe_matches_exactly_the_reduced_target_set` (asserting on
# `D.DEFAULT_TARGET_GROUPS` directly) unaffected by this new group.
TARGET_CHOICES = list(D.DEFAULT_TARGET_CHOICES) + UX.extended_target_choices()
# Catalogue de TOUTES les séries connues (page Macro, exploration statistique) ; `TARGET_GROUPS` n'en garde que ce qu'on peut
# prédire : les séries macro (FRED) n'y sont plus (`config/defaults.py::NON_TARGET_GROUPS`).
CATALOGUE_GROUPS = UX.all_target_groups()
# Les actifs rétrogradés en variables et les séries mortes (ADR 0035, `config/targets.withdrawn_symbols`) en sont retirés aussi ; ils
# restent dans `CATALOGUE_GROUPS`.
TARGET_GROUPS = {group: [item for item in items if item[0] not in withdrawn_symbols()]
                 for group, items in CATALOGUE_GROUPS.items() if group not in D.NON_TARGET_GROUPS}
# Groupes réunis dans les listes de lancement : « Crypto » ne contenait que le bitcoin, les 27 autres étaient bien plus bas dans la liste.
# Affichage seulement : les noms internes restent séparés (ils sont enregistrés dans les réglages des fonds).
PICKER_MERGED_GROUPS = {"Crypto (majeures)": "Crypto"}


def picker_groups(groups: dict[str, list]) -> dict[str, list]:
    """`groups` tel qu'une liste de lancement le montre : les groupes de `PICKER_MERGED_GROUPS` rejoignent leur groupe d'accueil."""
    out: dict[str, list] = {}
    for group, items in groups.items():
        out.setdefault(PICKER_MERGED_GROUPS.get(group, group), []).extend(items)
    return out


def class_min_years() -> dict[str, int]:
    """`{cible: années}` pour les cibles dont la classe a son propre historique minimal par défaut (`min_history_years_for`)."""
    return {sym: years for items in TARGET_GROUPS.values() for sym, _ in items
            if (years := min_history_years_for(sym)) != D.DEFAULT_MIN_HISTORY_YEARS}


# Phase 3 (feature/hyperparams-lookbacks): (field, French label) pairs
# driving the "Lookbacks technical" section of `index.html` -- one
# comma-separated `<input>` per `features/technical.py` function, same
# convention as `n_features_grid` (`_int_list` below, supports `lo-hi`
# ranges too). Order matters for the template's rendering only.
TECHNICAL_LOOKBACK_FIELDS = [
    ("returns_windows", "Lookbacks rendements"),
    ("zscore_windows", "Lookbacks z-score"),
    ("ma_ratio_windows", "Lookbacks moyenne mobile"),
    ("rolling_vol_windows", "Lookbacks volatilité (rolling)"),
    ("ohlc_vol_windows", "Lookbacks volatilité OHLC"),
]

VOL_MODEL_LABELS = {
    "egarch": "EGARCH (vol. conditionnelle)",
    "kalman": "Filtre de Kalman (niveau filtré)",
    "kalman_em": "Kalman, covariances par EM (lent : ~5 à 20 s par série et par pli)",
    "hmm": "HMM (proba. de régime stress)",
    "heston_proxy": "Proxy Heston (mean-reversion vol.)",
    "vrp_proxy": "Proxy VRP (prime de risque de variance)",
    "ar": "AR (autorégressif)",
    "ma": "MA (moyenne mobile)",
    "arma": "ARMA",
    "arima": "ARIMA",
    "gjr": "GJR-GARCH (levier)",
    "aparch": "APARCH (levier, puissance estimée)",
    "har": "HAR-RV (mémoire 1, 5 et 22 jours)",
}


# (clé de `D.DEFAULT_DEEP`, libellé FR du formulaire) -- champs HTML `dl_<clé>`.
DEEP_FIELD_LABELS: dict[str, str] = {
    "hidden_size": "Taille cachée", "n_layers": "Couches", "dropout": "Dropout", "lookback": "Fenêtre (lookback)",
    "epochs": "Époques maximum", "batch_size": "Taille de lot", "learning_rate": "Taux d'apprentissage",
    "weight_decay": "Décroissance des poids", "patience": "Patience (arrêt anticipé)", "val_fraction": "Fraction de validation",
    "grad_clip": "Coupure du gradient", "class_weight": "Pondération des classes", "n_seeds": "Réseaux moyennés (graines)",
    "device": "Appareil de calcul", "n_heads": "Têtes d'attention", "kernel_size": "Taille du noyau (CNN1D)", "threads": "Fils de calcul",
}
_DEEP_INT_KEYS = ("hidden_size", "n_layers", "lookback", "epochs", "batch_size", "patience", "n_seeds", "n_heads", "kernel_size", "threads")
_DEEP_FLOAT_KEYS = ("dropout", "learning_rate", "weight_decay", "val_fraction", "grad_clip")


def _parse_deep(form, errors: list[str]) -> dict:
    """Lit les champs `dl_<réglage>` en `models.deep`. Un champ absent prend son défaut (`D.DEFAULT_DEEP`) ; une valeur invalide ou hors
    de `D.DEEP_BOUNDS` ajoute une erreur précise et retombe sur le défaut de CE champ seulement (même convention que le reste du formulaire)."""
    out: dict = {}
    for key, default in D.DEFAULT_DEEP.items():
        label = DEEP_FIELD_LABELS[key]
        raw = form.get(f"dl_{key}")
        if raw is None or str(raw).strip() == "":
            out[key] = default
            continue
        raw = str(raw).strip().replace(",", ".")
        try:
            if key in _DEEP_INT_KEYS:
                value: object = int(raw)
            elif key in _DEEP_FLOAT_KEYS:
                value = float(raw)
            else:
                value = raw
        except ValueError:
            errors.append(f"« {label} » : valeur numérique invalide.")
            out[key] = default
            continue
        if key == "class_weight" and value not in D.DEEP_CLASS_WEIGHTS or key == "device" and value not in D.DEEP_DEVICES:
            errors.append(f"« {label} » : choix invalide.")
            value = default
        elif key in D.DEEP_BOUNDS:
            lo, hi = D.DEEP_BOUNDS[key]
            if not lo <= value <= hi:
                errors.append(f"« {label} » doit être compris entre {lo:g} et {hi:g}.")
                value = default
        out[key] = value
    return out


def _split_list(raw: str) -> list[str]:
    if not raw:
        return []
    parts = raw.replace("\n", ",").split(",")
    return [p.strip() for p in parts if p.strip()]


def _int_list(raw: str) -> list[int]:
    out = []
    for tok in _split_list(raw):
        if "-" in tok and tok.count("-") == 1:
            lo, hi = tok.split("-")
            out.extend(range(int(lo.strip()), int(hi.strip()) + 1))
        else:
            out.append(int(tok))
    return out


def _parse_user_series(form, errors: list[str]) -> dict[str, int]:
    """Fichiers importés cochés (IM18) et leur délai de publication, obligatoire : jamais de valeur supposée."""
    out = {}
    for key in form.getlist("user_series"):
        raw = str(form.get(f"user_lag_{key}") or "").strip()
        if not raw.isdigit() or not 1 <= int(raw) <= 400:
            errors.append(f"« Délai de publication de {key} » : nombre de jours ouvrés obligatoire, entre 1 et 400.")
            continue
        out[key] = int(raw)
    return out


def _user_files(chosen: dict) -> list[dict]:
    """Les fichiers importés à proposer dans le formulaire ; décochés sauf si le run relancé les utilisait."""
    from patrick.data import user_series
    from patrick.data.store import DataStore
    try:
        files = user_series.available(DataStore())
    except (OSError, ValueError):                # dossier de données indisponible : le formulaire s'ouvre quand même
        files = []
    return [{**f, "checked": f["key"] in chosen, "lag": chosen.get(f["key"], "")} for f in files]


def _checked(form, name: str) -> bool:
    return form.get(name) in ("on", "true", "1")


def validate_output_dir(raw: str, errors: list[str]) -> bool:
    """Security -- `output_dir` (web form) becomes `RunConfig.output.dir`
    and then reaches `os.makedirs(config.output.dir, ...)` downstream
    (`pipeline/engine.py`, `worker.py`)
    with no validation at all. This is a local single-user tool (see
    `tracking/db.py`'s module docstring; `PATRICK_DB_PATH`/
    `PATRICK_STORE_ROOT` already accept an arbitrary absolute path the same
    way, by design), and an explicit absolute path is an intentional,
    already-tested feature of this field
    (`tests/webapp/test_webapp_forms.py::test_build_config_dict_respects_explicit_output_dir`,
    `tests/webapp/test_webapp_smoke.py::test_batch_submit_queues_one_job_per_target`
    both submit an absolute `tmp_path`-based `output_dir` and expect it
    honored verbatim) -- restricting `output_dir` to a single allowed root
    would break that already-tested, intended behavior. The real, narrower
    risk closed here: a relative `..` component that silently escapes the
    intended `runs/` folder, and an embedded NUL byte (OS-level path
    truncation/injection). Returns False and appends a precise error to
    `errors` when rejected."""
    if not raw:
        return True
    if "\x00" in raw or ".." in Path(raw).parts:
        errors.append(
            "« Répertoire de sortie » : chemin invalide (remontée de répertoire « .. » "
            "ou caractère interdit).")
        return False
    return True


def _parse_numeric_fields(form, specs: list[tuple[str, str, object, type]],
                           errors: list[str], invalid_msg: str) -> dict:
    """Parses each `(field_name, label, default, caster)` in `specs`
    independently: an invalid value on ONE field falls back to only that
    field's own default and appends ONE precise error naming it -- unlike a
    single `try/except` wrapping every field, where one bad value silently
    resets ALL of them to their defaults with no indication of which value
    actually failed (see `build_config_dict`'s float/int blocks, the bug
    this replaces)."""
    out: dict[str, object] = {}
    for field_name, label, default, caster in specs:
        try:
            out[field_name] = caster(form.get(field_name, default))
        except (TypeError, ValueError):
            errors.append(f"« {label} » : {invalid_msg}")
            out[field_name] = default
    return out


def _parse_optuna_bounds(form, errors: list[str], dl_algos: tuple[str, ...] | list[str] = ()) -> dict:
    """Phase 1 (feature/hyperparams-ui): reads the "Bornes Optuna" section
    (`index.html`, fields named `ob__{algo}__{param}__low`/`__high`) into
    `{algo: {param: [low, high]}}` (see `RunConfig.tuning.optuna_bounds`,
    `tuning/optuna_runner.py::suggest_params`). A field absent from `form`
    (old form submission, or a test's minimal `FormData`) falls back to
    `D.DEFAULT_OPTUNA_BOUNDS[algo][param]` -- unmodified behavior. Any
    invalid value (non-numeric, low >= high, or outside the sanity envelope
    declared in `D.OPTUNA_PARAM_SPECS[algo][param]`) appends a precise error
    and falls back to the default for that single (algo, param) pair rather
    than failing the whole form."""
    out: dict[str, dict[str, list[float]]] = {}
    # Réseaux de neurones : leurs bornes ne sont écrites que pour les algos choisis (jamais dans la config d'un run de machine learning).
    specs = {**D.OPTUNA_PARAM_SPECS, **{a: D.DL_OPTUNA_PARAM_SPECS[a] for a in dl_algos if a in D.DL_OPTUNA_PARAM_SPECS}}
    defaults = {**D.DEFAULT_OPTUNA_BOUNDS, **D.DL_DEFAULT_OPTUNA_BOUNDS}
    for algo, params in specs.items():
        out[algo] = {}
        for param, spec in params.items():
            default_lo, default_hi = defaults[algo][param]
            raw_lo = form.get(f"ob__{algo}__{param}__low")
            raw_hi = form.get(f"ob__{algo}__{param}__high")
            if (raw_lo is None or str(raw_lo).strip() == "") and \
               (raw_hi is None or str(raw_hi).strip() == ""):
                out[algo][param] = [default_lo, default_hi]
                continue
            label = f"Bornes Optuna {algo}.{param}"
            try:
                lo = float(raw_lo) if raw_lo not in (None, "") else default_lo
                hi = float(raw_hi) if raw_hi not in (None, "") else default_hi
            except ValueError:
                errors.append(f"« {label} » : valeur numérique invalide.")
                out[algo][param] = [default_lo, default_hi]
                continue
            if lo >= hi:
                errors.append(f"« {label} » : le minimum doit être strictement inférieur au maximum.")
                out[algo][param] = [default_lo, default_hi]
                continue
            allowed_lo, allowed_hi = spec["min_allowed"], spec["max_allowed"]
            if not (allowed_lo <= lo <= allowed_hi) or not (allowed_lo <= hi <= allowed_hi):
                errors.append(
                    f"« {label} » : hors de la plage autorisée [{allowed_lo}, {allowed_hi}].")
                out[algo][param] = [default_lo, default_hi]
                continue
            out[algo][param] = [int(lo), int(hi)] if spec["type"] == "int" else [lo, hi]
    return out


def _parse_technical_lookbacks(form, errors: list[str]) -> dict:
    """Phase 3 (feature/hyperparams-lookbacks): reads the "Lookbacks
    technical" section (`index.html`, fields named
    `tl__{returns_windows|zscore_windows|ma_ratio_windows|
    rolling_vol_windows|ohlc_vol_windows}`) into
    `{field: [int, ...]}` (see `RunConfig.features.technical_lookbacks`,
    `features/technical.py::build_technical_features`). A field absent from
    `form` (old form submission, or a test's minimal `FormData`) falls back
    to `D.DEFAULT_*_WINDOWS` -- unmodified behavior, exactly like
    `_parse_optuna_bounds` above. Any invalid value (non-numeric, empty
    list, or a window outside `D.TECHNICAL_LOOKBACK_BOUNDS[field]`) appends
    a precise error and falls back to the default for that single field
    rather than failing the whole form -- `pipeline/engine.py::
    _sanitize_lookback_windows` is a second, defensive line for the
    YAML/CLI path this form never sees."""
    defaults = {
        "returns_windows": D.DEFAULT_RETURNS_WINDOWS,
        "zscore_windows": D.DEFAULT_ZSCORE_WINDOWS,
        "ma_ratio_windows": D.DEFAULT_MA_RATIO_WINDOWS,
        "rolling_vol_windows": D.DEFAULT_ROLLING_VOL_WINDOWS,
        "ohlc_vol_windows": D.DEFAULT_OHLC_VOL_WINDOWS,
    }
    out: dict[str, list[int]] = {}
    for field, label in TECHNICAL_LOOKBACK_FIELDS:
        raw = form.get(f"tl__{field}")
        if raw is None or str(raw).strip() == "":
            out[field] = list(defaults[field])
            continue
        try:
            windows = _int_list(raw)
        except ValueError:
            errors.append(f"« {label} » : liste d'entiers invalide.")
            out[field] = list(defaults[field])
            continue
        if not windows:
            errors.append(f"« {label} » ne peut pas être vide.")
            out[field] = list(defaults[field])
            continue
        bounds = D.TECHNICAL_LOOKBACK_BOUNDS[field]
        invalid = [w for w in windows if not (bounds["min_allowed"] <= w <= bounds["max_allowed"])]
        if invalid:
            errors.append(
                f"« {label} » : valeur(s) {invalid} hors de la plage autorisée "
                f"[{bounds['min_allowed']}, {bounds['max_allowed']}].")
            out[field] = list(defaults[field])
            continue
        out[field] = windows
    return out


def _parse_choices(form, errors: list[str]) -> dict[str, list]:
    """Listes à choix multiples du formulaire, chacune non vide."""
    def _require_non_empty(lst: list, label: str) -> list:
        if not lst:
            errors.append(f"« {label} » ne peut pas être vide.")
        return lst

    # Native `<select multiple name="horizons">` (index.html): HTML forms
    # submit multi-selects as several values repeated under the same key,
    # exactly like `families`/`algos`/`sampler_candidates` below --
    # `form.getlist`, not `form.get` (which would silently keep only the
    # first selected horizon).
    horizons = _require_non_empty(
        [int(h) for h in form.getlist("horizons") if str(h).strip()], "Horizons")
    regimes = _require_non_empty(_split_list(form.get("regimes", "GLOBAL")), "Régimes")
    families = _require_non_empty(form.getlist("families"), "Familles de features")
    vol_models = form.getlist("vol_models")
    if "vol_models" in families:
        vol_models = _require_non_empty(vol_models, "Modèles de volatilité")
    n_features_grid = _require_non_empty(
        _int_list(form.get("n_features_grid", "")), "Grille N (sélection)")
    sampler_candidates = _require_non_empty(form.getlist("sampler_candidates"), "Samplers")
    algos = _require_non_empty(form.getlist("algos"), "Algorithmes")
    return {"horizons": horizons, "regimes": regimes, "families": families, "vol_models": vol_models,
            "n_features_grid": n_features_grid, "sampler_candidates": sampler_candidates, "algos": algos}


def _parse_target_source(target_symbol: str, errors: list[str]) -> str:
    if target_symbol not in TARGET_SOURCE_BY_SYMBOL:
        errors.append("« Que prédire » : choix invalide.")
    target_source = TARGET_SOURCE_BY_SYMBOL.get(target_symbol, "yfinance")
    if target_source in D.NON_TARGET_SOURCES:
        errors.append("« Que prédire » : " + D.NON_TARGET_MESSAGE)
    elif withdrawn_message(target_symbol):
        errors.append("« Que prédire » : " + withdrawn_message(target_symbol))
    return target_source


def _parse_target_kind(form, target_symbol: str, target_source: str, errors: list[str]) -> tuple[str, str | None]:
    # Cible alpha : rendement excédentaire face à un benchmark (champ vide = déterminé automatiquement).
    target_kind = (form.get("target_kind") or "raw").strip()
    typed_benchmark = (form.get("benchmark") or "").strip() or None
    if target_kind not in ("raw", "alpha"):
        errors.append("« Type de cible » : choix invalide.")
        target_kind = "raw"
    if target_kind == "alpha":
        if target_source != "yfinance":
            errors.append("« Type de cible » : l'alpha n'est pas disponible pour une cible FRED (série macro).")
        else:
            try:
                resolve_benchmark(target_symbol, typed_benchmark, target_source)
            except BenchmarkError as exc:
                errors.append(f"« Benchmark » : {exc}")
    return target_kind, typed_benchmark


def _parse_task(form, errors: list[str]) -> tuple[str, str]:
    # Objectif du modèle (2026-11-24) : la direction (classes, défaut) ou la valeur exacte du rendement à l'horizon (régression,
    # `models/value.py`), qui a ses propres champions. Valeur exacte : critère IC ou R² hors échantillon, walk-forward, sans empilement.
    task = (form.get("task") or "direction").strip()
    value_criterion = (form.get("value_criterion") or "IC").strip()
    if task not in ("direction", "value"):
        errors.append("« Objectif du modèle » : choix invalide.")
        task = "direction"
    if task == "value":
        if value_criterion not in ("IC", "R2_oos"):
            errors.append("« Critère de la valeur exacte » : choix invalide.")
            value_criterion = "IC"
        if _checked(form, "stacking"):
            errors.append("« Objectif du modèle » : l'empilement n'existe pas pour la valeur exacte (décochez « Stacking »).")
        if (form.get("validation_scheme") or form.get("scheme") or "walkforward") == "cpcv":
            errors.append("« Objectif du modèle » : la valeur exacte se valide en walk-forward (pas en CPCV).")
    return task, value_criterion


def _parse_reduction(form, errors: list[str]) -> float | None:
    # Per-fold correlation-clustering reduction (selection/universe_reduction.py):
    # empty = disabled (the default, never a silent filter); aggressive values
    # are accepted -- the pipeline warns, the form does not refuse.
    reduction_raw = (form.get("reduction_corr_threshold") or "").strip().replace(",", ".")
    reduction_corr_threshold = None
    if reduction_raw:
        try:
            reduction_corr_threshold = float(reduction_raw)
        except ValueError:
            errors.append("« Seuil de réduction |corr| » : valeur numérique décimale invalide.")
        else:
            if not 0.0 < reduction_corr_threshold <= 1.0:
                errors.append("« Seuil de réduction |corr| » doit être dans ]0, 1] (vide = désactivé).")
                reduction_corr_threshold = None
    return reduction_corr_threshold


def _parse_out_dir(form, name: str, errors: list[str]) -> str:
    _raw_output_dir = (form.get("output_dir") or "").strip()
    if _raw_output_dir and not validate_output_dir(_raw_output_dir, errors):
        out_dir = f"runs/{name}"
    else:
        out_dir = _raw_output_dir or f"runs/{name}"
    return out_dir


def _parse_numbers(form, errors: list[str]) -> dict[str, int | float | None]:
    """Tous les champs numériques du formulaire, par nom ; une valeur invalide ajoute une erreur et rend le défaut."""
    default_lo, default_hi = D.DEFAULT_REGIME_THRESHOLD_VALUES
    n = _parse_numeric_fields(form, [
        ("flat_thr", "Seuil plat (flat_thr)", D.DEFAULT_FLAT_THR, float),
        ("yf_coverage", "Couverture yfinance minimale", 0.85, float),
        ("min_train_frac", "Fraction minimale d'entraînement", D.DEFAULT_MIN_TRAIN_FRAC, float),
        ("max_robust_z", "Z-score robuste maximum", D.DEFAULT_QUALITY_MAX_ROBUST_Z, float),
        ("max_universe_exclusion_frac", "Fraction maximale d'exclusion de l'univers",
         D.DEFAULT_QUALITY_MAX_UNIVERSE_EXCLUSION_FRAC, float),
        ("regime_threshold_lo", "Seuil de régime (bas)", default_lo, float),
        ("regime_threshold_hi", "Seuil de régime (haut)", default_hi, float),
    ], errors, "valeur numérique décimale invalide.")

    if not (0.0 <= n["regime_threshold_lo"] < n["regime_threshold_hi"] <= 1.0):
        errors.append("Régime : les seuils doivent vérifier 0 <= bas < haut <= 1.")
        n["regime_threshold_lo"], n["regime_threshold_hi"] = D.DEFAULT_REGIME_THRESHOLD_VALUES

    n |= _parse_numeric_fields(form, [
        ("n_groups", "Nombre de groupes CPCV (n_groups)", D.DEFAULT_CPCV_N_GROUPS, int),
        ("k_test_groups", "Groupes de test CPCV (k_test_groups)", D.DEFAULT_CPCV_K_TEST_GROUPS, int),
        ("n_wf_folds", "Folds walk-forward (n_wf_folds)", D.DEFAULT_N_WF_FOLDS, int),
        ("holdout_months", "Holdout terminal (mois)", D.DEFAULT_HOLDOUT_MONTHS, int),
        ("min_train_rows", "Lignes minimales d'entraînement", 100, int),
        ("min_test_rows", "Lignes minimales de test", 20, int),
        ("interact_top_base", "Top base (interactions)", 40, int),
        ("interact_top_pairs", "Top paires (interactions)", 20, int),
        ("interact_final_n", "N final (interactions)", 30, int),
        ("pool_prefilter", "Pré-filtre du pool", D.DEFAULT_POOL_PREFILTER, int),
        ("shap_sample", "Échantillon SHAP", D.DEFAULT_SHAP_SAMPLE, int),
        ("screening_finalists_per_group", "Finalistes par horizon et régime", 1, int),
        ("top_k", "Top-K configs affinées", D.DEFAULT_TUNING_TOP_K, int),
        ("n_trials", "Essais Optuna", D.DEFAULT_TUNING_N_TRIALS, int),
        ("cv_splits", "Folds CV", D.DEFAULT_TUNING_CV_SPLITS, int),
        ("stacking_n_models", "Modèles de base du stacking", D.DEFAULT_STACKING_N_MODELS, int),
        ("seed", "Graine (seed)", D.DEFAULT_SEED, int),
        ("max_frozen_run", "Série figée maximale (max_frozen_run)", D.DEFAULT_QUALITY_MAX_FROZEN_RUN, int),
        ("max_gap_bdays", "Écart maximal (jours ouvrés)", D.DEFAULT_QUALITY_MAX_GAP_BDAYS, int),
        ("min_history_years", "Historique minimum (années)", D.DEFAULT_MIN_HISTORY_YEARS, int),
    ], errors, "valeur entière invalide.")

    embargo_bars_raw = (form.get("embargo_bars") or "").strip()
    try:
        n["embargo_bars"] = int(embargo_bars_raw) if embargo_bars_raw else None
    except ValueError:
        errors.append("« Embargo (barres) » : valeur entière invalide.")
        n["embargo_bars"] = D.DEFAULT_EMBARGO_BARS
    return n


def _check_min_history(n: dict, target_symbol: str, errors: list[str]) -> None:
    # CHANTIER (feature/equity-asset-class, suite): bounds on the SUBMITTED
    # value only (never on the default), same reset-to-default-on-error
    # convention as regime_threshold/optuna_bounds/technical_lookbacks above.
    if not (D.MIN_HISTORY_YEARS_BOUNDS["min_allowed"] <= n["min_history_years"]
            <= D.MIN_HISTORY_YEARS_BOUNDS["max_allowed"]):
        errors.append(
            "« Historique minimum (années) » doit être compris entre "
            f"{D.MIN_HISTORY_YEARS_BOUNDS['min_allowed']} et {D.MIN_HISTORY_YEARS_BOUNDS['max_allowed']}.")
        n["min_history_years"] = D.DEFAULT_MIN_HISTORY_YEARS
    elif target_symbol in TARGET_SOURCE_BY_SYMBOL:
        # Défaut propre à la classe de la cible (5 ans pour une crypto), seulement quand le seuil soumis est le défaut global.
        n["min_history_years"] = min_history_years_for(target_symbol, n["min_history_years"])
        # Checked at SUBMISSION time (before ingestion), only when the
        # target's history is already known locally (`data/store.py`) --
        # same "unknown = not blocked" principle as the horizon-feasibility
        # check below (`validation/history_length.py`).
        hist_result = history_length.check_min_history(target_symbol, n["min_history_years"])
        if not hist_result.feasible:
            errors.append(f"« Historique minimum » : {hist_result.reason}")


def _check_horizons(n: dict, target_symbol: str, horizons: list[int], errors: list[str]) -> None:
    # Phase 1 (feature/expanded-horizons): a walk-forward run over an
    # infeasible (target, horizon) combination either crashes or produces
    # statistically empty folds (embargo empties every test fold -- see the
    # `validation/feasibility.py` module docstring for the derivation). This
    # is the ONE hard technical gate of this phase (unlike most of this
    # form's other options, exposed with a warning rather than blocked) --
    # checked here so a submission that bypasses the client-side disabled
    # `<option>` (JS disabled, or a direct POST /runs) is rejected before
    # `RunConfig`/the pipeline ever sees it, never left to fail mid-run.
    #
    # Bug fixed post-audit: this check used to run BEFORE `n_wf_folds`/
    # `min_train_frac` were parsed from `form`, and called
    # `check_feasibility(target_symbol, h)` with neither -- always validating
    # against `DEFAULT_N_WF_FOLDS`/`DEFAULT_MIN_TRAIN_FRAC` regardless of what
    # this specific run actually requested (both are independently
    # customizable on /launch, feature/hyperparams-ui). A run submitted with
    # a higher `n_wf_folds` (smaller folds) or higher `min_train_frac` (less
    # test data) than the defaults could be genuinely infeasible while this
    # gate still reported it as feasible. Moved here (after both parsing
    # blocks above) and threaded through explicitly so the check always
    # reflects the ACTUAL walk-forward split this run will use --
    # see tests/webapp/test_webapp_forms.py::
    # test_build_config_dict_rejects_horizon_infeasible_under_the_actually_submitted_n_wf_folds.
    if target_symbol in TARGET_SOURCE_BY_SYMBOL:
        for h in dict.fromkeys(horizons):
            result = feasibility.check_feasibility(
                target_symbol, h, n_wf_folds=n["n_wf_folds"], min_train_frac=n["min_train_frac"])
            if not result.feasible:
                errors.append(f"« Horizons » : {result.reason}")


def _check_tuning_and_models(form, n: dict, errors: list[str]) -> str:
    """Bornes de l'affinage, du stacking et du holdout ; corrige `n` et rend la méthode de calibration."""
    # Phase 1 (feature/hyperparams-ui): n_trials/top_k/cv_splits were already
    # exposed on the form (section_tuning) but never checked beyond "is this
    # parseable as an int" -- a non-positive n_trials/top_k or a cv_splits<2
    # reached `RunConfig` (unvalidated, pydantic with no bounds here, see
    # module docstring) and then Optuna/`TimeSeriesSplit` unchanged, failing
    # far from the form with an unrelated error. `TimeSeriesSplit` itself
    # requires n_splits >= 2.
    if n["n_trials"] <= 0:
        errors.append("« Essais Optuna » doit être un entier strictement positif.")
    if n["top_k"] <= 0:
        errors.append("« Top-K configs affinées » doit être un entier strictement positif.")
    if not 1 <= n["screening_finalists_per_group"] <= 100:
        errors.append("« Finalistes par horizon et régime » doit être compris entre 1 et 100.")
        n["screening_finalists_per_group"] = 1
    if n["cv_splits"] < 2:
        errors.append("« Folds CV » doit être un entier >= 2.")
    calibration_method = form.get("calibration_method") or D.DEFAULT_FORM_CALIBRATION_METHOD
    if calibration_method not in D.CALIBRATION_METHODS:
        errors.append("« Méthode de calibration » : choix invalide.")
        calibration_method = D.DEFAULT_FORM_CALIBRATION_METHOD
    stacking_lo, stacking_hi = D.STACKING_N_MODELS_BOUNDS
    if not stacking_lo <= n["stacking_n_models"] <= stacking_hi:
        if _checked(form, "stacking"):
            errors.append(f"« Modèles de base du stacking » doit être compris entre {stacking_lo} et {stacking_hi}.")
        n["stacking_n_models"] = D.DEFAULT_STACKING_N_MODELS

    # flexibility-gaps Gap 7: config/schema.py::ValidationConfig.holdout_months
    # already enforces `ge=12, le=24` (pydantic) -- checked here too, same
    # early/friendly-message convention as n_trials/top_k/cv_splits above,
    # so a bad value reported on THIS form rather than surfacing later as a
    # raw pydantic ValidationError once build_config_dict()'s result reaches
    # RunConfig.model_validate().
    if not (12 <= n["holdout_months"] <= 24):
        errors.append("« Holdout terminal (mois) » doit être compris entre 12 et 24.")
    # Refusé ICI, à la soumission : le pipeline ne le disait qu'après l'ingestion (`pipeline/engine.run_pipeline`), et le job
    # partait en erreur après plusieurs minutes (44 jobs le 2026-10-24).
    if form.get("scheme", "walkforward") == "cpcv" and _checked(form, "staged_screening"):
        errors.append("« Présélection progressive » : elle ne tourne qu'en walk-forward. Décoche-la ou choisis le walk-forward.")
    return calibration_method


def _parse_preregistration(form, errors: list[str]) -> dict | None:
    """I44 : seulement si une hypothèse est écrite."""
    hypothesis = str(form.get("prereg_hypothesis") or "").strip()
    if not hypothesis:
        return None
    try:
        threshold = float(str(form.get("prereg_threshold") or "0.52").replace(",", "."))
    except ValueError:
        errors.append("Seuil de l'hypothèse : nombre attendu.")
        threshold = 0.52
    metric = form.get("prereg_metric")
    return {
        "hypothesis": hypothesis[:2000],
        "metric": metric if metric in ("AUC_dir", "Brier_up", "F1_dir") else "AUC_dir",
        "comparator": "<=" if form.get("prereg_comparator") == "<=" else ">=",
        "threshold": threshold,
        "registered_at": datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"),
    }


def build_config_dict(form, *, target_symbol: str, name: str) -> tuple[dict, list[str]]:
    """`form` is a `starlette.datastructures.FormData`. `target_symbol`/
    `name` are passed explicitly by the caller (`app.py`, once per target
    of a submission) rather than read from `form`: a launch can submit
    several targets at once (`<select multiple>`), and the name is always
    derived from the target + a sequence number (`run_manager.next_run_name`),
    never typed by hand. Returns (config_dict, errors) -- `config_dict`
    stays usable even with errors (to repopulate the form), but must not be
    passed to `RunConfig.model_validate` if `errors` is non-empty."""
    errors: list[str] = []
    # L'ordre des appels est celui des messages d'erreur affichés.
    chosen = _parse_choices(form, errors)
    target_source = _parse_target_source(target_symbol, errors)
    yf_tickers, fred_series = universe_excluding(target_symbol)
    imported = _parse_user_series(form, errors)
    target_kind, typed_benchmark = _parse_target_kind(form, target_symbol, target_source, errors)
    task, value_criterion = _parse_task(form, errors)
    reduction_corr_threshold = _parse_reduction(form, errors)
    out_dir = _parse_out_dir(form, name, errors)
    n = _parse_numbers(form, errors)
    _check_min_history(n, target_symbol, errors)
    _check_horizons(n, target_symbol, chosen["horizons"], errors)
    calibration_method = _check_tuning_and_models(form, n, errors)
    dl_selected = [a for a in chosen["algos"] if a in D.ALL_DL_ALGOS]
    optuna_bounds = _parse_optuna_bounds(form, errors, dl_selected)
    deep = _parse_deep(form, errors) if dl_selected else None
    technical_lookbacks = _parse_technical_lookbacks(form, errors)

    config_dict = {
        "name": name,
        "objective": {
            "target_symbol": target_symbol,
            "target_source": target_source,
            "horizons": chosen["horizons"],
            "flat_thr": n["flat_thr"],
            "regimes": chosen["regimes"],
            **({"target_kind": "alpha", **({"benchmark": typed_benchmark} if typed_benchmark else {})}
               if target_kind == "alpha" else {}),
            **({"task": "value"} if task == "value" else {}),
        },
        "universe": {
            "yf_tickers": yf_tickers,
            "fred_series": fred_series,
            "start_date": (form.get("start_date") or "2000-01-01").strip(),
            "yf_coverage": n["yf_coverage"],
            "reduction_corr_threshold": reduction_corr_threshold,
            "fred_point_in_time": D.DEFAULT_FRED_POINT_IN_TIME,
            **({"user_series": imported} if imported else {}),
        },
        "data_quality": {
            "enabled": _checked(form, "data_quality_enabled"),
            "max_frozen_run": n["max_frozen_run"],
            "max_gap_bdays": n["max_gap_bdays"],
            "max_robust_z": n["max_robust_z"],
            "max_universe_exclusion_frac": n["max_universe_exclusion_frac"],
            "min_history_years": n["min_history_years"],
            "window_years": D.DEFAULT_QUALITY_WINDOW_YEARS,     # ADR 0035 : tout nouveau run
        },
        "features": {
            "families": chosen["families"],
            "vol_models": chosen["vol_models"],
            "interact_top_base": n["interact_top_base"],
            "interact_top_pairs": n["interact_top_pairs"],
            "interact_final_n": n["interact_final_n"],
            "pool_prefilter": n["pool_prefilter"],
            **{flag: _checked(form, flag) for flag in D.OPTIONAL_FEATURE_FLAGS},     # I29, I30, I31 : décochées par défaut
            "enable_equity_context_features": D.DEFAULT_ENABLE_EQUITY_CONTEXT_FEATURES,
            "enable_crypto_context_features": D.DEFAULT_ENABLE_CRYPTO_CONTEXT_FEATURES,
            "enable_cross_market_features": D.DEFAULT_ENABLE_CROSS_MARKET_FEATURES,
            "enable_calendar_features": D.DEFAULT_ENABLE_CALENDAR_FEATURES,
            "technical_lookbacks": technical_lookbacks,
        },
        "validation": {
            "scheme": form.get("scheme", "walkforward"),
            "n_groups": n["n_groups"],
            "k_test_groups": n["k_test_groups"],
            "n_wf_folds": n["n_wf_folds"],
            "min_train_frac": n["min_train_frac"],
            "purge": _checked(form, "purge"),
            "embargo_enabled": _checked(form, "embargo_enabled"),
            "embargo_bars": n["embargo_bars"],
            "min_train_rows": n["min_train_rows"],
            "min_test_rows": n["min_test_rows"],
            "holdout_months": n["holdout_months"],
            "regime_detection_enabled": _checked(form, "regime_detection_enabled"),
            "regime_threshold_mode": form.get("regime_threshold_mode", D.DEFAULT_REGIME_THRESHOLD_MODE),
            "regime_threshold_values": [n["regime_threshold_lo"], n["regime_threshold_hi"]],
            "regime_method": "hmm" if form.get("regime_method") == "hmm" else "terciles",          # I21
            "label_method": "triple_barrier" if form.get("label_method") == "triple_barrier" else "horizon",   # I8
        },
        "selection": {
            "method": form.get("selection_method", D.DEFAULT_SELECTION_METHOD),
            "n_features_grid": chosen["n_features_grid"],
            "shap_sample": n["shap_sample"],
            "screening_mode": "total_window" if _checked(form, "staged_screening") else "exhaustive",
            "screening_finalists_per_group": n["screening_finalists_per_group"],
            "track_stability": _checked(form, "track_stability"),
            **({"criterion": value_criterion} if task == "value" else {}),
        },
        "sampler": {"candidates": ["none"] if task == "value" else chosen["sampler_candidates"]},
        "sampling": {"uniqueness_weights": _checked(form, "uniqueness_weights")},
        "models": {
            "algos": chosen["algos"],
            **({"deep": deep} if deep is not None else {}),
            "calibration": _checked(form, "calibration"),
            "calibration_method": calibration_method,
            **({"value_distribution": "quantile"} if task == "value" and form.get("value_distribution") == "quantile" else {}),   # I27
            "stacking": _checked(form, "stacking"),
            "stacking_n_models": n["stacking_n_models"],
        },
        "tuning": {
            "enabled": _checked(form, "tuning_enabled"),
            "top_k": n["top_k"],
            "n_trials": n["n_trials"],
            "cv_splits": n["cv_splits"],
            "optuna_select_top_k_per_horizon": _checked(form, "optuna_select_top_k_per_horizon"),
            "optuna_bounds": optuna_bounds,
        },
        "output": {"dir": out_dir, "seed": n["seed"]},
    }
    preregistration = _parse_preregistration(form, errors)
    if preregistration:
        config_dict["preregistration"] = preregistration
    return config_dict, errors


def to_view(cfg: dict) -> dict:
    """Converts a config dict (real types, lists/dicts) into flat values to
    pre-fill the `index.html` form fields."""
    obj, uni = cfg.get("objective", {}), cfg.get("universe", {})
    dq = cfg.get("data_quality", {})
    feat, val = cfg.get("features", {}), cfg.get("validation", {})
    sel, sam = cfg.get("selection", {}), cfg.get("sampler", {})
    mod, tun = cfg.get("models", {}), cfg.get("tuning", {})
    out = cfg.get("output", {})
    pre = cfg.get("preregistration") or {}
    return {
        "name": cfg.get("name", ""),
        # I44 : une hypothèse se réécrit à chaque lancement (rien n'est repris d'un run précédent) ; seul le critère est prérempli
        "prereg_hypothesis": "",
        "prereg_metric": pre.get("metric", "AUC_dir"),
        "prereg_comparator": pre.get("comparator", ">="),
        "prereg_threshold": pre.get("threshold", 0.52),
        "target_symbol": obj.get("target_symbol", ""),
        "target_kind": obj.get("target_kind", "raw"),
        "task": obj.get("task", "direction"),
        "value_criterion": sel.get("criterion") if sel.get("criterion") in ("IC", "R2_oos") else "IC",
        # benchmark saisi à la main seulement : un benchmark déterminé automatiquement se redétermine au relancement
        "benchmark": (obj.get("benchmark") or "") if obj.get("benchmark_source") == "manual" else "",
        # A list of ints, not the old joined string: the form field is now a
        # `<select multiple>` (index.html), pre-selected via `h in view.horizons`.
        "horizons": [int(h) for h in obj.get("horizons", [])],
        "flat_thr": obj.get("flat_thr", D.DEFAULT_FLAT_THR),
        "regimes": ",".join(obj.get("regimes", [])),
        "start_date": uni.get("start_date", "2000-01-01"),
        "yf_coverage": uni.get("yf_coverage", 0.85),
        "user_files": _user_files(uni.get("user_series") or {}),
        "reduction_corr_threshold": "" if uni.get("reduction_corr_threshold") is None
        else uni["reduction_corr_threshold"],
        "data_quality_enabled": bool(dq.get("enabled", True)),
        "max_frozen_run": dq.get("max_frozen_run", D.DEFAULT_QUALITY_MAX_FROZEN_RUN),
        "max_gap_bdays": dq.get("max_gap_bdays", D.DEFAULT_QUALITY_MAX_GAP_BDAYS),
        "max_robust_z": dq.get("max_robust_z", D.DEFAULT_QUALITY_MAX_ROBUST_Z),
        "max_universe_exclusion_frac": dq.get(
            "max_universe_exclusion_frac", D.DEFAULT_QUALITY_MAX_UNIVERSE_EXCLUSION_FRAC),
        "min_history_years": dq.get("min_history_years", D.DEFAULT_MIN_HISTORY_YEARS),
        "families": feat.get("families", []),
        # C10 : un run neuf enregistre `kalman_mm` à la place de `kalman` ; la case reste « Filtre de Kalman ».
        "vol_models": kalman_variants.form_models(feat.get("vol_models") or list(D.DEFAULT_VOL_MODELS)),
        "interact_top_base": feat.get("interact_top_base", 40),
        "interact_top_pairs": feat.get("interact_top_pairs", 20),
        "interact_final_n": feat.get("interact_final_n", 30),
        "pool_prefilter": feat.get("pool_prefilter", D.DEFAULT_POOL_PREFILTER),
        **{flag: bool(feat.get(flag, False)) for flag in D.OPTIONAL_FEATURE_FLAGS},
        # Phase 3 (feature/hyperparams-lookbacks): flattened to comma-joined
        # strings for the form's text inputs, same convention as
        # `n_features_grid` above -- `tl.get(field)` falls back to the
        # historical hardcoded defaults when absent (older saved config, or
        # a config predating this field).
        "technical_lookbacks": {
            field: ",".join(str(w) for w in (feat.get("technical_lookbacks", {}).get(field) or default))
            for field, default in (
                ("returns_windows", D.DEFAULT_RETURNS_WINDOWS),
                ("zscore_windows", D.DEFAULT_ZSCORE_WINDOWS),
                ("ma_ratio_windows", D.DEFAULT_MA_RATIO_WINDOWS),
                ("rolling_vol_windows", D.DEFAULT_ROLLING_VOL_WINDOWS),
                ("ohlc_vol_windows", D.DEFAULT_OHLC_VOL_WINDOWS),
            )
        },
        "scheme": val.get("scheme", "walkforward"),
        "n_groups": val.get("n_groups", D.DEFAULT_CPCV_N_GROUPS),
        "k_test_groups": val.get("k_test_groups", D.DEFAULT_CPCV_K_TEST_GROUPS),
        "n_wf_folds": val.get("n_wf_folds", D.DEFAULT_N_WF_FOLDS),
        "min_train_frac": val.get("min_train_frac", D.DEFAULT_MIN_TRAIN_FRAC),
        "purge": bool(val.get("purge", False)),
        "embargo_enabled": bool(val.get("embargo_enabled", D.DEFAULT_EMBARGO_ENABLED)),
        "embargo_bars": val.get("embargo_bars", D.DEFAULT_EMBARGO_BARS),
        "min_train_rows": val.get("min_train_rows", 100),
        "min_test_rows": val.get("min_test_rows", 20),
        "holdout_months": val.get("holdout_months", D.DEFAULT_HOLDOUT_MONTHS),
        "regime_detection_enabled": bool(val.get("regime_detection_enabled", False)),
        "regime_threshold_mode": val.get("regime_threshold_mode", D.DEFAULT_REGIME_THRESHOLD_MODE),
        "regime_method": val.get("regime_method", "terciles"),
        "label_method": val.get("label_method", "horizon"),
        "regime_threshold_values": tuple(
            val.get("regime_threshold_values", D.DEFAULT_REGIME_THRESHOLD_VALUES)),
        "selection_method": sel.get("method", D.DEFAULT_SELECTION_METHOD),
        "n_features_grid": ",".join(str(n) for n in sel.get("n_features_grid", [])),
        "shap_sample": sel.get("shap_sample", D.DEFAULT_SHAP_SAMPLE),
        "staged_screening": sel.get("screening_mode", "exhaustive") in ("staged", "total_window"),
        "screening_finalists_per_group": sel.get("screening_finalists_per_group", 1),
        "track_stability": bool(sel.get("track_stability", True)),
        "sampler_candidates": sam.get("candidates", []),
        "uniqueness_weights": bool(cfg.get("sampling", {}).get("uniqueness_weights", True)),
        "algos": mod.get("algos", []),
        **{f"dl_{key}": (mod.get("deep") or {}).get(key, default) for key, default in D.DEFAULT_DEEP.items()},
        "calibration": bool(mod.get("calibration", False)),
        # un run non calibré n'a pas choisi de méthode (la valeur enregistrée est celle du schéma) : le formulaire propose celle du jour
        "calibration_method": (mod.get("calibration_method") or "isotonic") if mod.get("calibration")
        else D.DEFAULT_FORM_CALIBRATION_METHOD,
        "value_distribution": mod.get("value_distribution", "residuals"),
        "stacking": bool(mod.get("stacking", False)),
        "stacking_n_models": mod.get("stacking_n_models", D.DEFAULT_STACKING_N_MODELS),
        "tuning_enabled": bool(tun.get("enabled", True)),
        "top_k": tun.get("top_k", D.DEFAULT_TUNING_TOP_K),
        "n_trials": tun.get("n_trials", D.DEFAULT_TUNING_N_TRIALS),
        "cv_splits": tun.get("cv_splits", D.DEFAULT_TUNING_CV_SPLITS),
        "optuna_select_top_k_per_horizon": bool(
            tun.get("optuna_select_top_k_per_horizon", D.DEFAULT_TUNING_OPTUNA_SELECT_TOP_K_PER_HORIZON)),
        "optuna_bounds": {**D.DL_DEFAULT_OPTUNA_BOUNDS, **(tun.get("optuna_bounds") or D.DEFAULT_OPTUNA_BOUNDS)},
        "output_dir": out.get("dir", "runs"),
        "seed": out.get("seed", D.DEFAULT_SEED),
    }


class FormFromView:
    """Une vue du formulaire (`to_view`, éventuellement modifiée par un profil ou une suggestion) dite comme le navigateur la
    soumettrait : même interface que `starlette.datastructures.FormData` (`get`, `getlist`) pour `build_config_dict`. Sert à
    lancer côté serveur, sans page, ce qu'on lancerait en ouvrant le formulaire pré-rempli puis en appuyant sur « Lancer »
    (lot « runs conseillés »). Règles du navigateur : une case décochée n'est pas envoyée, une liste est répétée sous le même nom."""

    def __init__(self, view: dict):
        self._values: dict[str, list[str]] = {}
        for key, value in view.items():
            if key == "technical_lookbacks":
                for field, windows in value.items():
                    self._set(f"tl__{field}", windows)
            elif key == "optuna_bounds":
                for algo, params in value.items():
                    for param, (low, high) in params.items():
                        self._set(f"ob__{algo}__{param}__low", low)
                        self._set(f"ob__{algo}__{param}__high", high)
            elif key == "regime_threshold_values":
                self._set("regime_threshold_lo", value[0])
                self._set("regime_threshold_hi", value[1])
            elif key == "user_files":                                    # IM18 : une case par fichier importé, et son délai
                for f in value:
                    self._set(f"user_lag_{f['key']}", f["lag"])
                    if f["checked"]:
                        self._values.setdefault("user_series", []).append(f["key"])
            elif isinstance(value, bool):
                if value:
                    self._values[key] = ["on"]
            elif isinstance(value, (list, tuple)):
                self._values[key] = [str(v) for v in value]
            else:
                self._set(key, value)

    def _set(self, name: str, value) -> None:
        self._values[name] = ["" if value is None else str(value)]

    def get(self, name: str, default=None):
        values = self._values.get(name)
        return values[0] if values else default

    def getlist(self, name: str) -> list[str]:
        return list(self._values.get(name, []))
