"""Combinaison de prévisions de variance (VO9) et ensemble de confiance par classe d'actifs (VO10).

Combinaison : moyenne pondérée des prévisions, poids positifs de somme 1, choisis pour minimiser le QLIKE des prévisions DÉJÀ jugées. Le poids d'une
date ne voit que des dates antérieures. À comparer à la moyenne simple : des poids estimés perdent souvent contre elle.

MCS par classe : les pertes de chaque actif sont d'abord moyennées par date dans la classe, puis soumises à l'ensemble de confiance de Hansen, Lunde
et Nason (2011). Tester actif par actif puis compter les victoires ignorerait que les actifs d'une classe bougent ensemble.
"""
from __future__ import annotations

import warnings

import numpy as np
import pandas as pd
from scipy.optimize import minimize

from patrick.econometrics.forecast_eval import TINY, qlike

MIN_HISTORY = 250


def qlike_weights(proxy: np.ndarray, forecasts: np.ndarray, start: np.ndarray | None = None) -> np.ndarray:
    """Poids (positifs, somme 1) qui minimisent le QLIKE moyen de `forecasts @ w`. Repli sur des poids égaux si l'optimiseur échoue."""
    p, F = np.maximum(np.asarray(proxy, dtype=float), TINY), np.maximum(np.asarray(forecasts, dtype=float), TINY)
    k = F.shape[1]
    equal = np.full(k, 1.0 / k)

    def loss(w):
        h = np.maximum(F @ w, TINY)
        return float(np.mean(p / h + np.log(h))), F.T @ ((1 - p / h) / h) / len(p)

    res = minimize(loss, equal if start is None else start, jac=True, method="SLSQP", bounds=[(0.0, 1.0)] * k,
                   constraints={"type": "eq", "fun": lambda w: w.sum() - 1.0, "jac": lambda w: np.ones(k)}, options={"maxiter": 200})
    if not res.success or not np.all(np.isfinite(res.x)):
        return equal
    w = np.clip(res.x, 0.0, None)
    return w / w.sum()


def combine_forecasts(proxy: pd.Series, forecasts: pd.DataFrame, *, min_history: int = MIN_HISTORY, refit_every: int = 60,
                      window: int | None = None) -> dict:
    """`combined` (poids appris), `equal` (moyenne simple) sur les mêmes dates, et `weights` à chaque réestimation. Les `min_history` premières dates
    servent à apprendre et ne sont pas prévues."""
    d = pd.concat([pd.Series(proxy).rename("__p__"), forecasts], axis=1, join="inner").dropna()
    if forecasts.shape[1] < 2:
        raise ValueError("Il faut au moins deux prévisions à combiner.")
    if len(d) <= min_history + 10:
        raise ValueError(f"Trop peu de dates communes pour apprendre des poids ({len(d)}, minimum {min_history + 11}).")
    p, F, dates = d.pop("__p__").to_numpy(), d.to_numpy(dtype=float), d.index
    scale = float(np.mean(p[:min_history]))                    # échelle ~1 : l'optimiseur ne sait pas travailler sur des variances de 1e-4
    out, rows = np.empty(len(d) - min_history), {}
    for start in range(min_history, len(d), refit_every):
        stop, first = min(start + refit_every, len(d)), max(0, start - window) if window else 0
        w = qlike_weights(p[first:start] / scale, F[first:start] / scale)
        rows[dates[start]] = w
        out[start - min_history:stop - min_history] = F[start:stop] @ w
    return {"combined": pd.Series(out, index=dates[min_history:], name="combined"), "equal": d.iloc[min_history:].mean(axis=1).rename("equal"),
            "weights": pd.DataFrame.from_dict(rows, orient="index", columns=forecasts.columns)}


