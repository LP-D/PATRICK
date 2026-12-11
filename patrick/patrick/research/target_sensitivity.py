"""A34 (200 idées, 2026-12-11) : sensibilité des résultats aux paramètres de la cible figés par l'ADR 0008 (bande plate à
`flat_vol_mult` = 0,25 volatilité, bornes faible / fort aux quantiles 25 / 75).

Mesure : un même modèle simple et fixe (régression logistique multinomiale sur six variables de la cible elle-même : rendements
1 / 5 / 20 jours, volatilités 20 / 60 jours, écart à la moyenne 50 jours), en walk-forward à fenêtre croissante sur la seconde moitié de
l'historique, seuils et régimes ajustés sur le seul entraînement de chaque pli (`build_target`), entraînement purgé des `horizon`
derniers jours et privé des jours plats. Les lignes évaluées et la direction jugée (signe du rendement) sont LES MÊMES pour chaque
réglage : seule la façon d'entraîner change, donc toute différence de AUC directionnelle ou de Brier vient du paramètre.

Un modèle fixe et simple plutôt que le pipeline complet : on mesure la sensibilité de l'ÉTIQUETTE, pas celle d'une recherche de modèle
dont la variance (choix de variables, d'algorithme, d'hyperparamètres) noierait l'effet."""
from __future__ import annotations

from dataclasses import replace
from itertools import pairwise

import numpy as np
import pandas as pd

from patrick.features.target import METHOD_2, TargetSpec, build_target

SETTINGS: dict[str, TargetSpec] = {
    "base": replace(METHOD_2, sign_first=True),
    "flat_0.20": replace(METHOD_2, sign_first=True, flat_vol_mult=0.20),
    "flat_0.30": replace(METHOD_2, sign_first=True, flat_vol_mult=0.30),
    "q_20_80": replace(METHOD_2, sign_first=True, class_quantiles=(0.20, 0.80)),
}
N_FOLDS = 5
TEST_FRACTION = 0.5
MIN_ROWS = 750


def _features(s: pd.Series) -> pd.DataFrame:
    r1 = s.pct_change()
    return pd.DataFrame({"r1": r1, "r5": s.pct_change(5), "r20": s.pct_change(20), "vol20": r1.rolling(20).std(),
                         "vol60": r1.rolling(60).std(), "ma50": s / s.rolling(50).mean() - 1}, index=s.index)


def walk_forward(series: pd.Series, horizon: int, spec: TargetSpec, n_folds: int = N_FOLDS,
                 test_fraction: float = TEST_FRACTION) -> pd.DataFrame:
    """Prédictions hors échantillon (`p_up`, `up`, classe) des plis ; `up` = rendement à l'horizon > 0 (jours à rendement nul exclus)."""
    from sklearn.linear_model import LogisticRegression
    from sklearn.preprocessing import StandardScaler

    s = series.dropna().astype(float)
    X_all = _features(s)
    n = len(s)
    bounds = np.linspace(int(n * (1 - test_fraction)), n - horizon, n_folds + 1).astype(int)
    out = []
    for start, stop in pairwise(bounds):
        target, _, _ = build_target(s, horizon, int(start), spec=spec)
        flat = target.attrs.get("flat", pd.Series(False, index=target.index))
        ret = target.attrs["ret"]
        X = X_all.reindex(target.index)
        ok = X.notna().all(axis=1)
        purge_date = s.index[max(int(start) - horizon, 0)]
        train = ok & (target.index < purge_date) & ~flat.reindex(target.index).fillna(False).astype(bool)
        test = ok & (target.index >= s.index[int(start)]) & (target.index < s.index[int(stop)]) & (ret != 0)
        if train.sum() < 100 or test.sum() == 0 or target[train].nunique() < 2:
            continue
        scaler = StandardScaler().fit(X[train])
        model = LogisticRegression(max_iter=2000).fit(scaler.transform(X[train]), target[train])
        proba = model.predict_proba(scaler.transform(X[test]))
        p_up = proba[:, [i for i, c in enumerate(model.classes_) if c >= 2]].sum(axis=1)
        out.append(pd.DataFrame({"p_up": p_up, "up": (ret[test] > 0).astype(int).to_numpy(), "label": target[test].to_numpy(),
                                 "flat_train_share": float(flat[target.index < purge_date].mean())}, index=target.index[test]))
    return pd.concat(out) if out else pd.DataFrame(columns=["p_up", "up", "label", "flat_train_share"])


def scores(pred: pd.DataFrame) -> dict:
    from sklearn.metrics import roc_auc_score

    if pred.empty or pred["up"].nunique() < 2:
        return {"n": len(pred), "auc_dir": None, "brier_up": None}
    return {"n": len(pred), "auc_dir": float(roc_auc_score(pred["up"], pred["p_up"])),
            "brier_up": float(np.mean((pred["p_up"] - pred["up"]) ** 2)),
            "strong_share": float(pred["label"].isin([0, 3]).mean()), "flat_train_share": float(pred["flat_train_share"].mean())}


def sensitivity(series: pd.Series, horizon: int, settings: dict[str, TargetSpec] | None = None) -> dict | None:
    """`{réglage: scores}` plus l'écart de chaque réglage au réglage `base` ; None pour un historique trop court."""
    if series.dropna().shape[0] < MIN_ROWS:
        return None
    settings = settings or SETTINGS
    res = {name: scores(walk_forward(series, horizon, spec)) for name, spec in settings.items()}
    base = res.get("base") or {}
    for name, r in res.items():
        if name != "base" and r.get("auc_dir") is not None and base.get("auc_dir") is not None:
            r["d_auc"] = r["auc_dir"] - base["auc_dir"]
            r["d_brier"] = r["brier_up"] - base["brier_up"]
    return res
