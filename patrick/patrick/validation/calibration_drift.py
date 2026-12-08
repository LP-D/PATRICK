"""Dérive de la calibration en réel : le Brier de P(hausse) en réel comparé à celui du holdout.

Un modèle peut garder sa direction et perdre sa calibration (ses probabilités deviennent trop sûres, ou trop timides) : les règles à seuils
sur P(hausse) et le dimensionnement en dépendent. On compare le Brier moyen des signaux réels déjà jugés à celui du holdout, avec l'erreur-type
des pertes réelles (signaux quotidiens chevauchant l'horizon : effectif n / h, comme le reste du projet). « Dégradée » = le Brier réel dépasse
celui du holdout de plus de deux erreurs-types.

A26 (200 idées, 2026-12-08) : test formel en plus, celui de Spiegelhalter (1986) sur les signaux réels, qui ne dépend d'aucun découpage
en bacs (à la différence d'un seuil sur l'ECE) : z = somme (y - p)(1 - 2p) / racine(somme (1 - 2p)^2 p (1 - p)), variance multipliée
par l'horizon (signaux qui se chevauchent). `miscalibrated` = p bilatérale < `SPIEGELHALTER_ALPHA`. Informatif : « dégradée » garde sa
définition.
"""
from __future__ import annotations

import math

import numpy as np

MIN_LIVE = 20
SPIEGELHALTER_ALPHA = 0.05


def spiegelhalter(p, y, horizon: int = 1) -> dict | None:
    """`{"z", "p_value"}` du test de calibration de Spiegelhalter ; None sans variance (toutes les probabilités à 0, 1 ou 0,5)."""
    from scipy import stats

    p = np.clip(np.asarray(p, dtype=float), 0.0, 1.0)
    y = np.asarray(y, dtype=float)
    var = float(np.sum((1 - 2 * p) ** 2 * p * (1 - p))) * max(int(horizon), 1)
    if var <= 0:
        return None
    z = float(np.sum((y - p) * (1 - 2 * p)) / math.sqrt(var))
    return {"z": round(z, 3), "p_value": round(float(2 * stats.norm.sf(abs(z))), 4)}


def calibration_drift(p_live, y_live, holdout_brier: float | None, horizon: int = 1) -> dict | None:
    """`p_live` : P(hausse) des signaux réels jugés ; `y_live` : 1 si hausse, 0 sinon. None sous `MIN_LIVE` signaux ou sans Brier holdout."""
    if holdout_brier is None or not math.isfinite(holdout_brier):
        return None
    p = np.asarray(p_live, dtype=float)
    y = np.asarray(y_live, dtype=float)
    ok = np.isfinite(p) & np.isfinite(y)
    if ok.sum() < MIN_LIVE:
        return None
    losses = (p[ok] - y[ok]) ** 2
    n_eff = max(ok.sum() / max(int(horizon), 1), 2.0)
    se = float(losses.std(ddof=1) / math.sqrt(n_eff))
    live = float(losses.mean())
    drift = live - float(holdout_brier)
    sp = spiegelhalter(p[ok], y[ok], horizon)
    return {"live_brier": round(live, 4), "holdout_brier": round(float(holdout_brier), 4), "drift": round(drift, 4),
            "se": round(se, 4), "n_live": int(ok.sum()), "degraded": bool(drift > 2 * se),
            "spiegelhalter_z": None if sp is None else sp["z"], "spiegelhalter_p": None if sp is None else sp["p_value"],
            "miscalibrated": bool(sp is not None and sp["p_value"] < SPIEGELHALTER_ALPHA)}
