"""Optuna hyperparameter search (TPE + MedianPruner, purged/embargoed
time-series CV) — VIX_FINAL_OPTUNA methodology: on this project, fine tuning
improved 1 config out of 10 (average delta -0.0145) — most of the gain comes
from model/feature choice, not fine tuning, but the step remains
occasionally useful.

F02 -- the inner CV used `TimeSeriesSplit(n_splits)` with no gap: the last
training rows of each split carried labels (forward returns over `horizon`
bars) overlapping the validation rows' label windows, so hyperparameters
were chosen on a leaky score. Train and validation are now separated by the
same number of rows the outer walk-forward removes (`inner_cv_gap`).
"""
from __future__ import annotations

import logging

import numpy as np
import optuna
from sklearn.model_selection import TimeSeriesSplit

from patrick.config import defaults as D
from patrick.models.registry import get_classifier
from patrick.models.samplers import get_sampler
from patrick.pipeline import pause
from patrick.tuning import patience as patience_lib
from patrick.tuning.bounds import search_space
from patrick.validation.metrics import metrics

logger = logging.getLogger(__name__)

optuna.logging.set_verbosity(optuna.logging.WARNING)


def safe_resample(sampler_name: str, seed: int, X: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Applies the configured sampler, falling back to the raw `(X, y)` when
    it cannot fit-resample this fold/split's data (e.g. a class too small for
    SMOTE's k-neighbors). Shared by the per-trial Optuna CV loop below
    (`tune_config`) and the main scan's `_fit_eval`
    (`pipeline/engine.py`) -- previously an identical try/except duplicated
    in both places."""
    try:
        return get_sampler(sampler_name, seed).fit_resample(X, y)
    except Exception as exc:  # noqa: BLE001 -- imblearn samplers raise various errors on small classes; documented raw fallback
        logger.debug("imblearn samplers raise various errors on small classes; documented raw fallback : %s: %s", type(exc).__name__, exc)
        return X, y


def suggest_params(trial: optuna.Trial, algo: str, bounds: dict | None = None) -> dict:
    """`bounds` (Phase 1, feature/hyperparams-ui): optional per-run override
    of the [low, high] search bounds, keyed `{algo: {param: [low, high]}}`
    (see `RunConfig.tuning.optuna_bounds`, `webapp/forms.py::
    _parse_optuna_bounds`). Any algo/param absent from `bounds` -- including
    `bounds=None` entirely, the default -- falls back to
    `D.DEFAULT_OPTUNA_BOUNDS`, IDENTICAL to the ranges historically hardcoded
    here: a run that does not customize the search space searches exactly
    the same one as before this parameter existed. The structure of the
    search itself (which params exist, int vs float, log-scale) is NOT
    overridable -- only its extent -- and stays declared in
    `D.OPTUNA_PARAM_SPECS`."""
    # Réseaux de neurones : structure et bornes par défaut dans `DL_*` (hors `DEFAULT_OPTUNA_BOUNDS`, voir `config/defaults.py`).
    specs = D.OPTUNA_PARAM_SPECS.get(algo) or D.DL_OPTUNA_PARAM_SPECS.get(algo) or D.LINEAR_OPTUNA_PARAM_SPECS.get(algo)
    if specs is None:
        raise ValueError(f"Unknown algo for Optuna: '{algo}'")
    default_bounds = (D.DEFAULT_OPTUNA_BOUNDS.get(algo) or D.DL_DEFAULT_OPTUNA_BOUNDS.get(algo)
                      or D.LINEAR_DEFAULT_OPTUNA_BOUNDS[algo])
    algo_bounds = (bounds or {}).get(algo) or {}
    out = {}
    for name, spec in specs.items():
        lo, hi = algo_bounds.get(name) or default_bounds[name]
        if spec["type"] == "int":
            out[name] = trial.suggest_int(name, int(lo), int(hi))
        else:
            out[name] = trial.suggest_float(name, float(lo), float(hi), log=bool(spec.get("log", False)))
    return out


# Part of every persisted study name (`study_name_for`): `patrick resume`
# reloads a study by name, and trials scored under a different inner-CV
# protocol (the unpurged one before F02) are not comparable.
INNER_CV_VERSION = "cvpurged1"


def study_name_for(run_name: str, config_hash: str, horizon: int, regime: str, n_feat: int,
                   sampler_name: str, algo: str) -> str:
    return (f"{run_name}_{config_hash}_h{horizon}_{regime}_N{n_feat}_{sampler_name}_{algo}"
            f"_{INNER_CV_VERSION}")


def inner_cv_gap(horizon: int, embargo_bars: int | None = None, purge: bool = False,
                 embargo_enabled: bool = True) -> int:
    """Rows left out between each inner train block and its validation
    block -- mirrors the outer walk-forward (`_FoldContext.prepare`): purge
    (`horizon` rows, if enabled) + embargo (`embargo_bars`, `None` -> derived
    from the horizon, if enabled), never less than `horizon`: label windows
    of train and validation rows must never overlap, whatever the toggles."""
    h = max(int(horizon), 1)
    e = (h if embargo_bars is None else max(int(embargo_bars), 0)) if embargo_enabled else 0
    return max((h if purge else 0) + e, h)


class InnerCVInfeasible(ValueError):
    """Not enough rows for even a 2-split purged inner CV at this horizon."""


_MIN_INNER_TRAIN_ROWS = 20


def feasible_inner_splits(n_rows: int, cv_splits: int, gap: int) -> int:
    """Largest number of inner splits in [2, cv_splits] leaving at least
    `_MIN_INNER_TRAIN_ROWS` rows in the first train block once `gap` rows are
    removed (`TimeSeriesSplit` default test size: n // (splits + 1)). Long
    horizons (252/504/756 bars) can exhaust a short train set: fewer, longer
    splits are used before giving up (`InnerCVInfeasible`)."""
    for k in range(max(int(cv_splits), 2), 1, -1):
        if n_rows - gap - k * (n_rows // (k + 1)) >= _MIN_INNER_TRAIN_ROWS:
            return k
    raise InnerCVInfeasible(
        f"{n_rows} rows cannot hold a purged inner CV with a {gap}-row gap "
        f"(needs >= {_MIN_INNER_TRAIN_ROWS} rows in the first train block).")


def _direction_auc(clf, X_va: np.ndarray, y_va: np.ndarray, digits: int | None = 4) -> float:
    """AUC de P(hausse) du classifieur contre la direction réelle ; 0,5 quand elle n'est pas définie."""
    from patrick.models import calibration as calibration_lib
    from patrick.validation import direction

    if not hasattr(clf, "predict_proba"):
        return 0.5
    try:
        p_up = calibration_lib.p_up_from_proba(clf.predict_proba(X_va), list(getattr(clf, "classes_", [])))
    except (AttributeError, ValueError):
        return 0.5
    if p_up is None or len(p_up) != len(y_va):
        return 0.5
    auc = direction.direction_metrics(np.isin(np.asarray(y_va), calibration_lib.UP_CLASSES), p_up,
                                      digits=digits)[direction.METRIC_AUC]
    return 0.5 if np.isnan(auc) else float(auc)


def make_pruner(name: str, n_steps: int) -> optuna.pruners.BasePruner:
    """A37 (200 idées, 2026-12-09) : l'élagueur des essais. Chaque essai rapporte son score après chaque pli de la validation
    interne (`trial.report(..., i)`) : « median » (le comportement d'avant) coupe un essai sous la médiane des autres au même pli ;
    « hyperband » répartit les essais en tranches qui reçoivent 1, puis 3... plis (ressource = nombre de plis, `n_steps` au plus)."""
    if name == "median":
        return optuna.pruners.MedianPruner()
    if name == "hyperband":
        return optuna.pruners.HyperbandPruner(min_resource=1, max_resource=max(1, int(n_steps)), reduction_factor=3)
    raise ValueError(f"élagueur Optuna inconnu : {name!r} (median ou hyperband)")


def tune_config(X: np.ndarray, y: np.ndarray, algo: str, sampler_name: str,
                 n_trials: int = 100, cv_splits: int = 3, seed: int = 42,
                 storage_path: str | None = None, study_name: str | None = None,
                 bounds: dict | None = None, horizon: int = 1,
                 embargo_bars: int | None = None, purge: bool = False,
                 embargo_enabled: bool = True, registry=None, criterion: str = "F1_dir",
                 r: np.ndarray | None = None, metric_digits: int | None = 4, pruner: str = "median",
                 storage_timeout_s: float | None = None, fixed_params: dict | None = None,
                 patience: int = 0, start_params: dict | None = None) -> tuple[dict, float]:
    """`storage_path`/`study_name` (Phase 3.2, `patrick resume`): persists
    the study in a dedicated SQLite file (`optuna.db`, never `patrick.db` —
    Optuna's internal schema changes between versions, must not be coupled
    to the business tables) instead of keeping it in memory.
    `load_if_exists=True` resumes a study already started under this name
    rather than recreating an empty one: an interrupted `patrick run`/
    `patrick resume` (worker killed, process/machine restarted) that
    relaunches the same run resumes the trials already done for this config
    instead of starting from zero. Default behavior (both None) unchanged:
    in-memory study, lost at the end of the call.

    `bounds` (Phase 1, feature/hyperparams-ui): forwarded as-is to
    `suggest_params` -- see its docstring. `None` (default) preserves the
    exact search space hardcoded before this parameter existed.

    `horizon`/`embargo_bars`/`purge`/`embargo_enabled` (F02): the rows of
    `X` are in chronological order; see `inner_cv_gap`. Rows removed
    upstream (flat labels, regime filter) only widen the real separation in
    bars.

    `registry` (F03): optional Optuna callback -- typically
    `tracking.db.TrialRecorder` -- called once per finished trial, so every
    evaluated configuration reaches the DSR's `n_trials`.

    `criterion` : `F1_dir` (défaut, le comportement d'avant) ou `AUC_dir` -- l'AUC de P(hausse) contre la direction réelle sur le bloc de
    validation (`validation/direction.py`), sans seuil ; un bloc à une seule direction vaut 0,5 (neutre).

    `metric_digits` (A11) : décimales des mesures notées (4 : règle de tout run enregistré ; `None` : aucun arrondi, run neuf).

    `fixed_params` : arguments du modèle communs à tous les essais (options d'ajustement du run, `models/fit_options.py`) ; jamais dans
    les paramètres rendus.

    `patience` (OP30) : l'étude s'arrête après ce nombre d'essais finis sans gain (0 = jamais) ; relu à la reprise. `start_params` (OP31) :
    réglages essayés en premier dans une étude vide (ceux du champion), sans changer le nombre d'essais."""
    fixed = fixed_params or {}
    callbacks = [registry] if registry is not None else None
    if patience:
        callbacks = [*(callbacks or []), patience_lib.stopper(patience)]
    first = patience_lib.starting_point(algo, start_params, {k: (lo, hi) for k, (lo, hi, _s) in search_space(algo, bounds).items()})
    gap = inner_cv_gap(horizon, embargo_bars, purge, embargo_enabled)
    n_splits = feasible_inner_splits(len(X), cv_splits, gap)

    def objective(trial: optuna.Trial) -> float:
        params = suggest_params(trial, algo, bounds)
        tscv = TimeSeriesSplit(n_splits=n_splits, gap=gap)
        scores = []
        for i, (tr_idx, va_idx) in enumerate(tscv.split(X)):
            pause.checkpoint()
            X_tr, X_va = X[tr_idx], X[va_idx]
            y_tr, y_va = y[tr_idx], y[va_idx]
            if r is not None:
                # Objectif « valeur exacte » : régresseur nu (la distribution des erreurs ne change pas le classement), noté sur
                # l'IC ou le R² hors échantillon du bloc de validation.
                from patrick.models import value as value_lib
                reg = value_lib.get_regressor(algo, seed=seed, **fixed, **params)
                reg.fit(X_tr, r[tr_idx])
                vm = value_lib.value_metrics(r[va_idx], np.asarray(reg.predict(X_va)).ravel())
                key = criterion if criterion in ("IC", "R2_oos") else "IC"
                scores.append(vm[key] if vm[key] is not None else 0.0)
                trial.report(float(np.mean(scores)), i)
                if trial.should_prune():
                    raise optuna.TrialPruned()
                continue
            Xr, yr = safe_resample(sampler_name, seed, X_tr, y_tr)
            clf = get_classifier(algo, seed=seed, **fixed, **params)
            clf.fit(Xr, yr)
            if criterion == "AUC_dir":
                scores.append(_direction_auc(clf, X_va, y_va, metric_digits))
            else:
                met = metrics(y_va, clf.predict(X_va), digits=metric_digits)
                scores.append(met["F1_dir"])
            trial.report(float(np.mean(scores)), i)
            if trial.should_prune():
                raise optuna.TrialPruned()
        return float(np.mean(scores))

    sampler = optuna.samplers.TPESampler(seed=seed)
    pruner_obj = make_pruner(pruner, n_splits)
    if storage_path:
        if not study_name:
            raise ValueError("study_name required when storage_path is provided (identifies the study to resume).")
        storage: object = f"sqlite:///{storage_path}"
        if storage_timeout_s is not None:            # A1 : plusieurs processus écrivent le même fichier (une étude chacun)
            storage = optuna.storages.RDBStorage(storage, engine_kwargs={"connect_args": {"timeout": storage_timeout_s}})
        study = optuna.create_study(
            direction="maximize", sampler=sampler, pruner=pruner_obj,
            storage=storage, study_name=study_name, load_if_exists=True,  # type: ignore[arg-type]
        )
        # Counts ALL trials already in the database (including pruned/failed)
        # for this study, not just this call's -> a resume only relaunches
        # the remaining balance rather than `n_trials` extra trials every time.
        # Un essai laissé « RUNNING » par un processus tué (PC éteint) n'a jamais fini : il ne compte pas dans le budget (sinon la reprise fait
        # un essai de moins par interruption) et passe en échec au lieu de rester en cours pour toujours.
        stale = [t.number for t in study.trials if t.state == optuna.trial.TrialState.RUNNING]
        for number in stale:
            study.tell(number, state=optuna.trial.TrialState.FAIL)
        n_remaining = max(n_trials - (len(study.trials) - len(stale)), 0)
        if first and not study.trials:
            study.enqueue_trial(first)
        if n_remaining and not patience_lib.exhausted(study, patience):
            study.optimize(objective, n_trials=n_remaining, show_progress_bar=False, callbacks=callbacks)
    else:
        study = optuna.create_study(direction="maximize", sampler=sampler, pruner=pruner_obj)
        if first:
            study.enqueue_trial(first)
        study.optimize(objective, n_trials=n_trials, show_progress_bar=False, callbacks=callbacks)
    return study.best_params, study.best_value


# --------------------------------------------------------------------------- A1 : études en parallèle

ENV_TUNING_JOBS = "PATRICK_TUNING_JOBS"


def tuning_jobs(task_count: int) -> int:
    """Processus pour les études Optuna d'un run : `PATRICK_TUNING_JOBS` (défaut 1 = code séquentiel d'origine), plafonné par les
    cœurs et la mémoire libre (`cap_workers`)."""
    import os

    from patrick.system.resource_budget import cap_workers
    try:
        requested = int(os.environ.get(ENV_TUNING_JOBS, "1"))
    except ValueError:
        return 1
    return cap_workers(requested, task_count) if requested > 1 else 1


def init_storage(storage_path: str) -> None:
    """Crée le schéma d'`optuna.db` dans le parent avant d'y lancer plusieurs processus (sinon ils le créent ensemble et se heurtent)."""
    optuna.storages.RDBStorage(f"sqlite:///{storage_path}")


def tune_config_task(*, recorder: tuple[str, str, int, str, str], **kwargs) -> tuple:
    """Une étude dans un processus de calcul (A1) : sa propre connexion à la base pour enregistrer chaque essai fini (F03, comme
    `TrialRecorder` dans le parent) et un délai d'attente long sur `optuna.db`, que les autres études écrivent en même temps.
    Renvoie `("ok", best_params, best_value)` ou `("infeasible", message)`."""
    from patrick.tracking import db as trackdb

    db_path, target, horizon, run_id, detail = recorder
    conn = trackdb.connect(db_path)
    try:
        registry = trackdb.TrialRecorder(conn, target, horizon, run_id=run_id, detail=detail)
        try:
            best_params, best_value = tune_config(**kwargs, registry=registry, storage_timeout_s=120.0)
        except InnerCVInfeasible as exc:
            return ("infeasible", str(exc))
        return ("ok", best_params, best_value)
    finally:
        conn.close()
