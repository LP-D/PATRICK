"""Tests de Diebold-Mariano du pipeline contre les baselines : pertes, meilleure baseline du pli, DM sur le score de Brier et sur la
log-perte de P(hausse), avec Giacomini-White en complément.

A20 (200 idées, 2026-12-11) : fonctions pures sorties de `pipeline/engine.py` telles quelles ; `engine` les réexporte (mêmes noms)."""
from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from patrick.core.numeric import is_nan
from patrick.core.run_log import run_logger
from patrick.validation.diebold_mariano import diebold_mariano
from patrick.validation.giacomini_white import giacomini_white

log = run_logger()

if TYPE_CHECKING:
    from patrick.pipeline.engine import FoldData


# Phase X5 -- kind exposed in config (validation.baseline_by_asset_class) ->
# internal key of `fd.baseline_predictions`/`fd.baselines` (`validation/baselines.py`).
_BASELINE_KIND_TO_KEY = {
    "persistence": "BASELINE_persistence",
    "majority": "BASELINE_majority",
    "majority_by_regime": "BASELINE_majority_by_regime",
    "har_rv": "BASELINE_har_rv",
    "momentum_20": "BASELINE_momentum_20",
    "momentum_5": "BASELINE_momentum_5",
    "random_walk_no_drift": "BASELINE_random_walk_no_drift",
    "random_walk_drift": "BASELINE_random_walk_drift",
}
# Fixed common reference (X5): allows comparing asset classes to each other
# on an equal footing, never configurable (unlike the class-specific
# baseline, see `baseline_by_asset_class`).
_COMMON_BASELINE_KEY = "BASELINE_persistence"


def _best_baseline_among(fd: FoldData, candidate_keys: list[str]) -> tuple[str | None, np.ndarray | None]:
    """Among `candidate_keys` (`BASELINE_*` keys actually computed for this
    fold), keeps the one with the highest F1_dir -- same empirical selection
    logic as the historical behavior (a single "best on this fold"
    baseline), but restricted to the set relevant to the target's asset
    class rather than all baselines combined."""
    best_name, best_pred, best_f1 = None, None, -1.0
    for key in candidate_keys:
        pred = (fd.baseline_predictions or {}).get(key)
        if pred is None:
            continue
        f1 = (fd.baselines or {}).get(key, {}).get("F1_dir")
        if f1 is not None and not is_nan(f1) and f1 > best_f1:
            best_f1, best_name, best_pred = f1, key, pred
    return best_name, best_pred


def _dm_losses(y_true, y_pred, loss: str) -> np.ndarray:
    """Erreur 0/1 par ligne. `"class4"` : classe exacte parmi les 4 (méthode 1 : une baseline qui prédit toujours la classe 2 y est
    battue par un modèle qui ne devine que l'amplitude). `"direction"` : sens hausse (classes 2 et 3) contre baisse (0 et 1), ce que
    le fonds négocie (méthode 2)."""
    y_true, y_pred = np.asarray(y_true).ravel(), np.asarray(y_pred).ravel()
    if loss == "direction":
        return ((y_pred >= 2) != (y_true >= 2)).astype(float)
    return (y_pred != y_true).astype(float)


