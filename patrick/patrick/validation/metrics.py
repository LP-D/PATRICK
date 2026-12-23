"""Metrics for the 4-class scheme (direction + amplitude) — reuses
`metrics()` from VIX_FINAL_ML_SCAN, with the `ravel()` fix (CatBoost
`unhashable numpy.ndarray` bug, see PR #31 on LP-D/claude) wired in from the
start rather than bolted on afterward.

Phase 0.7: balanced accuracy, MCC and AUC (ovr) added as primary metrics —
raw accuracy (`Acc_dir`, kept for compatibility) is misleading on imbalanced
classes (60% majority -> "80% accuracy" while learning nothing). F1_dir
remains the pipeline's ranking/tuning metric (continuity with the original
VIX project's F1_dir≈0.610 reference); balanced accuracy/MCC/AUC are always
computed and displayed alongside, never silently substituted for F1_dir.
"""
from __future__ import annotations

import logging

import numpy as np
from sklearn.metrics import (
    accuracy_score,
    balanced_accuracy_score,
    f1_score,
    matthews_corrcoef,
    roc_auc_score,
)

logger = logging.getLogger(__name__)

_DIR_MAP = {0: "DOWN", 1: "DOWN", 2: "UP", 3: "UP"}
_ALL_CLASSES = [0, 1, 2, 3]


def align_proba(y_proba: np.ndarray | None, classes) -> np.ndarray | None:
    """Probabilités (n, K) -> (n, 4) dans l'ordre des classes 0..3, avec 0 pour une classe que le modèle n'a jamais vue à l'entraînement.
    Sans cela, un pli d'entraînement sans l'une des quatre classes donnait trois colonnes et `roc_auc_score(labels=[0, 1, 2, 3])` levait
    une erreur : l'AUC disparaissait en silence. `classes` : étiquettes des colonnes, comme `clf.classes_`."""
    if y_proba is None or classes is None:
        return y_proba
    y_proba = np.asarray(y_proba, dtype=float)
    labels = [int(c) for c in classes]
    if y_proba.ndim != 2 or y_proba.shape[1] != len(labels) or not set(labels) <= set(_ALL_CLASSES):
        return y_proba
    out = np.zeros((len(y_proba), len(_ALL_CLASSES)))
    for column, label in enumerate(labels):
        out[:, label] = y_proba[:, column]
    return out


def rounded(value, digits: int | None):
    """Arrondi d'une mesure : `digits` décimales (4, règle de tout run enregistré), ou aucun arrondi (`None`, run neuf, A11)."""
    return float(value) if digits is None else round(value, digits)


def ranked_probability_score(y_true, proba) -> float | None:
    """I4 : Ranked Probability Score moyen des 4 classes ORDONNÉES (DOWN_FORT < DOWN < UP < UP_FORT) : somme des écarts quadratiques
    entre probabilités cumulées prédites et réalisées, divisée par K - 1 (0 = parfait, 1 = certitude sur la mauvaise extrémité). À la
    différence de la log-loss ou du Brier multiclasse, se tromper d'une classe coûte moins que de deux. `proba` : (n, 4) dans l'ordre
    0..3 (`align_proba`). None sans probabilités utilisables."""
    if proba is None:
        return None
    p = np.asarray(proba, dtype=float)
    y = np.asarray(y_true).ravel().astype(int)
    if p.ndim != 2 or p.shape != (len(y), len(_ALL_CLASSES)) or not len(y) or not np.isfinite(p).all():
        return None
    observed = np.zeros_like(p)
    observed[np.arange(len(y)), np.clip(y, 0, len(_ALL_CLASSES) - 1)] = 1.0
    diff = np.cumsum(p, axis=1) - np.cumsum(observed, axis=1)
    return float(np.mean(np.sum(diff[:, :-1] ** 2, axis=1) / (len(_ALL_CLASSES) - 1)))


def multiclass_log_loss(y_true, proba, eps: float = 1e-15) -> float | None:
    """I4 : log-loss multiclasse moyenne (probabilités bornées à `eps`). None sans probabilités utilisables."""
    if proba is None:
        return None
    p = np.asarray(proba, dtype=float)
    y = np.asarray(y_true).ravel().astype(int)
    if p.ndim != 2 or p.shape != (len(y), len(_ALL_CLASSES)) or not len(y) or not np.isfinite(p).all():
        return None
    return float(-np.mean(np.log(np.clip(p[np.arange(len(y)), np.clip(y, 0, len(_ALL_CLASSES) - 1)], eps, 1.0))))


