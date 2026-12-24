"""Registry of the 5 established ML algos (VIX_FINAL_ML_SCAN) -- default
hyperparameters identical to those validated in the project, refinable via
Optuna."""
from __future__ import annotations

from catboost import CatBoostClassifier
from lightgbm import LGBMClassifier
from sklearn.ensemble import GradientBoostingClassifier, RandomForestClassifier

from patrick.config import defaults as D
from patrick.models import additive as additive_module
from patrick.models import linear as linear_module
from patrick.models import stacking as stacking_module
from patrick.models.fit_options import apply_options
from patrick.models.xgb_labels import AnyLabelXGBClassifier

ML_ALGOS = ("XGBoost", "LightGBM", "RandomForest", "GradientBoosting", "CatBoost")
# Réseaux de neurones (`models/deep.py`, PyTorch importé seulement à l'usage) : MLP, GRU, LSTM, CNN1D, Transformer.
DL_ALGOS = tuple(D.ALL_DL_ALGOS)
# I1 : référence linéaire (`models/linear.py`), hors `ML_ALGOS` (bornes Optuna à part, voir `config/defaults.py`).
LINEAR_ALGOS = tuple(D.LINEAR_ALGOS)

# Réglages neuronaux du run en cours (`RunConfig.models.deep`), posés par `run_pipeline` : tous les appels de `get_classifier` d'un même
# processus (scan, Optuna, holdout, export) les reçoivent sans changer leurs signatures. Les processus de calcul parallèle du scan
# reçoivent les mêmes réglages explicitement (argument `deep`, voir `pipeline/engine.py`).
_DEEP_ACTIVE: dict = {}


def set_deep_defaults(settings: dict | None) -> None:
    """Réglages neuronaux du run courant (`None` ou `{}` : les défauts de `config.defaults.DEFAULT_DEEP`)."""
    _DEEP_ACTIVE.clear()
    _DEEP_ACTIVE.update(settings or {})


# « Stacking » : un algorithme de plus de la grille (`models/stacking.py`), construit avec les réglages d'empilement du run en cours
# (`RunConfig.models.stack_settings()`), posés ici par `run_pipeline` comme les réglages neuronaux ci-dessus.
STACK_ALGO = stacking_module.STACK_ALGO
_STACK_ACTIVE: dict = {}


def set_stack_defaults(settings: dict | None) -> None:
    """Réglages d'empilement du run courant (`None` ou `{}` : le run n'empile pas)."""
    _STACK_ACTIVE.clear()
    _STACK_ACTIVE.update(settings or {})

# Coordination point (fix/tuning-n-jobs-oversubscription): scan and Optuna
# tuning are strictly sequential -- one config, one walk-forward fold, one
# Optuna trial at a time (tuning/optuna_runner.py::tune_config has no
# n_jobs>1, pipeline/engine.py has no joblib.Parallel) -- so there is never
# more than one classifier being fit at once from this codebase's own
# scheduling. `n_jobs=-1` on that single fit does not queue against other
# fits from here, but it still fans out across every logical core and races
# the OS scheduler against whatever else happens to be running; for
# RandomForest specifically, `-1` forks one joblib/loky worker PROCESS per
# core for every single fit, whose spawn/teardown cost is itself expensive
# and highly variable on Windows. Root-caused via 4 controlled measurements
# of the identical GSPC h1 tuning phase (same code, same config, same
# 6-core/no-hyperthreading hardware): 73s / 1648s / 722s / 2292s -- config
# drift, code drift, and external process contention were each ruled out in
# turn, leaving this thread/process fan-out as the only remaining
# explanation for the run-to-run variance. Single-threaded trades peak
# per-fit speed for determinism; nothing in this pipeline benefits from a
# multi-core fit since nothing else runs concurrently with it anyway.
MODEL_N_JOBS = 1


# I46 : bagging temporel du run en cours (`RunConfig.models.temporal_bags`), posé par `run_pipeline` comme les réglages ci-dessus ; les
# processus de calcul parallèle le reçoivent explicitement (argument `temporal_bags`).
_BAGS_ACTIVE: dict = {}


def set_temporal_bags(n_bags: int | None) -> None:
    _BAGS_ACTIVE.clear()
    if n_bags and int(n_bags) > 1:
        _BAGS_ACTIVE["n"] = int(n_bags)