def beside_har(ohlc: pd.DataFrame, *, night: bool, min_train: int = 1000, refit_every: int = 250) -> dict:
    """RP24 : la combinaison de HAR, LHAR, GARCH et (`night`) nuit et séance, à côté du HAR seul : prévision de la prochaine séance et QLIKE hors
    échantillon sur les mêmes dates. Mêmes réglages que la mesure du 26/12 (`scripts/quant5_mesures.py`). Affichage seulement.

    Une séance fictive, copie de la dernière, est ajoutée au bout : chaque prévision n'utilise que les dates d'avant la sienne, donc rien d'elle."""
    from patrick.econometrics import forecast_eval, har_extended, realized_measures
    from patrick.validation.diebold_mariano import diebold_mariano

    m = realized_measures.daily_measures(ohlc)
    m = pd.concat([m, m.iloc[[-1]].set_axis([m.index[-1] + pd.offsets.BDay(1)])])
    f = {v: har_extended.har_variant_forecasts(m, v, min_train, refit_every) for v in har_extended.VARIANTS}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        garch = forecast_eval.variance_forecasts(m["ret"], "garch", "normal", min_train=min_train, refit_every=refit_every)["var"]
    f["garch"] = realized_measures.rescale_to_target(garch, m["ret"] ** 2, m["total"], refit_every)
    if night:
        try:
            f["night"] = har_extended.night_har_forecasts(m, min_train, refit_every)
        except ValueError:
            pass                                 # pas d'écart d'ouverture exploitable : trois prévisions au lieu de quatre
    got = combine_forecasts(m["total"], pd.DataFrame(f))
    both = {"har": f["har"].reindex(got["combined"].index), "combined": got["combined"]}
    loss = qlike_table(m["total"], both).iloc[:-1]                                     # sans la séance fictive
    dm = diebold_mariano(loss["combined"].to_numpy(), loss["har"].to_numpy(), h=10)
    means = {k: float(v) for k, v in loss.mean().items()}
    return {"as_of": m.index[-2].strftime("%Y-%m-%d"), "n_obs": len(loss), "qlike": means, "gain": 1 - means["combined"] / means["har"], "p": float(dm["p_value"]),
            "sigma": {k: float(np.sqrt(v.iloc[-1])) for k, v in both.items()}, "weights": {k: float(v) for k, v in got["weights"].iloc[-1].items()}}


def class_losses(losses: dict[str, pd.DataFrame], classes: dict[str, str]) -> dict[str, pd.DataFrame]:
    """Perte moyenne par date et par classe. `losses[actif]` : une colonne par modèle. Une date entre dès qu'un actif de la classe y est coté."""
    out = {}
    for cls in dict.fromkeys(classes[a] for a in losses):
        members = [losses[a] for a in losses if classes[a] == cls]
        common = [c for c in members[0].columns if all(c in m.columns for m in members)]
        out[cls] = pd.concat([m[common].dropna() for m in members]).groupby(level=0).mean()
    return out


def mcs_by_class(losses: dict[str, pd.DataFrame], classes: dict[str, str], *, size: float = 0.10, reps: int = 1000, block_size: int = 20,
                 seed: int = 0) -> dict[str, dict]:
    """Par classe : modèles gardés dans l'ensemble de confiance à 1 - `size`, p-values et pertes moyennes."""
    from arch.bootstrap import MCS

    out = {}
    for cls, frame in class_losses(losses, classes).items():
        if len(frame) < 50 or frame.shape[1] < 2:
            raise ValueError(f"Classe {cls} : au moins 50 dates et 2 modèles attendus (reçu {frame.shape[0]} et {frame.shape[1]}).")
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            mcs = MCS(frame, size=size, reps=reps, block_size=block_size, method="R", seed=seed)
            mcs.compute()
        out[cls] = {"included": sorted(mcs.included), "pvalues": {str(k): float(v) for k, v in mcs.pvalues["Pvalue"].items()},
                    "mean_loss": {str(k): float(v) for k, v in frame.mean().items()}, "n_dates": len(frame)}
    return out


def qlike_table(proxy: pd.Series, forecasts: dict[str, pd.Series]) -> pd.DataFrame:
    """Pertes QLIKE par date (lignes) et par modèle (colonnes) sur les dates communes à tous."""
    d = pd.concat([pd.Series(proxy).rename("__p__"), *[pd.Series(v).rename(k) for k, v in forecasts.items()]], axis=1, join="inner").dropna()
    return pd.DataFrame({k: qlike(d["__p__"], d[k]) for k in forecasts}, index=d.index)
