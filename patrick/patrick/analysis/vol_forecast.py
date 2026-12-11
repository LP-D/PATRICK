"""Prévision du NIVEAU de volatilité (I26 des 200 idées, 2026-12-11), jugée en QLIKE contre la persistance et HAR-RV.

Suite de `docs/modelisation/cible-volatilite-faisabilite-2026-11-02.md` : la DIRECTION de σ se prévoit (AUC 0,73-0,78) mais presque
entièrement par le retour à la moyenne, et une AUC de 0,75 rangée avec les directions de prix (0,52) passerait en tête de tout. Décision
suivie ici : pas de `target_kind="vol"` dans le pipeline (ni classes, ni BH, ni champions) ; une régression de la volatilité réalisée
FUTURE sur `h` séances, évaluée hors échantillon, dont le seul usage visé est le dimensionnement (volatilité inverse du fonds).

- Étiquette : log σ_futur, σ = racine de la moyenne des rendements² de t+1 à t+h (clôture à clôture).
- Variables HAR (Corsi 2009) : log σ sur 1, 5, 22, 66 et 252 séances, connues à la clôture de t.
- Hors échantillon : réajustement chaque année, entraînement sur le passé seulement, trou de `h` séances avant l'année testée.
- Modèles : `persistence` (σ des h dernières séances, aucune estimation), `har` (moindres carrés sur les variables HAR), `lgbm`
  (LightGBM, mêmes variables). QLIKE = moyenne de σ²/σ̂² − log(σ²/σ̂²) − 1 (0 = parfait ; robuste au bruit de la mesure de σ, Patton 2011).
  Le passage du log au niveau corrige le biais de Jensen par la variance des résidus de l'entraînement.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

HAR_WINDOWS = (1, 5, 22, 66, 252)
MODELS = ("persistence", "har", "lgbm")
MIN_TRAIN_ROWS = 500


def _log_sigma(r2: pd.Series, window: int) -> pd.Series:
    return 0.5 * np.log(r2.rolling(window, min_periods=window).mean().clip(lower=1e-12))


def frame(close: pd.Series, horizon: int) -> pd.DataFrame:
    """Variables HAR, persistence (log σ sur `horizon`) et étiquette (log σ futur) de chaque date."""
    close = close.dropna().astype(float)
    close = close[close > 0]
    r2 = np.log(close).diff() ** 2
    feats = {f"har_{w}": _log_sigma(r2, w) for w in HAR_WINDOWS}
    feats["persistence"] = _log_sigma(r2, horizon)
    future = r2[::-1].rolling(horizon, min_periods=horizon).mean()[::-1].shift(-1)      # moyenne de t+1 à t+h
    feats["target"] = 0.5 * np.log(future.clip(lower=1e-12))
    return pd.DataFrame(feats).dropna(subset=[f"har_{w}" for w in HAR_WINDOWS] + ["persistence"])


def qlike(sigma_true: np.ndarray, sigma_pred: np.ndarray) -> float:
    ratio = np.asarray(sigma_true, float) ** 2 / np.asarray(sigma_pred, float) ** 2
    return float(np.mean(ratio - np.log(ratio) - 1.0))


def _fit_predict(model: str, train: pd.DataFrame, test: pd.DataFrame, seed: int) -> np.ndarray:
    if model == "persistence":
        return np.exp(test["persistence"].to_numpy())
    cols = [f"har_{w}" for w in HAR_WINDOWS]
    x_tr, y_tr, x_te = train[cols].to_numpy(), train["target"].to_numpy(), test[cols].to_numpy()
    if model == "har":
        design = np.column_stack([np.ones(len(x_tr)), x_tr])
        beta, *_ = np.linalg.lstsq(design, y_tr, rcond=None)
        fitted = design @ beta
        pred = np.column_stack([np.ones(len(x_te)), x_te]) @ beta
    else:
        from lightgbm import LGBMRegressor

        reg = LGBMRegressor(n_estimators=300, learning_rate=0.03, num_leaves=15, min_child_samples=50, subsample=0.8,
                            subsample_freq=1, random_state=seed, verbose=-1, n_jobs=1)
        reg.fit(x_tr, y_tr)
        fitted, pred = reg.predict(x_tr), reg.predict(x_te)
    resid_var = float(np.var(y_tr - fitted))
    return np.exp(pred + resid_var / 2.0)            # log normal : E[σ] = exp(μ + s²/2)


def evaluate(close: pd.Series, horizon: int = 20, models: tuple[str, ...] = MODELS, first_year: int | None = None,
             seed: int = 42) -> dict:
    """QLIKE et RMSE (sur σ annualisé) hors échantillon de chaque modèle, réajustés chaque année ; `skill_vs_har` = 1 − QLIKE / QLIKE HAR."""
    data = frame(close, horizon)
    labelled = data.dropna(subset=["target"])
    years = sorted(set(labelled.index.year))
    if first_year is None:
        first_year = next((y for y in years if (labelled.index.year < y).sum() >= MIN_TRAIN_ROWS), None)
    preds: dict[str, list[np.ndarray]] = {m: [] for m in models}
    truth: list[np.ndarray] = []
    dates: list[pd.DatetimeIndex] = []
    for year in [y for y in years if first_year is not None and y >= first_year]:
        start = pd.Timestamp(year=year, month=1, day=1)
        test = labelled[labelled.index.year == year]
        pos = labelled.index.searchsorted(start)
        train = labelled.iloc[:max(0, pos - horizon)]                        # trou de h séances : l'étiquette regarde h jours devant
        if len(train) < MIN_TRAIN_ROWS or test.empty:
            continue
        for m in models:
            preds[m].append(_fit_predict(m, train, test, seed))
        truth.append(np.exp(test["target"].to_numpy()))
        dates.append(test.index)
    if not truth:
        return {"ok": False, "message": f"historique trop court (au moins {MIN_TRAIN_ROWS} séances d'entraînement avant une année)"}
    y = np.concatenate(truth)
    ann = np.sqrt(252.0)
    out: dict = {"ok": True, "horizon": horizon, "n": len(y), "start": str(dates[0][0].date()), "end": str(dates[-1][-1].date()),
                 "models": {}}
    for m in models:
        p = np.concatenate(preds[m])
        out["models"][m] = {"qlike": qlike(y, p), "rmse_annualized": float(np.sqrt(np.mean((ann * (y - p)) ** 2)))}
    if "har" in out["models"]:
        base = out["models"]["har"]["qlike"]
        for m in models:
            out["models"][m]["skill_vs_har"] = (1.0 - out["models"][m]["qlike"] / base) if base > 0 else None
    return out


def latest_forecast(close: pd.Series, horizon: int = 20, model: str = "har", seed: int = 42) -> float | None:
    """σ annualisé prévu pour les `horizon` prochaines séances, modèle ajusté sur tout l'historique étiqueté (usage : dimensionnement)."""
    data = frame(close, horizon)
    train = data.dropna(subset=["target"])
    if len(train) < MIN_TRAIN_ROWS or data.empty:
        return None
    return float(_fit_predict(model, train, data.iloc[[-1]], seed)[0] * np.sqrt(252.0))
