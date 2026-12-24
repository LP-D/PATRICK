"""Détection bayésienne de rupture en ligne (Adams et MacKay 2007), QT49 des 300 idées.

À chaque date, le calcul tient à jour la probabilité de chaque « durée depuis la dernière rupture » (run length), en n'utilisant que les
valeurs déjà connues : ce qu'on lit à une date est ce qu'on aurait lu ce jour-là. Dans un segment, les valeurs sont gaussiennes de moyenne
et de variance inconnues (loi a priori normale-gamma, prédiction de Student) ; la rupture a une probabilité constante 1 / `mean_run`.

Pièges, traités ici :
- avec une probabilité de rupture constante, P(durée = 0) vaut toujours 1 / `mean_run`, quelles que soient les données : on lit donc la
  probabilité d'une durée COURTE (`recent`, au plus `RECENT` périodes) ;
- la loi a priori est réglée sur les `WARMUP` premières valeurs seulement, jamais sur toute la série : sinon le passé dépendrait de l'avenir ;
  aucune rupture n'est annoncée pendant ces premières valeurs ;
- une volatilité groupée (tous les rendements financiers) produit de vraies ruptures de variance, sans qu'aucune relation économique ait changé ;
- des queues épaisses imitent des ruptures. `scale="robust"` ramène d'abord chaque valeur au plus à 4 écarts-types PASSÉS.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from patrick.core.lazy import lazy_module
from patrick.econometrics.sample_size import MINIMUM, require

special = lazy_module("scipy.special")

RECENT = 20
WARMUP = 60
MAX_RUN = 1000                  # durées suivies : au-delà, l'hypothèse la plus ancienne absorbe les suivantes
THRESHOLD = 0.5
CLIP = 4.0
PRIOR_STRENGTH = 1.0            # poids de la moyenne a priori, en nombre d'observations
PRIOR_SHAPE = 2.0


def _clip_on_past(y: np.ndarray, start: int) -> np.ndarray:
    """Borne chaque valeur à ±`CLIP` écarts-types robustes des `start` précédentes (médiane et écart absolu médian, passé seulement)."""
    out = y.copy()
    for t in range(start, len(y)):
        past = y[max(0, t - 250):t]
        mid = np.median(past)
        spread = 1.4826 * np.median(np.abs(past - mid))
        if spread > 0:
            out[t] = min(max(y[t], mid - CLIP * spread), mid + CLIP * spread)
    return out


def run_length_filter(y: np.ndarray, mean_run: float, mu0: float, var0: float, max_run: int = MAX_RUN) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """À chaque date : P(durée <= RECENT), durée la plus probable, et durée la plus probable parmi les seules durées courtes (elle date la rupture
    au moment de l'annonce, quand l'ancien régime reste la durée la plus probable prise isolément). Récursion en O(n x max_run)."""
    n = len(y)
    log_h, log_1mh = -math.log(mean_run), math.log1p(-1.0 / mean_run)
    log_p = np.array([0.0])
    mu, kappa = np.array([mu0]), np.array([PRIOR_STRENGTH])
    alpha, beta = np.array([PRIOR_SHAPE]), np.array([var0 * (PRIOR_SHAPE - 1.0)])
    recent, mode, short = np.empty(n), np.empty(n, dtype=int), np.empty(n, dtype=int)
    for t in range(n):
        scale2 = beta * (kappa + 1) / (alpha * kappa)
        z2 = (y[t] - mu) ** 2 / scale2
        pred = (special.gammaln(alpha + 0.5) - special.gammaln(alpha) - 0.5 * np.log(2 * np.pi * alpha * scale2)
                - (alpha + 0.5) * np.log1p(z2 / (2 * alpha)))
        joint = log_p + pred
        grown = joint + log_1mh
        changed = special.logsumexp(joint) + log_h
        log_p = np.r_[changed, grown]
        new_mu = (kappa * mu + y[t]) / (kappa + 1)
        new_beta = beta + kappa * (y[t] - mu) ** 2 / (2 * (kappa + 1))
        mu, kappa = np.r_[mu0, new_mu], np.r_[PRIOR_STRENGTH, kappa + 1]
        alpha, beta = np.r_[PRIOR_SHAPE, alpha + 0.5], np.r_[var0 * (PRIOR_SHAPE - 1.0), new_beta]
        if len(log_p) > max_run:                               # la masse de la durée la plus longue rejoint celle d'avant
            log_p[-2] = np.logaddexp(log_p[-2], log_p[-1])
            keep = np.r_[0:max_run - 1, max_run]
            log_p, mu, kappa, alpha, beta = log_p[:max_run], mu[keep], kappa[keep], alpha[keep], beta[keep]
        log_p = log_p - special.logsumexp(log_p)
        recent[t] = float(np.exp(special.logsumexp(log_p[:RECENT + 1])))
        mode[t] = int(np.argmax(log_p))
        short[t] = 1 + int(np.argmax(log_p[1:RECENT + 1]))     # 0 voudrait dire « à partir de demain »
    return recent, mode, short


def online_breaks(x: pd.Series, mean_run: int = 250, scale: str = "robust", threshold: float = THRESHOLD) -> dict:
    """Ruptures de moyenne ou de variance vues au fil de l'eau. `breaks` : `{detected, start}`, date de l'annonce et début estimé du nouveau
    régime. `recent` : probabilité, à chaque date, qu'une rupture ait moins de
    `RECENT` périodes."""
    if scale not in ("robust", "raw"):
        raise ValueError("échelle inconnue (robust ou raw)")
    if not 20 <= mean_run <= 5000:
        raise ValueError("Durée moyenne entre deux ruptures : entre 20 et 5000 périodes.")
    s = pd.Series(x).replace([np.inf, -np.inf], np.nan).dropna().astype(float)
    n = len(s)
    require(n, MINIMUM["online_breaks"], "la détection de rupture en ligne")
    y = s.to_numpy()
    first = y[:WARMUP]
    var0 = float(first.var(ddof=1))
    if var0 <= 0:
        raise ValueError(f"Les {WARMUP} premières valeurs sont constantes : la loi de départ ne peut pas être réglée.")
    if scale == "robust":
        y = _clip_on_past(y, WARMUP)
    recent, mode, short = run_length_filter(y, float(mean_run), float(first.mean()), var0)
    recent[:WARMUP] = np.nan
    found, last_start = [], WARMUP
    for t in range(WARMUP + 1, n):
        if recent[t] >= threshold:
            start = t - int(short[t]) + 1
            if start > last_start + RECENT:                    # la même rupture n'est pas annoncée deux fois
                found.append({"detected": s.index[t].strftime("%Y-%m-%d"), "start": s.index[start].strftime("%Y-%m-%d"), "delay": t - start})
                last_start = start
    from patrick.exploration.studies import clean

    return clean({"n_obs": n, "mean_run": mean_run, "scale": scale, "threshold": threshold, "recent_window": RECENT, "warmup": WARMUP,
                  "breaks": found, "dates": [d.strftime("%Y-%m-%d") for d in s.index], "recent": recent, "run_length": mode,
                  "last_recent": float(recent[-1]), "last_run_length": int(mode[-1])})
