"""Filtre à particules (`spike.particle_filter_vol`) avec ses boucles compilées : mêmes valeurs au bit près.

Pourquoi : l'original enchaîne une vingtaine d'appels numpy par jour sur 200 nombres, donc surtout des frais d'appel. Il tourne pour chaque
série et chaque pli. Mesures : `docs/audits/boucles-compilees-2026-12-28.md`.

Pourquoi un module à part : `spike.py` fait partie de l'empreinte du code des variables (`pool_cache.FEATURE_CODE_HASH`) ; le modifier
invaliderait tout le cache. Ce module remplace la fonction à l'import du paquet `patrick.features` (même principe que `hurst_fast`).

Pourquoi c'est identique au bit près : les tirages, les exponentielles et les logarithmes restent ceux de numpy (numba a les siens, qui
arrondissent autrement, et un rééchantillonnage peut alors basculer d'une particule à l'autre). Le reste est de l'arithmétique dans le même
ordre, y compris les sommes par paires de numpy (`_pairwise`).

Cas laissés au calcul d'origine : numba absent, ou tirage au-delà du dernier poids cumulé. Garde-fou : la version rapide ne s'installe
que si le code source de l'original est celui contre lequel elle a été vérifiée (`_REFERENCE_SOURCE_SHA256`).
"""
from __future__ import annotations

import functools
import logging
from collections.abc import Callable

import numpy as np
import pandas as pd

from patrick.core import compiled
from patrick.features import spike
from patrick.features.kalman_fast import source_sha256

logger = logging.getLogger("patrick.compiled")

_REFERENCE_SOURCE_SHA256 = "dcb7e6947c1385f32abd4114e407362295bd52566b1a2dca86fc824151661dfd"
_reference = spike.particle_filter_vol           # le calcul d'origine


def _log_weights(log_var: np.ndarray, var: np.ndarray, r2: float) -> np.ndarray:
    """Log-vraisemblance de chaque particule, son maximum ramené à zéro ; `log_var` = log(2 pi var)."""
    out = np.empty(len(var))
    top = -np.inf
    for i in range(len(var)):
        out[i] = -0.5 * (log_var[i] + r2 / var[i])
        if out[i] > top or np.isnan(out[i]):
            top = out[i]
    for i in range(len(var)):
        out[i] -= top
    return out


def _pairwise(a: np.ndarray) -> float:
    """Somme dans l'ordre de numpy pour 8 à 256 valeurs : huit cumuls par bloc d'au plus 128, un tableau plus long coupé en deux."""
    n = len(a)
    half = n // 2 - (n // 2) % 8 if n > 128 else 0
    result = 0.0
    for lo, hi in ((0, half), (half, n)):
        if hi == lo:
            continue
        r = np.empty(8)
        for j in range(8):
            r[j] = a[lo + j]
        end = hi - (hi - lo) % 8
        for i in range(lo + 8, end, 8):
            for j in range(8):
                r[j] += a[i + j]
        total = ((r[0] + r[1]) + (r[2] + r[3])) + ((r[4] + r[5]) + (r[6] + r[7]))
        for i in range(end, hi):
            total += a[i]
        result += total
    return result


@functools.lru_cache(maxsize=1)
def _kernels() -> tuple[Callable, Callable, Callable] | None:
    """Les trois boucles compilées, au premier usage ; None si numba manque."""
    if not compiled.available():
        return None
    import numba

    try:
        pairwise = numba.njit(cache=True)(_pairwise)

        @numba.njit(cache=True, error_model="numpy")
        def update(likelihood: np.ndarray, weights: np.ndarray, particles: np.ndarray) -> tuple[np.ndarray, float, float]:
            """Nouveaux poids, moyenne pondérée des particules et nombre effectif de particules."""
            n = len(weights)
            w = likelihood * weights
            total = pairwise(w)
            w = w / total if total > 0 else np.ones(n) / n
            return w, pairwise(particles * w) / pairwise(w), 1.0 / pairwise(w * w)

        @numba.njit(cache=True, error_model="numpy")
        def resample(particles: np.ndarray, weights: np.ndarray, shift: float) -> tuple[np.ndarray, bool]:
            """Rééchantillonnage systématique ; faux si une position dépasse le dernier poids cumulé."""
            n = len(particles)
            out = np.empty(n)
            j, cumulated = 0, weights[0]
            for i in range(n):
                while not cumulated >= (shift + i) / n:
                    j += 1
                    if j == n:
                        return out, False
                    cumulated += weights[j]
                out[i] = particles[j]
            return out, True

        ones = np.ones(8)
        log_weights = numba.njit(cache=True, error_model="numpy")(_log_weights)
        log_weights(ones, ones, 1.0)
        update(ones, ones / 8, ones)
        resample(ones, ones / 8, 0.5)
    except Exception as e:  # noqa: BLE001 -- dossier de cache interdit, version incompatible : l'original suffit
        logger.warning("Filtre à particules non compilé, calcul d'origine : %s", e)
        return None
    return log_weights, update, resample


def particle_filter_vol(series: pd.Series, n_particles: int = 200, seed: int = 42, fit_end_idx: int | None = None) -> pd.Series:
    """Remplace `spike.particle_filter_vol` : même signature. Le calage est celui de l'original, ligne pour ligne."""
    kernels = _kernels() if 8 <= n_particles <= 256 else None
    if kernels is None:
        return _reference(series, n_particles, seed, fit_end_idx)
    log_weights, update, resample = kernels
    ret = spike.safe_pct_change(series).fillna(0.0).values
    n = len(ret)
    log_r2 = np.log(ret ** 2 + 1e-8)
    valid = np.isfinite(log_r2)
    if ret.dtype != np.float64 or valid.sum() < 50:
        return _reference(series, n_particles, seed, fit_end_idx)
    fit_valid = valid
    if fit_end_idx is not None:
        fit_valid = valid.copy()
        fit_valid[min(fit_end_idx, n):] = False
        if fit_valid.sum() < 50:
            fit_valid = valid
    y = log_r2[fit_valid]
    mu = float(y.mean())
    y_c = y - mu
    phi = float(np.clip(np.corrcoef(y_c[:-1], y_c[1:])[0, 1], -0.98, 0.98)) if len(y_c) > 2 else 0.9
    resid = y_c[1:] - phi * y_c[:-1]
    sigma_eta = max(float(resid.std()), 1e-3)

    rng = np.random.default_rng(seed)
    particles = rng.normal(mu, sigma_eta / np.sqrt(max(1 - phi ** 2, 1e-6)), n_particles)
    uniform = np.ones(n_particles) / n_particles
    weights = uniform
    filtered = np.full(n, np.nan)
    for t in range(n):
        r2 = ret[t] ** 2                         # sur un nombre seul : le carré d'un tableau peut arrondir autrement
        particles = mu + phi * (particles - mu) + rng.normal(0, sigma_eta, n_particles)
        var = np.exp(particles)
        weights, filtered[t], effective = update(np.exp(log_weights(np.log(2 * np.pi * var), var, r2)), weights, particles)
        if effective < n_particles / 2:
            particles, ok = resample(particles, weights, rng.random())
            if not ok:
                return _reference(series, n_particles, seed, fit_end_idx)
            weights = uniform
    return pd.Series(np.exp(filtered / 2), index=series.index, name="particle_filtered_vol")


INSTALLED = source_sha256(_reference) == _REFERENCE_SOURCE_SHA256
if INSTALLED:
    spike.particle_filter_vol = particle_filter_vol