def get_classifier(algo: str, seed: int = 42, **overrides):
    bags = overrides.pop("temporal_bags", None)
    n_bags = int(bags if bags is not None else _BAGS_ACTIVE.get("n", 1))
    options = overrides.pop("options", None) or {}          # options d'ajustement du run (`models/fit_options.py`), toujours explicites
    if n_bags > 1 and algo != STACK_ALGO and algo not in DL_ALGOS:
        if options:
            overrides["options"] = options
        from patrick.models.temporal_bagging import TemporalBaggingClassifier
        return TemporalBaggingClassifier(algo, n_bags=n_bags, seed=seed, params=overrides)
    deep = overrides.pop("deep", None)          # réglages neuronaux explicites : ignorés des algorithmes à arbres
    stack = overrides.pop("stack", None)        # réglages d'empilement explicites : ignorés de tout algorithme sauf « Stacking »
    if algo == STACK_ALGO:
        return stacking_module.build_stacking(seed=seed, **{**_STACK_ACTIVE, **(stack or {}), **overrides})
    if algo in DL_ALGOS:
        from patrick.models.deep import build_deep_classifier
        gap = {"val_gap": int(options["gap"])} if options.get("deep_purged_validation") else {}
        return build_deep_classifier(algo, seed=seed, **{**_DEEP_ACTIVE, **(deep or {}), **gap, **overrides})
    if options:
        return apply_options(algo, _plain_classifier(algo, seed, _with_model_params(algo, options, overrides)), options)
    return _plain_classifier(algo, seed, overrides)


def _with_model_params(algo: str, options: dict, overrides: dict) -> dict:
    """`overrides` plus les options qui sont des paramètres du modèle lui-même."""
    if algo == "LightGBM" and options.get("lgbm_subsample_freq"):
        return {"subsample_freq": int(options["lgbm_subsample_freq"]), **overrides}
    if algo == "XGBoost" and options.get("cost_loss"):                            # QT37 ; ignoré d'un régresseur (`models/value.py`)
        return {"cost_weight": float(options["cost_loss"]), **overrides}
    return overrides


def _plain_classifier(algo: str, seed: int, overrides: dict):
    if algo == linear_module.ORDINAL_ALGO:
        return linear_module.build_ordinal(seed=seed, **overrides)
    if algo in (additive_module.ADDITIVE_ALGO, additive_module.GP_ALGO):          # QT34, QT35
        return additive_module.build(algo, seed=seed, **overrides)
    if algo in LINEAR_ALGOS:
        return linear_module.build_linear(seed=seed, **overrides)
    if algo == "XGBoost":
        params = {"n_estimators": 200, "max_depth": 4, "learning_rate": 0.05, "subsample": 0.8,
                      "colsample_bytree": 0.8, "min_child_weight": 3, "eval_metric": "mlogloss",
                      "objective": "multi:softprob", "random_state": seed, "n_jobs": MODEL_N_JOBS, "verbosity": 0}
        params.update(overrides)
        if "cost_weight" in params:
            from patrick.models.cost_loss import CostAwareXGBClassifier
            return CostAwareXGBClassifier(**params)
        return AnyLabelXGBClassifier(**params)
    if algo == "LightGBM":
        params = {"n_estimators": 200, "max_depth": 5, "learning_rate": 0.05, "num_leaves": 31,
                      "min_child_samples": 10, "subsample": 0.8, "class_weight": "balanced",
                      "random_state": seed, "verbose": -1, "n_jobs": MODEL_N_JOBS}
        params.update(overrides)
        return LGBMClassifier(**params)
    if algo == "RandomForest":
        params = {"n_estimators": 200, "max_depth": 6, "min_samples_leaf": 5,
                      "class_weight": "balanced", "random_state": seed, "n_jobs": MODEL_N_JOBS}
        params.update(overrides)
        return RandomForestClassifier(**params)
    if algo == "GradientBoosting":
        params = {"n_estimators": 200, "learning_rate": 0.05, "max_depth": 4,
                      "min_samples_leaf": 10, "subsample": 0.8, "random_state": seed}
        params.update(overrides)
        return GradientBoostingClassifier(**params)
    if algo == "CatBoost":
        params = {"iterations": 200, "depth": 6, "learning_rate": 0.05, "loss_function": "MultiClass",
                      "auto_class_weights": "Balanced", "random_state": seed, "verbose": False,
                      "allow_writing_files": False, "thread_count": MODEL_N_JOBS}
        params.update(overrides)
        return CatBoostClassifier(**params)
    raise ValueError(f"Unknown ML algo: '{algo}' (expected: {ML_ALGOS + LINEAR_ALGOS + DL_ALGOS})")
