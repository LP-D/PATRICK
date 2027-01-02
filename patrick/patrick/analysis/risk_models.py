"""Modèles de VaR et de covariance jugés hors échantillon sur le portefeuille (page `/risque`, blocs chargés après le rapport).

* `var_models` (IM9, QT3) : VaR historique simple, filtrée par une volatilité EWMA, filtrée par un GARCH(1,1), sur EXACTEMENT les mêmes jours ;
* chaque VaR reçoit aussi le score commun VaR et ES contre l'historique simple, le test dynamique des dépassements (RP3), et chaque niveau la
  fourchette des VaR que les tests ne rejettent pas (RP4) : `risk_backtests.py` ;
* `es_test` (QT4)         : la perte moyenne au-delà de la VaR est-elle sous-estimée ? Deuxième test d'Acerbi et Szekely (2014) ;
* `covariance_models` (QT6) : covariance de Ledoit-Wolf contre covariances à pondération exponentielle, prévues la veille.

Rien ici ne change le calcul affiché par défaut : ce sont des comparaisons.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from patrick.analysis import risk_measures as rm

WINDOW = 250                    # rendements standardisés qui servent au quantile de chaque jour
GARCH_TRAIN, GARCH_REFIT = 500, 60
LONG_WINDOW = 1000              # fenêtre de la VaR filtrée par le GARCH : meilleur score que 250 jours (docs/research/quant-6-risque-2026-12-26.md)
LONG_TESTED = 250               # jours à juger pour prendre la fenêtre longue : en dessous, la VaR à 99 % ne serait plus jugeable
MAX_TESTED = 1000
MIN_TESTED = 100
LEVELS = (0.95, 0.99)


def pinball(returns, var, level: float) -> np.ndarray:
    """Perte de quantile (tick loss) du quantile annoncé -var : nulle en moyenne nulle part, minimale pour le vrai quantile. Plus bas = mieux."""
    r, q, p = np.asarray(returns, dtype=float), -np.asarray(var, dtype=float), 1.0 - level
    return (p - (r < q)) * (r - q)


def garch_vol(returns: pd.Series) -> np.ndarray | None:
    """Volatilité GARCH(1,1) de chaque jour, connue la veille (longueur n + 1, la dernière pour demain) ; None si l'historique est trop court.

    Le jour ajouté à la fin porte un rendement nul : `variance_forecasts` ne s'en sert jamais pour prévoir ce même jour."""
    from patrick.core.numeric import NUMERICAL_ERRORS
    from patrick.econometrics.forecast_eval import variance_forecasts
    if len(returns) <= GARCH_TRAIN + 10:
        return None
    ext = pd.Series(np.append(returns.to_numpy(dtype=float), 0.0))
    try:
        fc = variance_forecasts(ext, "garch", "normal", min_train=GARCH_TRAIN, refit_every=GARCH_REFIT)
    except NUMERICAL_ERRORS:
        return None
    return np.concatenate([np.full(GARCH_TRAIN, np.nan), np.sqrt(fc["var"].to_numpy())])


def z2(returns, var, es, level: float) -> np.ndarray:
    """Statistique Z2 d'Acerbi et Szekely (2014) : 1 + Σ r·1(r < -VaR) / (T·p·ES), sur le dernier axe. Espérance nulle si VaR et ES sont justes,
    négative si l'ES est sous-estimée ou la VaR trop souvent dépassée."""
    r = np.asarray(returns, dtype=float)
    return 1.0 + np.where(r < -np.asarray(var), r / np.asarray(es), 0.0).sum(axis=-1) / (r.shape[-1] * (1.0 - level))


