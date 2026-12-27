"""Identité d'un run (B7 : sortie de `pipeline/engine.py`, sans changement de comportement).

- `_config_hash` : l'empreinte de configuration (reprise des runs, noms d'études Optuna, points de reprise du scan). Chaque champ
  ajouté après coup en est exclu tant qu'il garde la valeur d'avant son existence : un run ancien garde son empreinte.
- `_features_payload` : ce qui entre dans la clé du cache de variables (`features/pool_cache.py`) en plus du contenu des données.
- `_fracdiff_levels` : la méthode 3 (ADR 0011) différencie fractionnairement les niveaux bruts.
`engine` les réexporte : les appels et les tests qui passent par `engine._config_hash` restent valables.
"""
from __future__ import annotations

import hashlib

from patrick.config import defaults as D
from patrick.config.crypto_context import is_crypto_target
from patrick.config.equity_universe import is_equity_symbol
from patrick.config.schema import RunConfig
from patrick.data.session_calendar import ohlc_lag_bars, session_rule_tag

_ALPHA_FIELDS = {"objective": {"target_kind", "benchmark", "benchmark_source"}}


def _inert_feature_flags(config: RunConfig) -> set[str]:
    """Drapeaux de variables ajoutés par l'ADR 0035 qui ne changent rien au pool de ce run : faux (tout run d'avant le champ), ou le contexte
    crypto pour une cible hors classe crypto. Ils sortent de l'empreinte ET de la clé du cache de variables : un run existant garde les deux."""
    f = config.features
    inert = set()
    if not (f.enable_crypto_context_features and is_crypto_target(config.objective.target_symbol)):
        inert.add("enable_crypto_context_features")
    if not f.enable_cross_market_features:
        inert.add("enable_cross_market_features")
    if not f.enable_calendar_features:
        inert.add("enable_calendar_features")
    if not f.enable_cross_sectional_features:                     # I29
        inert.add("enable_cross_sectional_features")
    if not f.enable_cot_features:                                 # I31
        inert.add("enable_cot_features")
    if not f.enable_macro_surprise_features:                      # I30
        inert.add("enable_macro_surprise_features")
    return inert


def _fracdiff_levels(config: RunConfig) -> bool:
    """Méthode 3 (ADR 0011) : les niveaux bruts (colonnes de cours et de séries macro) entrent dans la réserve différenciés fractionnairement."""
    return config.validation.method_version >= 3


def _pool_options(config: RunConfig) -> set[str]:
    """Options qui ajoutent vraiment des colonnes au pool de base de ce run, sous leur nom dans `features/option_code.SOURCES`."""
    f, inert = config.features, _inert_feature_flags(config)
    active = {option for option, flag in {
        "crypto_context": "enable_crypto_context_features", "cross_market": "enable_cross_market_features",
        "calendar": "enable_calendar_features", "cross_section": "enable_cross_sectional_features",
        "cot": "enable_cot_features", "macro_surprise": "enable_macro_surprise_features"}.items() if flag not in inert}
    if f.enable_equity_context_features and is_equity_symbol(config.objective.target_symbol):
        active.add("equity_context")
    if f.enable_text_features:
        active.add("text")
    if _fracdiff_levels(config):
        active.add("fracdiff")
    return active


