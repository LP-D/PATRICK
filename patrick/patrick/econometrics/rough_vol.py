"""Prévision de volatilité rugueuse à un seul paramètre (Gatheral, Jaisson et Rosenbaum 2018) (VO8).

Si le log de la variance suit un mouvement brownien fractionnaire de paramètre de Hurst H < 1/2, sa prévision à D jours est une moyenne pondérée de
tout son passé, dont les poids ne dépendent que de H : ni constante, ni moyenne de long terme. H est le seul paramètre.

L'article donne ces poids par une intégrale en temps continu. Appliquée telle quelle à des points quotidiens, elle donne trop de poids au dernier jour
(0,69 au lieu de 0,55 à H = 0,15) et l'ajustement compense en poussant H vers 0. On utilise donc l'espérance conditionnelle exacte du processus
observé une fois par jour : système de Toeplitz sur les accroissements. H est choisi sur le passé par l'erreur de prévision ; `hurst_variogram` donne
la lecture habituelle.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.linalg import solve_toeplitz
from scipy.optimize import minimize_scalar
from scipy.signal import fftconvolve

from patrick.econometrics.forecast_eval import TINY
from patrick.econometrics.sample_size import MINIMUM, require

MAX_LAG = 500
H_BOUNDS = (0.01, 0.49)


def kernel(h: float, horizon: int = 1, max_lag: int = MAX_LAG) -> np.ndarray:
    """Poids des `max_lag` dernières valeurs (0 = dernière date connue), de somme 1."""
    if not 0 < h < 0.5:
        raise ValueError("H doit être strictement entre 0 et 0,5.")
    if horizon < 1 or max_lag < 2:
        raise ValueError("horizon >= 1 et max_lag >= 2 attendus.")
    j, p = np.arange(max_lag - 1, dtype=float), 2 * h
    gamma = 0.5 * ((j + 1) ** p - 2 * j ** p + np.abs(j - 1) ** p)                               # autocovariance des accroissements quotidiens
    cross = 0.5 * ((horizon + j + 1) ** p - (j + 1) ** p - (horizon + j) ** p + j ** p)            # avec l'accroissement à prévoir
    phi = solve_toeplitz(gamma, cross)
    return np.concatenate([[1.0 + phi[0]], np.diff(phi), [-phi[-1]]])


def _predict(log_v: np.ndarray, h: float, horizon: int, max_lag: int) -> np.ndarray:
    """Prévision de log v à `horizon` jours depuis chaque date, NaN tant que `max_lag` jours de passé manquent."""
    out = np.full(len(log_v), np.nan)
    out[max_lag - 1:] = fftconvolve(log_v, kernel(h, horizon, max_lag), mode="valid")
    return out


def _errors(log_v: np.ndarray, h: float, horizon: int, max_lag: int) -> np.ndarray:
    pred = _predict(log_v, h, horizon, max_lag)
    return log_v[max_lag - 1 + horizon:] - pred[max_lag - 1:-horizon]


def fit_hurst(log_v: np.ndarray, horizon: int = 1, max_lag: int = MAX_LAG) -> float:
    """H qui minimise l'erreur quadratique de prévision à `horizon` jours sur l'échantillon fourni."""
    if len(log_v) < max_lag + horizon + 50:
        raise ValueError(f"Série trop courte pour estimer H ({len(log_v)} observations, {max_lag + horizon + 50} attendues).")
    if float(np.ptp(log_v)) == 0.0:
        raise ValueError("Volatilité constante : H n'est pas identifiable.")
    res = minimize_scalar(lambda h: float(np.mean(_errors(log_v, h, horizon, max_lag) ** 2)), bounds=H_BOUNDS, method="bounded", options={"xatol": 1e-3})
    return float(res.x)


def hurst_variogram(log_v: np.ndarray, lags: tuple[int, ...] = (1, 2, 4, 8, 16, 32)) -> float:
    """Pente de log E|log v_{t+k} - log v_t|² contre log k, divisée par 2. Une mesure bruitée fait baisser cette pente : H estimé trop bas."""
    x = np.asarray(log_v, dtype=float)
    require(len(x), MINIMUM["local_whittle"], "un variogramme")
    if float(np.ptp(x)) == 0.0:
        raise ValueError("Volatilité constante : H n'est pas identifiable.")
    moments = [float(np.mean((x[k:] - x[:-k]) ** 2)) for k in lags]
    return float(np.polyfit(np.log(lags), np.log(moments), 1)[0] / 2)


def rough_forecasts(variance: pd.Series, min_train: int, refit_every: int, horizon: int = 1, max_lag: int = MAX_LAG) -> pd.DataFrame:
    """Variance prévue pour chaque date (depuis `horizon` jours avant). H et la correction de retransformation (moyenne de exp(erreur)) viennent du
    passé seul. `attrs["hurst"]` : H de chaque réestimation."""
    s = pd.Series(variance).replace([np.inf, -np.inf], np.nan).dropna()
    n = len(s)
    if n <= min_train + 10:
        raise ValueError(f"Série trop courte pour une prévision hors échantillon ({n} observations, apprentissage minimal {min_train}).")
    log_v = np.log(s.clip(lower=TINY).to_numpy())
    out, hurst = np.empty(n - min_train), []
    for start in range(min_train, n, refit_every):
        stop = min(start + refit_every, n)
        h = fit_hurst(log_v[:start], horizon, max_lag)
        hurst.append(h)
        smear = float(np.mean(np.exp(_errors(log_v[:start], h, horizon, max_lag))))
        pred = _predict(log_v[:stop], h, horizon, max_lag)
        out[start - min_train:stop - min_train] = np.exp(pred[start - horizon:stop - horizon]) * smear
    frame = pd.DataFrame({"var": out}, index=s.index[min_train:])
    frame.attrs["hurst"] = hurst
    return frame


def simulate_fbm(n: int, h: float, seed: int = 0) -> np.ndarray:
    """Mouvement brownien fractionnaire exact (accroissements tirés par plongement circulant de Davies et Harte)."""
    k = np.arange(n + 1, dtype=float)
    gamma = 0.5 * (np.abs(k + 1) ** (2 * h) - 2 * k ** (2 * h) + np.abs(k - 1) ** (2 * h))
    eig = np.fft.fft(np.concatenate([gamma, gamma[-2:0:-1]])).real.clip(min=0.0)
    m, rng = len(eig), np.random.default_rng(seed)
    noise = np.fft.fft(np.sqrt(eig / m) * (rng.standard_normal(m) + 1j * rng.standard_normal(m)))
    return np.cumsum(noise.real[:n])
