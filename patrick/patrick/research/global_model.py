"""Modèle global par classe d'actifs (I28 des 200 idées, 2026-12-11) : mesure, sans toucher au pipeline.

Le pipeline entraîne un modèle par cible. Ici, on mesure ce qu'apporterait UN modèle sur toutes les cibles d'un groupe (CAC 40,
méga-capitalisations US...), avec l'identifiant de l'actif en variable, dans le prolongement de l'ADR 0012 (actions dans leur vrai groupe).

- Mêmes variables simples pour chaque actif (sans échelle : rendements sur 1 à 252 séances, volatilités, écart aux moyennes mobiles,
  repli depuis le plus haut d'un an), étiquette : hausse à `horizon` séances.
- Hors échantillon : réajustement chaque année, coupure par DATE commune à tous les actifs, trou de `horizon` séances avant l'année
  testée. C'est la parade au risque de fuite entre actifs corrélés : aucune ligne d'entraînement, d'aucun actif, ne voit la période testée.
  Il reste une dépendance que la coupure n'enlève pas : les lignes d'un même jour sont corrélées, l'échantillon effectif du modèle global
  est bien plus petit que son nombre de lignes ([S]).
- Trois modèles comparés sur les mêmes lignes de test : `local` (un LightGBM par actif), `global` (un LightGBM pour tout le groupe, code
  de l'actif en variable catégorielle), `global_sans_id` (sans le code). Mesure : AUC de la direction par actif, puis moyenne.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

RETURN_WINDOWS = (1, 5, 21, 63, 126, 252)
MIN_TRAIN_ROWS = 300
MODELS = ("local", "global", "global_sans_id")


def asset_frame(close: pd.Series, horizon: int) -> pd.DataFrame:
    close = close.dropna().astype(float)
    close = close[close > 0]
    log_p = np.log(close)
    r1 = log_p.diff()
    feats = {f"ret_{w}": log_p.diff(w) for w in RETURN_WINDOWS}
    feats["vol_21"] = r1.rolling(21).std()
    feats["vol_63"] = r1.rolling(63).std()
    feats["vol_ratio"] = feats["vol_21"] / feats["vol_63"]
    feats["ma_50"] = log_p - log_p.rolling(50).mean()
    feats["ma_200"] = log_p - log_p.rolling(200).mean()
    feats["drawdown_252"] = log_p - log_p.rolling(252).max()
    fwd = log_p.shift(-horizon) - log_p
    out = pd.DataFrame(feats)
    out["target"] = np.where(fwd.isna(), np.nan, (fwd > 0).astype(float))
    return out.replace([np.inf, -np.inf], np.nan).dropna(subset=list(feats))


def _classifier(seed: int):
    from lightgbm import LGBMClassifier

    return LGBMClassifier(n_estimators=200, learning_rate=0.03, num_leaves=15, min_child_samples=50, subsample=0.8, subsample_freq=1,
                          colsample_bytree=0.8, random_state=seed, verbose=-1, n_jobs=1)


def _auc(y: np.ndarray, p: np.ndarray) -> float | None:
    from sklearn.metrics import roc_auc_score

    return float(roc_auc_score(y, p)) if len(np.unique(y)) == 2 else None


def evaluate(closes: dict[str, pd.Series], horizon: int = 20, first_year: int = 2012, seed: int = 42) -> dict:
    """AUC de direction hors échantillon, par actif et en moyenne, des trois modèles (voir le module)."""
    frames = {sym: asset_frame(c, horizon) for sym, c in closes.items()}
    frames = {sym: f for sym, f in frames.items() if len(f) > MIN_TRAIN_ROWS}
    if len(frames) < 2:
        return {"ok": False, "message": "au moins deux actifs avec assez d'historique"}
    codes = {sym: i for i, sym in enumerate(sorted(frames))}
    pool = pd.concat([f.assign(asset=codes[sym]) for sym, f in frames.items()]).sort_index(kind="stable")
    feat_cols = [c for c in pool.columns if c not in ("target", "asset")]
    labelled = pool.dropna(subset=["target"])
    dates = pd.DatetimeIndex(sorted(set(labelled.index)))
    preds: dict[str, dict[str, list]] = {m: {sym: [] for sym in frames} for m in MODELS}
    truth: dict[str, list] = {sym: [] for sym in frames}
    last_year = int(labelled.index.max().year)
    for year in range(first_year, last_year + 1):
        start = pd.Timestamp(year=year, month=1, day=1)
        cut_pos = dates.searchsorted(start) - horizon
        if cut_pos <= 0:
            continue
        cut = dates[cut_pos]
        train = labelled[labelled.index < cut]
        test = labelled[labelled.index.year == year]
        if len(train) < MIN_TRAIN_ROWS or test.empty:
            continue
        x_tr = train[feat_cols + ["asset"]]
        glob = _classifier(seed).fit(x_tr, train["target"], categorical_feature=["asset"])
        glob_no_id = _classifier(seed).fit(train[feat_cols], train["target"])
        for sym, code in codes.items():
            te = test[test["asset"] == code]
            tr = train[train["asset"] == code]
            if te.empty or len(tr) < MIN_TRAIN_ROWS or tr["target"].nunique() < 2:
                continue
            local = _classifier(seed).fit(tr[feat_cols], tr["target"])
            preds["local"][sym].append(local.predict_proba(te[feat_cols])[:, 1])
            preds["global"][sym].append(glob.predict_proba(te[feat_cols + ["asset"]])[:, 1])
            preds["global_sans_id"][sym].append(glob_no_id.predict_proba(te[feat_cols])[:, 1])
            truth[sym].append(te["target"].to_numpy())
    per_asset: dict[str, dict] = {}
    for sym in frames:
        if not truth[sym]:
            continue
        y = np.concatenate(truth[sym])
        per_asset[sym] = {m: _auc(y, np.concatenate(preds[m][sym])) for m in MODELS} | {"n": len(y)}
    usable = {s: v for s, v in per_asset.items() if all(v[m] is not None for m in MODELS)}
    if not usable:
        return {"ok": False, "message": "aucune année testable"}
    mean = {m: float(np.mean([v[m] for v in usable.values()])) for m in MODELS}
    share = float(np.mean([v["global"] > v["local"] for v in usable.values()]))
    return {"ok": True, "horizon": horizon, "n_assets": len(usable), "mean_auc": mean, "share_global_beats_local": share,
            "per_asset": per_asset}