def _features_payload(config: RunConfig) -> dict:
    # La clé de cache ne bouge que pour la méthode 3 : un run de méthode 1 ou 2 retrouve ses réserves déjà calculées.
    features = config.features.model_dump(mode="json")
    extra: dict = {}
    # A4 : le drapeau texte n'entre dans la clé que levé (sinon tout le cache existant serait invalidé) ; levé, l'état du magasin de
    # nouvelles y entre aussi (une nouvelle arrivée après la mise en cache changerait la dernière séance). Sans le drapeau, le magasin ne
    # doit jamais entrer dans la clé : chaque collecte (toutes les 4 h) rendrait tous les pools illisibles, comme du 04/12 au 22/12/2026
    # (`tests/features/test_feature_cache_text_store.py`).
    if features.get("enable_text_features"):
        from patrick.features import text_features
        extra["text_store"] = text_features.store_fingerprint()
    else:
        features.pop("enable_text_features", None)
    for flag in _inert_feature_flags(config):
        features.pop(flag, None)
    # A3 : les modèles de `vol_models_extra` portent leur propre empreinte de code, seulement pour les runs qui les choisissent.
    from patrick.features import vol_models_extra
    if set(config.features.vol_models) & set(vol_models_extra.MODELS):
        extra["vol_extra_code"] = vol_models_extra.CODE_HASH
    from patrick.features import (
        kalman_variants,  # C10/A6 : idem pour le filtre de Kalman des runs neufs
    )
    if set(config.features.vol_models) & set(kalman_variants.MODELS):
        extra["kalman_code"] = kalman_variants.CODE_HASH
    from patrick.features import optional_families
    if optional_families.chosen(config.features.families):
        extra["optional_families_code"] = optional_families.CODE_HASH
    # Règle des séances 3 : volatilités haut/bas d'une cible `=X` retardées. Absent de la clé partout ailleurs, qui ne bouge donc pas.
    obj = config.objective
    if "technical" in config.features.families and (lag := ohlc_lag_bars(obj.target_symbol, obj.target_source, obj.session_rule)):
        extra["ohlc_lag"] = lag
    # CO2 (`features/option_code.py`) : code des variables sur option ; absent tant qu'il est celui de référence, donc aucun pool existant n'est perdu.
    from patrick.features import option_code
    if changed := option_code.changed(_pool_options(config)):
        extra[option_code.BASE_KEY] = changed
    return {"features": features,
            "fred": sorted(config.universe.fred_series), "target": config.objective.target_symbol,
            **({"raw_level": "fracdiff"} if _fracdiff_levels(config) else {}), **extra}