def es_test(returns, var, es, simulated, level: float) -> dict:
    """Test unilatéral : `simulated` (tirages × jours) sont des rendements tirés dans la loi annoncée la veille de chaque jour, donc sous
    l'hypothèse que le modèle est juste. p : part des tirages au moins aussi défavorables que l'observé."""
    obs = float(z2(returns, var, es, level))
    sims = z2(simulated, var, es, level)
    return {"z2": obs, "pvalue": float((1 + (sims <= obs + 1e-12).sum()) / (1 + len(sims))), "critical": float(np.quantile(sims, 0.05))}


def var_models(port: pd.Series, levels=LEVELS, n_sim: int = 500, seed: int = 0) -> dict:
    """Trois VaR à un jour jugées sur les mêmes jours, au plus `MAX_TESTED`.

    La VaR filtrée par le GARCH lit `LONG_WINDOW` jours dès que l'historique laisse `LONG_TESTED` jours à juger (1 750 en tout), sinon `WINDOW`
    comme les deux autres ; `window` de chaque ligne le dit. Sans assez d'historique pour le GARCH, la comparaison se fait sans lui
    (`garch` : False) plutôt que sur moins de jours."""
    from patrick.analysis.risk_backtests import compare_fz, model_range
    from patrick.econometrics.forecast_eval import christoffersen
    from patrick.validation.diebold_mariano import diebold_mariano

    s = port.iloc[-(GARCH_TRAIN + LONG_WINDOW + MAX_TESTED):]
    r, n = s.to_numpy(dtype=float), len(s)
    out: dict = {"available": False, "n": 0, "needed": WINDOW + 30 + MIN_TESTED, "window": WINDOW, "garch": False, "levels": []}
    if n < out["needed"]:
        out["n"] = n
        return out
    sigma = {"hist": np.ones(n + 1), "ewma": rm.ewma_vol(r)}
    if n >= GARCH_TRAIN + WINDOW + MIN_TESTED and (g := garch_vol(s)) is not None:
        sigma["garch"], out["garch"] = g, True
    span = {k: LONG_WINDOW if k == "garch" and n >= GARCH_TRAIN + LONG_WINDOW + LONG_TESTED else WINDOW for k in sigma}
    fc = {lvl: {k: rm.filtered_var(r, v, lvl, span[k]) for k, v in sigma.items()} for lvl in levels}
    days = np.flatnonzero(np.all([np.isfinite(f["var"][:n]) for f in fc[levels[0]].values()], axis=0))[-MAX_TESTED:]
    out.update({"available": True, "n": len(days), "start": str(s.index[days[0]].date()), "end": str(s.index[days[-1]].date())})
    pick = {k: days - size + np.random.default_rng(seed).integers(0, size, (n_sim, len(days))) for k, size in span.items()}     # tirage dans la fenêtre de chaque jour
    for lvl in levels:
        p, rows = 1.0 - lvl, []
        base = pinball(r[days], fc[lvl]["hist"]["var"][days], lvl)
        pair = {k: (f["var"][days], f["es"][days]) for k, f in fc[lvl].items()}
        span_of_models = model_range(r[days], {k: {"var": np.append(f["var"][days], f["var"][n])} for k, f in fc[lvl].items()}, lvl)
        dq = {m["model"]: m["p_dq"] for m in span_of_models["models"]}
        for name, sig in sigma.items():
            var, es = fc[lvl][name]["var"], fc[lvl][name]["es"]
            hits = r[days] < -var[days]
            test = christoffersen(hits, p)
            row = {"model": name, "window": span[name], "var_next": float(var[n]), "es_next": float(es[n]), "breaches": int(hits.sum()), "p_kupiec": test["unconditional"]["pvalue"],
                   "p_joint": test["conditional"]["pvalue"] if hits.sum() >= 2 else None, "loss": float(pinball(r[days], var[days], lvl).mean()), "dm_p": None, "gain": None, "es_test": None,
                   "p_dq": dq.get(name), "fz": None}
            if name != "hist":
                loss = pinball(r[days], var[days], lvl)
                dm = diebold_mariano(loss, base, h=1)["p_value"]
                row["dm_p"], row["gain"] = (None if math.isnan(dm) else dm), float(1.0 - loss.mean() / base.mean())
                fz = compare_fz(r[days], pair[name], pair["hist"], lvl)
                row["fz"] = {"gap": fz["gap"], "p": fz["p"]} if fz["available"] else None
            if (es[days] > 0).all() and len(days) * p >= 2.5:
                row["es_test"] = es_test(r[days], var[days], es[days], (r / sig[:n])[pick[name]] * sig[days], lvl)
            rows.append(row)
        out["levels"].append({"level": lvl, "expected": len(days) * p, "measurable": len(days) * p >= 2.5, "rows": rows,
                              "range": {k: v for k, v in span_of_models.items() if k != "models"}})
    return out