def metrics(y_true, y_pred, y_proba: np.ndarray | None = None, digits: int | None = 4) -> dict:
    """`digits` (A11 des 200 idées, 2026-12-08) : 4 décimales pour tout run enregistré (`validation.metric_digits`) ; aucun arrondi pour
    un run neuf -- l'arrondi créait des ex-aequo artificiels dans le classement, la règle 1-SE et le PBO."""
    # [FIX] CatBoostClassifier.predict() returns a 2D array (n,1) for
    # multiclass -> iterating over it gives unhashable sub-arrays as dict
    # keys. Systematic ravel, regardless of the algo.
    y_true = np.asarray(y_true).ravel()
    y_pred = np.asarray(y_pred).ravel()

    yd_t = [_DIR_MAP[y] for y in y_true]
    yd_p = [_DIR_MAP[y] for y in y_pred]
    m = {
        "F1_4cls": rounded(f1_score(y_true, y_pred, average="macro", zero_division=0), digits),
        "Acc_dir": rounded(accuracy_score(yd_t, yd_p), digits),
        "F1_dir": rounded(f1_score(yd_t, yd_p, average="macro", zero_division=0), digits),
        "BalAcc_4cls": rounded(balanced_accuracy_score(y_true, y_pred), digits),
        "MCC_4cls": rounded(matthews_corrcoef(y_true, y_pred), digits),
    }

    # AUC (one-vs-rest, macro): requires probabilities and at least 2 classes
    # actually present in y_true — otherwise (fold too small, rare regime)
    # NaN rather than an exception that would abort the whole scan.
    if y_proba is not None and len(np.unique(y_true)) >= 2:
        try:
            m["AUC_ovr_4cls"] = rounded(
                roc_auc_score(y_true, y_proba, multi_class="ovr",
                               average="macro", labels=_ALL_CLASSES),
                digits,
            )
        except ValueError as exc:
            # Probabilités de forme inattendue (colonnes non alignées par `align_proba`) : l'AUC manque, on le dit au lieu de le taire.
            logger.warning("AUC_ovr_4cls non calculable (%s, probabilités de forme %s)", exc, np.shape(y_proba))
            m["AUC_ovr_4cls"] = np.nan
    else:
        m["AUC_ovr_4cls"] = np.nan
    # I4 (200 idées, 2026-12-08) : scores propres sur les 4 probabilités, calculés à l'évaluation (pas besoin de les relire en base).
    rps, logloss = ranked_probability_score(y_true, y_proba), multiclass_log_loss(y_true, y_proba)
    m["RPS_4cls"] = np.nan if rps is None else rounded(rps, digits)
    m["LogLoss_4cls"] = np.nan if logloss is None else rounded(logloss, digits)

    ui = [i for i, y in enumerate(y_true) if _DIR_MAP[y] == "UP"]
    di = [i for i, y in enumerate(y_true) if _DIR_MAP[y] == "DOWN"]
    if len(ui) >= 10:
        yt = ["FORT" if y_true[i] == 3 else "FAIBLE" for i in ui]
        yp = ["FORT" if y_pred[i] == 3 else "FAIBLE" for i in ui]
        m["F1_UP_FORT"] = rounded(f1_score(yt, yp, pos_label="FORT", average="binary",
                                            zero_division=0), digits)
    else:
        m["F1_UP_FORT"] = np.nan
    if len(di) >= 10:
        yt = ["FORT" if y_true[i] == 0 else "FAIBLE" for i in di]
        yp = ["FORT" if y_pred[i] == 0 else "FAIBLE" for i in di]
        m["F1_DOWN_FORT"] = rounded(f1_score(yt, yp, pos_label="FORT", average="binary",
                                              zero_division=0), digits)
    else:
        m["F1_DOWN_FORT"] = np.nan
    return m


def crps_sample(y, point, residuals) -> np.ndarray:
    """CRPS (Continuous Ranked Probability Score) d'une prévision de valeur exacte, ligne à ligne (QT15, lot J du 2026-12-23).

    La prévision d'un modèle de valeur est un point ET la loi de ses erreurs hors échantillon (`ValueModel.residuals_`) : la loi prévue est
    `point + résidu`. Le CRPS note cette loi entière, dans l'unité du rendement, et se réduit à l'erreur absolue quand il n'y a pas
    d'incertitude annoncée. Calcul exact sur l'échantillon de résidus : E|X - y| - ½ E|X - X'|. Plus bas = mieux. NaN sans résidu."""
    y, point = np.asarray(y, dtype=float).ravel(), np.asarray(point, dtype=float).ravel()
    r = np.sort(np.asarray(residuals, dtype=float).ravel())
    r = r[np.isfinite(r)]
    m = len(r)
    if m == 0:
        return np.full(len(y), np.nan)
    spread = float(2 * (r * (2 * np.arange(1, m + 1) - m - 1)).sum() / m ** 2)      # E|X - X'|
    cum = np.concatenate([[0.0], np.cumsum(r)])
    z = y - point
    k = np.searchsorted(r, z, side="right")
    distance = (z * (2 * k - m) + cum[m] - 2 * cum[k]) / m                           # E|résidu - z|
    return distance - 0.5 * spread