def _config_hash(config: RunConfig) -> str:
    # Un run brut garde exactement le hachage d'avant l'ajout des champs alpha (reprise des runs existants,
    # noms d'études Optuna) : ils ne sont dans la charge utile que pour une cible alpha.
    obj_exclude: set[str] = set(_ALPHA_FIELDS["objective"]) if config.objective.target_kind == "raw" else set()
    # Idem pour la garde anti-fuite (`data/alignment.py`) : un run dont les entrées n'ont reçu aucun décalage (runs
    # antérieurs, ou audit sans rien à corriger) garde son hachage d'avant.
    align = config.objective.alignment
    if not (align.column_lags or align.dropped or align.drop_future):
        obj_exclude |= {"leak_guard", "alignment"}
    # Idem pour la règle d'alignement des séances : seule une cible de change sous la règle 2 est construite autrement,
    # toute autre cible (et tout run d'avant le champ) garde son hachage.
    if not session_rule_tag(config.objective.target_symbol, config.objective.target_source, config.objective.session_rule):
        obj_exclude.add("session_rule")
    # Idem pour l'objectif : un modèle de direction (tout run d'avant le champ) garde son hachage.
    if config.objective.task == "direction":
        obj_exclude.add("task")
    exclude: dict = {"objective": obj_exclude} if obj_exclude else {}
    # Idem pour les réseaux de neurones (`models.deep`) : absent de tout run de machine learning, donc hors du hachage tant qu'il est `None`.
    if config.models.deep is None:
        exclude["models"] = {"deep"}
    # C44 : le minimum par classe de la calibration est sans effet sur un run non calibré (0 est déjà retiré par le sérialiseur).
    if not config.models.calibration:
        exclude.setdefault("models", set()).add("calibration_min_class_rows")
    if not config.models.deep_skip_context_rows:                   # A22
        exclude.setdefault("models", set()).add("deep_skip_context_rows")
    if config.models.temporal_bags == 1:                           # I46
        exclude.setdefault("models", set()).add("temporal_bags")
    if config.models.value_distribution == "residuals":           # I27
        exclude.setdefault("models", set()).add("value_distribution")
    # Idem pour la règle de parcimonie « une erreur-type » : hors du hachage quand elle est désactivée, donc une config qui
    # la désactive garde le hachage d'avant le champ ; activée (défaut), elle change le gagnant et entre dans le hachage.
    selection_exclude = set()
    if not config.selection.one_se_rule:
        selection_exclude.add("one_se_rule")
    # Idem pour le critère de sélection : `F1_dir` (tout run d'avant le champ, relu par `from_stored_json`) garde son hachage.
    if config.selection.criterion == "F1_dir":
        selection_exclude.add("criterion")
    if selection_exclude:
        exclude["selection"] = selection_exclude
    # Idem pour la version de méthode : un run de méthode 1 (tout run d'avant le champ) garde son hachage.
    validation_exclude = set()
    if config.validation.method_version < 2:
        validation_exclude.add("method_version")
    # Idem pour l'exclusion des cours figés : hors du hachage tant qu'elle est fausse (tout run d'avant le champ).
    if not config.validation.drop_stale_returns:
        validation_exclude.add("drop_stale_returns")
    if not config.validation.holdout_boundary_purge:              # ADR 0045, décision 4
        validation_exclude.add("holdout_boundary_purge")
    if not config.validation.cpcv_thresholds_per_combo:
        validation_exclude.add("cpcv_thresholds_per_combo")
    if not config.validation.sign_first_classes:
        validation_exclude.add("sign_first_classes")
    if config.validation.cpcv_post_test_purge_bars is None:
        validation_exclude.add("cpcv_post_test_purge_bars")
    if config.validation.metric_digits == 4:                      # A11 : l'arrondi d'avant le champ garde son hachage
        validation_exclude.add("metric_digits")
    if config.validation.regime_method == "terciles":             # I21
        validation_exclude.add("regime_method")
    if config.validation.label_method == "horizon":               # I8
        validation_exclude.add("label_method")
    if validation_exclude:
        exclude["validation"] = validation_exclude
    # Idem pour les features de contexte des actions : sans effet sur une cible qui n'est pas une action, et absentes de tout run d'avant
    # le champ ; seul un run d'action qui les active les porte dans son hachage.
    features_exclude = set()
    if not (config.features.enable_equity_context_features and is_equity_symbol(config.objective.target_symbol)):
        features_exclude.add("enable_equity_context_features")
    if not config.features.enable_text_features:                 # A4 : idem, hors du hachage tant qu'il est faux
        features_exclude.add("enable_text_features")
    features_exclude |= _inert_feature_flags(config)             # ADR 0035 : contexte crypto, tension croisée, calendrier
    if features_exclude:
        exclude["features"] = features_exclude
    # Idem pour l'élagage Optuna (A37) : « median » (tout run d'avant le champ) garde son hachage.
    if config.tuning.pruner == D.DEFAULT_TUNING_PRUNER:
        exclude["tuning"] = {"pruner"}
    # Idem pour la fenêtre récente des portes de qualité (ADR 0035) : `None` (tout run d'avant le champ) garde son hachage.
    dq_exclude = set()
    if config.data_quality.window_years is None:
        dq_exclude.add("window_years")
    if not config.data_quality.ingest_version:              # A39/A32 : idem pour la version de l'ingestion
        dq_exclude.add("ingest_version")
    if dq_exclude:
        exclude["data_quality"] = dq_exclude
    # C18 : un run neuf (`output.dir_in_hash` faux) a un hachage indépendant de son dossier de sortie ; l'indicateur lui-même n'y entre
    # jamais (le sérialiseur le retire quand il est vrai, comme avant le champ).
    if not config.output.dir_in_hash:
        exclude["output"] = {"dir", "dir_in_hash"}
    if not config.universe.user_series:                          # IM18 : sans fichier importé, le hachage d'avant le champ
        exclude["universe"] = {"user_series"}
    exclude["preregistration"] = True                            # I44 : une note, jamais un réglage
    return hashlib.sha256(config.model_dump_json(exclude=exclude).encode()).hexdigest()[:16]
