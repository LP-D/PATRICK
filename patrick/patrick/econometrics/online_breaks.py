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

from patrick.core import compiled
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


@compiled.loop
def _clip_on_past(y: np.ndarray, start: int) -> np.ndarray:
    """Borne chaque valeur à ±`CLIP` écarts-types robustes des `start` précédentes (médiane et écart absolu médian, passé seulement)."""
    out = y.copy()
    for t in range(start, len(y)):
        past = np.sort(y[max(0, t - 250):t])
        m = len(past)
        mid = (past[(m - 1) // 2] + past[m // 2]) / 2
        gaps = np.sort(np.abs(past - mid))
        spread = 1.4826 * ((gaps[(m - 1) // 2] + gaps[m // 2]) / 2)
        if spread > 0:
            out[t] = min(max(y[t], mid - CLIP * spread), mid + CLIP * spread)
    return out


def run_length_filter(y: np.ndarray, mean_run: float, mu0: float, var0: float, max_run: int = MAX_RUN) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """À chaque date : P(durée <= RECENT), durée la plus probable, et durée la plus probable parmi les seules durées courtes (elle date la rupture
    au moment de l'annonce, quand l'ancien régime reste la durée la plus probable prise isolément). Récursion en O(n x max_run)."""
    alpha = PRIOR_SHAPE + 0.5 * np.arange(len(y) + 1)          # la forme ne dépend que du nombre de valeurs vues : gammaln calculé une fois
    log_norm = special.gammaln(alpha + 0.5) - special.gammaln(alpha)
    return _run_length_loop(y, log_norm, -math.log(mean_run), math.log1p(-1.0 / mean_run), mu0, var0 * (PRIOR_SHAPE - 1.0), max_run, RECENT)


@compiled.loop
def _run_length_loop(y: np.ndarray, log_norm: np.ndarray, log_h: float, log_1mh: float, mu0: float, beta0: float,
                     max_run: int, last: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    n = len(y)
    log_p, mu, beta, seen = np.zeros(max_run + 1), np.zeros(max_run + 1), np.zeros(max_run + 1), np.zeros(max_run + 1, dtype=np.int64)
    mu[0], beta[0] = mu0, beta0                                # `seen` : valeurs vues par chaque durée (kappa et alpha en découlent)
    size = 1
    recent, mode, short = np.empty(n), np.empty(n, dtype=np.int64), np.empty(n, dtype=np.int64)
    for t in range(n):
        top = -np.inf
        for i in range(size):
            kappa, alpha = PRIOR_STRENGTH + seen[i], PRIOR_SHAPE + 0.5 * seen[i]
            scale2 = beta[i] * (kappa + 1) / (alpha * kappa)
            gap = y[t] - mu[i]
            log_p[i] += (log_norm[seen[i]] - 0.5 * math.log(2 * math.pi * alpha * scale2)
                         - (alpha + 0.5) * math.log1p(gap * gap / scale2 / (2 * alpha)))
            top = max(top, log_p[i])
            beta[i] += kappa * gap * gap / (2 * (kappa + 1))
            mu[i] = (kappa * mu[i] + y[t]) / (kappa + 1)
        total = 0.0
        for i in range(size):
            total += math.exp(log_p[i] - top)
        for i in range(size, 0, -1):                           # toutes les durées s'allongent d'une date
            log_p[i], mu[i], beta[i], seen[i] = log_p[i - 1] + log_1mh, mu[i - 1], beta[i - 1], seen[i - 1] + 1
        log_p[0], mu[0], beta[0], seen[0] = top + math.log(total) + log_h, mu0, beta0, 0
        size += 1
        if size > max_run:                                     # la masse de la durée la plus longue rejoint celle d'avant
            size = max_run
            high, low = max(log_p[size - 1], log_p[size]), min(log_p[size - 1], log_p[size])
            log_p[size - 1] = high + math.log1p(math.exp(low - high))
            mu[size - 1], beta[size - 1], seen[size - 1] = mu[size], beta[size], seen[size]
        top = -np.inf
        for i in range(size):
            top = max(top, log_p[i])
        total = 0.0
        for i in range(size):
            total += math.exp(log_p[i] - top)
        norm = top + math.log(total)
        mass, best, best_short = 0.0, 0, 1
        for i in range(size):
            log_p[i] -= norm
            if i <= last:
                mass += math.exp(log_p[i])
                if i > 1 and log_p[i] > log_p[best_short]:
                    best_short = i
            if log_p[i] > log_p[best]:
                best = i
        recent[t], mode[t], short[t] = mass, best, best_short  # 0 voudrait dire « à partir de demain »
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