# ------------------------------------------------------------------------------------------------------- covariances (QT6)
COV_LOOKBACK = 252
COV_TESTED = 750


def covariance_models(returns: pd.DataFrame, weights: dict[str, float], lams=(0.94, 0.97)) -> dict:
    """Covariances prévues la veille : Ledoit-Wolf sur un an glissant contre pondération exponentielle (demi-vie de 11 et 23 jours).

    * `qlike` : perte QLIKE de la variance prévue du portefeuille contre son rendement au carré (Patton 2011) ;
    * `score` : log-vraisemblance gaussienne négative de toutes les lignes (ln|Σ| + r'Σ⁻¹r, par ligne) : elle juge aussi les corrélations.
    Plus bas = mieux. `dm_*` : p de Diebold-Mariano contre Ledoit-Wolf."""
    from sklearn.covariance import LedoitWolf

    from patrick.econometrics.forecast_eval import qlike
    from patrick.tracking.covariance import ewma_step
    from patrick.validation.diebold_mariano import diebold_mariano

    X = returns.to_numpy(dtype=float)[-(COV_LOOKBACK + COV_TESTED):]
    w = np.array([weights[c] for c in returns.columns])
    T, N = X.shape
    tested = T - COV_LOOKBACK
    if tested < MIN_TESTED or N < 2:
        return {"available": False, "n": max(0, tested), "needed": MIN_TESTED, "n_assets": N}
    names = ["ledoit_wolf"] + [f"ewma_{lam:g}" for lam in lams]
    start = X[:COV_LOOKBACK].T @ X[:COV_LOOKBACK] / COV_LOOKBACK
    ewma = [start.copy() for _ in lams]
    var, score = np.empty((len(names), tested)), np.empty((len(names), tested))
    for k, t in enumerate(range(COV_LOOKBACK, T)):
        covs = [LedoitWolf().fit(X[t - COV_LOOKBACK:t]).covariance_, *ewma]
        for i, C in enumerate(covs):
            var[i, k] = w @ C @ w
            sign, logdet = np.linalg.slogdet(C)
            score[i, k] = (logdet + X[t] @ np.linalg.solve(C, X[t])) / N if sign > 0 else np.nan
        ewma = [ewma_step(C, X[t], lam) for C, lam in zip(ewma, lams, strict=True)]
    real = (X[COV_LOOKBACK:] @ w) ** 2
    q = np.array([qlike(real, v) for v in var])

    def dm(loss, i):
        p = diebold_mariano(loss[i], loss[0], h=1)["p_value"] if i and np.isfinite(loss[i]).all() else float("nan")
        return None if math.isnan(p) else p
    idx = returns.index[-tested:]
    return {"available": True, "n": tested, "n_assets": N, "lookback": COV_LOOKBACK, "start": str(idx[0].date()), "end": str(idx[-1].date()),
            "rows": [{"model": m, "qlike": float(q[i].mean()), "dm_qlike": dm(q, i), "score": float(score[i].mean()) if np.isfinite(score[i]).all() else None,
                      "dm_score": dm(score, i), "vol_ratio": float(math.sqrt(real.mean() / var[i].mean()))} for i, m in enumerate(names)]}
