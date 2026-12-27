"""QT5 (25/12/2026) : température, isotone, Platt ou rien, sur les prédictions enregistrées de vrais champions NON calibrés. Lecture seule.

    python scripts/calibration_real_study.py [--models 400]

Aucun réentraînement : la carte de calibration est ajustée sur les premières lignes d'un segment jamais vu à l'entraînement, puis jugée sur la suite
(écart de `horizon` jours entre les deux). Deux jeux :
- `4 classes` : holdout des modèles qui ont enregistré leurs 4 probabilités ; mêmes fonctions qu'à l'entraînement (`models/calibration.py`) ;
- `hausse/baisse` : plis de test, P(hausse) seule (les 4 probabilités n'y sont pas gardées), beaucoup plus de lignes.
Score : Brier de P(hausse). Un tirage par MODÈLE ; incertitude par rééchantillonnage des ACTIFS. Rapport :
`docs/research/mesures-lot-a-2026-12-26.md`.
"""
from __future__ import annotations

import argparse
import sqlite3
import warnings

import numpy as np
import pandas as pd
from sklearn.base import BaseEstimator, ClassifierMixin

from patrick.config import defaults as D
from patrick.config.target_label import split_run_label
from patrick.core import paths
from patrick.core.direction_classes import UP_CLASSES
from patrick.models import calibration as cal

METHODS = ("temperature", "isotonic", "sigmoid")
MIN_CLASS_ROWS = 20


class Recorded(ClassifierMixin, BaseEstimator):
    """Classifieur déjà ajusté dont l'entrée EST la probabilité enregistrée."""

    def __init__(self, classes=(0, 1, 2, 3)):
        self.classes = classes
        self.classes_ = np.asarray(classes)

    def fit(self, X, y):
        return self

    def predict_proba(self, X):
        return np.asarray(X, dtype=float)

    def predict(self, X):
        return self.classes_[self.predict_proba(X).argmax(axis=1)]


def judge(proba: np.ndarray, y: np.ndarray, n_cal: int, gap: int, up: tuple[int, ...]) -> dict | None:
    clf = Recorded(tuple(range(proba.shape[1])))
    P, Y, Q, truth = proba[:n_cal], y[:n_cal], proba[n_cal + gap:], np.isin(y[n_cal + gap:], up).astype(float)
    if len(truth) < 60 or not cal.calibration_classes_match(clf, Y):
        return None

    def p_up(z, classes) -> np.ndarray:
        return np.asarray(z)[:, [list(classes).index(c) for c in up]].sum(axis=1)

    out = {}
    for method in ("aucune", *METHODS):
        if method == "aucune":
            p = p_up(Q, clf.classes_)
        else:
            used = cal.effective_method(method, clf, Y, MIN_CLASS_ROWS)
            fitted = cal.fit_prefit_calibrator(clf, P, Y, used)
            p = p_up(fitted.predict_proba(Q), fitted.classes_)
        out[method] = cal.brier_score(p, truth)
        out[f"ece_{method}"] = cal.expected_calibration_error(p, truth, strategy="quantile")
    out["base"] = float(np.mean((np.isin(Y, up).mean() - truth) ** 2))              # la fréquence de hausses des lignes de calibration
    return {**out, "n_cal": n_cal, "n": len(truth)}


def report(rows: list[dict], title: str) -> None:
    t = pd.DataFrame(rows)
    model = t.groupby(["symbol", "trial"]).mean(numeric_only=True).reset_index()
    print(f"\n## {title} : {len(model)} modèles, {model.symbol.nunique()} actifs, {len(t)} segments, {int(t.n_cal.median())} lignes de calibration, {int(t.n.sum())} jugées")
    for m in ("aucune", *METHODS, "base"):
        ece = "" if m == "base" else f"   ECE {model['ece_' + m].mean():.4f}"
        print(f"  {m:<12} Brier {model[m].mean():.4f}{ece}")
    rng = np.random.default_rng(26)
    groups = [g for _, g in model.groupby("symbol")]
    for a, b in (("temperature", "isotonic"), ("temperature", "aucune"), ("isotonic", "aucune"), ("temperature", "base"), ("isotonic", "base")):
        sums = np.array([[(g[a] - g[b]).sum(), len(g)] for g in groups])
        draws = sums[rng.integers(0, len(sums), (2000, len(sums)))].sum(axis=1)
        lo, hi = np.percentile(draws[:, 0] / draws[:, 1], [2.5, 97.5])
        d = model[a] - model[b]
        print(f"  {a} − {b} : {d.mean():+.4f} [{lo:+.4f} ; {hi:+.4f}]   {a} meilleure pour {100 * (d < 0).mean():.0f} % des modèles")
    split = model.groupby("horizon")[["aucune", "temperature", "isotonic", "base"]].mean().round(4)
    print(split.assign(modeles=model.groupby("horizon").size()).to_string())


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", type=int, default=400)
    a = ap.parse_args()
    warnings.filterwarnings("ignore")
    conn = sqlite3.connect(f"{(paths.data_root() / 'patrick.db').as_uri()}?mode=ro", uri=True)
    champions = conn.execute(
        "SELECT c.trial_id, c.target, c.horizon FROM champion c JOIN run r ON r.run_id = c.run_id "
        "WHERE COALESCE(json_extract(r.config_json, '$.models.calibration'), 0) = 0 AND c.horizon <= 30 ORDER BY c.trial_id").fetchall()
    champions = [c for c in champions if c[2] not in D.DESCRIPTIVE_HORIZONS]
    sql = ("SELECT fold_index, y_true, p_up, p_cls0, p_cls1, p_cls2, p_cls3 FROM prediction INDEXED BY sqlite_autoindex_prediction_1 "
           "WHERE trial_id = ? AND split = ? AND path_id = -1 AND y_true IS NOT NULL AND p_up IS NOT NULL ORDER BY ts")
    four, binary = [], []
    picked = set(np.random.default_rng(26).permutation(len(champions))[: a.models].tolist())
    for k, (trial, target, h) in enumerate(champions):
        key = {"trial": trial, "symbol": split_run_label(target)[0], "horizon": int(h)}
        rows = [r for r in conn.execute(sql, (trial, "holdout")) if r[3] is not None]
        if len(rows) >= 200:
            z = np.array([r[3:] for r in rows], dtype=float)
            if np.allclose(z.sum(axis=1), 1, atol=1e-3) and (res := judge(z, np.array([int(r[1]) for r in rows]), len(rows) // 2, h, UP_CLASSES)):
                four.append({**key, **res})
        if k in picked:
            t = pd.DataFrame(conn.execute(sql, (trial, "test")).fetchall()).iloc[:, :3]
            if t.empty:
                continue
            for _, f in t.groupby(0):
                p = f[2].to_numpy(dtype=float)
                y = np.isin(f[1].astype(int), UP_CLASSES).astype(int)
                if len(f) >= 300 and (res := judge(np.column_stack([1 - p, p]), y, 200, h, (1,))):
                    binary.append({**key, **res})
    for rows, title in ((four, "4 classes, holdout"), (binary, "hausse/baisse, plis de test")):
        if rows:
            report(rows, title)


if __name__ == "__main__":
    main()