def _dm_against_baselines(y_true, y_pred, baseline_predictions: dict | None,
                          class_name: str | None, horizon: int, loss: str = "class4") -> dict:
    """Diebold-Mariano (0/1 loss, HLN) of the model against the
    class-specific baseline `class_name` and the common persistence
    baseline, all predicted on the same rows. A baseline absent from
    `baseline_predictions` gives `None` for its kind. `loss`: see `_dm_losses`."""
    y_true = np.asarray(y_true).ravel()
    loss_model = _dm_losses(y_true, y_pred, loss)

    def against(name: str | None) -> dict | None:
        pred = (baseline_predictions or {}).get(name) if name else None
        if pred is None:
            return None
        dm = diebold_mariano(loss_model, _dm_losses(y_true, pred, loss), h=horizon)
        if is_nan(dm["p_value"]):
            # Untestable (horizon too long for the sample, too few rows, undefined variance): "not computed", like a
            # missing baseline -- no `dm_result` row with an empty p-value, no NaN in the run summary.
            log.info(f"  [DM] h={horizon}d vs {name}: untestable ({dm['untestable_reason']}, n={dm['n_obs']}) -- not computed.")
            return None
        dm["baseline"] = name
        dm["loss"] = loss
        # I6 : l'avantage dépend-il de l'état ? Giacomini-White sur les mêmes pertes (informatif, à côté du DM)
        gw = giacomini_white(loss_model, _dm_losses(y_true, pred, loss), h=horizon)
        # non testable : absent (pas de NaN dans le résumé du run, comme le DM)
        dm["gw"] = None if is_nan(gw["p_value"]) else {**gw, "slope": None if is_nan(gw["slope"]) else gw["slope"]}
        return dm

    return {"class_specific": against(class_name), "common": against(_COMMON_BASELINE_KEY)}


def dm_brier(y_true, p_up, train_up_rate: float, horizon: int) -> dict | None:
    """Diebold-Mariano sur le score CONTINU : erreur quadratique de P(hausse) du modèle contre celle d'une baseline probabiliste constante (le
    taux de hausse de l'entraînement). `None` sans probabilité ou sans ligne exploitable. Une perte 0/1 jette la confiance du modèle."""
    if p_up is None or train_up_rate is None:
        return None
    y = (np.asarray(y_true, dtype=float).ravel() >= 2).astype(float)
    p = np.asarray(p_up, dtype=float).ravel()
    if len(p) != len(y):
        return None
    ok = np.isfinite(p)
    if ok.sum() < 10:
        return None
    loss_model, loss_base = (p[ok] - y[ok]) ** 2, (float(train_up_rate) - y[ok]) ** 2
    dm = diebold_mariano(loss_model, loss_base, h=horizon)
    return {"baseline": "train_up_rate", "brier_model": float(loss_model.mean()), "brier_baseline": float(loss_base.mean()),
            "dm_stat": dm["dm_stat"], "p_value": dm["p_value"], "n_obs": dm["n_obs"]}


LOGLOSS_EPS = 1e-6           # P(hausse) bornée à [eps, 1 - eps] : une probabilité de 0 ou 1 ferait une perte infinie


def dm_logloss(y_true, p_up, train_up_rate: float, horizon: int) -> dict | None:
    """Diebold-Mariano sur la LOG-LOSS de P(hausse) contre la même baseline constante que `dm_brier` (taux de hausse de l'entraînement).
    Plus sévère que le Brier pour une probabilité confiante et fausse. `None` sans probabilité ou sans ligne exploitable."""
    if p_up is None or train_up_rate is None:
        return None
    y = (np.asarray(y_true, dtype=float).ravel() >= 2).astype(float)
    p = np.asarray(p_up, dtype=float).ravel()
    if len(p) != len(y):
        return None
    ok = np.isfinite(p)
    if ok.sum() < 10:
        return None
    pm = np.clip(p[ok], LOGLOSS_EPS, 1 - LOGLOSS_EPS)
    pb = float(np.clip(float(train_up_rate), LOGLOSS_EPS, 1 - LOGLOSS_EPS))
    yy = y[ok]
    loss_model = -(yy * np.log(pm) + (1 - yy) * np.log(1 - pm))
    loss_base = -(yy * np.log(pb) + (1 - yy) * np.log(1 - pb))
    dm = diebold_mariano(loss_model, loss_base, h=horizon)
    return {"baseline": "train_up_rate", "logloss_model": float(loss_model.mean()), "logloss_baseline": float(loss_base.mean()),
            "dm_stat": dm["dm_stat"], "p_value": dm["p_value"], "n_obs": dm["n_obs"]}
