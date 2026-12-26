"""Activité économique du jour : un facteur commun à quelques séries mensuelles, mis à jour à chaque publication (VO24).

    y_{i,m} = l_i x_m + e_{i,m},   x_m = phi x_{m-1} + u_m,   u ~ N(0,1)
Filtre de Kalman avec valeurs manquantes (Giannone, Reichlin et Small 2008), estimation par EM (Banbura et Modugno 2014). Un jour donné, seules les
valeurs DÉJÀ PUBLIÉES entrent : le mois en cours est prévu, puis corrigé au fil des publications.

Entrée : `values` (mois x séries, variations stationnaires) et `released` (même forme, date de publication de chaque valeur). Si `values` est la version
actuelle de FRED, les dates sont justes mais les révisions ultérieures sont vues : c'est un pseudo temps réel, à dire avec le résultat.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.econometrics.sample_size import require

MIN_MONTHS = 60


def _filter(z: np.ndarray, load: np.ndarray, noise: np.ndarray, phi: float, first: tuple[float, float]) -> tuple[np.ndarray, ...]:
    """Moyennes et variances prédites et filtrées (état scalaire), et log-vraisemblance. `first` : moyenne et variance prédites du premier mois."""
    n = len(z)
    mp, vp, mf, vf, loglik = np.empty(n), np.empty(n), np.empty(n), np.empty(n), 0.0
    m, v = first
    seen = np.isfinite(z)
    for t in range(n):
        mp[t], vp[t] = m, v
        s = seen[t]
        l, r = load[s], noise[s]
        e = z[t, s] - l * m
        info, score = float(np.sum(l * l / r)), float(np.sum(l * e / r))
        post = 1 / (1 / v + info)
        loglik -= 0.5 * (s.sum() * np.log(2 * np.pi) + np.sum(np.log(r)) + np.log(v / post) + np.sum(e * e / r) - score * score * post)
        mf[t], vf[t] = m + post * score, post
        m, v = phi * mf[t], phi * phi * post + 1.0
    return mp, vp, mf, vf, np.array(loglik)


def _smooth(mp, vp, mf, vf, phi) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    n = len(mf)
    ms, vs, lag = mf.copy(), vf.copy(), np.zeros(n)
    for t in range(n - 2, -1, -1):
        j = vf[t] * phi / vp[t + 1]
        ms[t] = mf[t] + j * (ms[t + 1] - mp[t + 1])
        vs[t] = vf[t] + j * j * (vs[t + 1] - vp[t + 1])
        lag[t + 1] = j * vs[t + 1]
    return ms, vs, lag


def fit_factor(values: pd.DataFrame, *, max_iter: int = 200, tol: float = 1e-5) -> dict:
    """EM jusqu'à ce que la vraisemblance ne monte plus. Le signe est fixé : charges de somme positive."""
    d = pd.DataFrame(values).replace([np.inf, -np.inf], np.nan)
    if d.shape[1] < 3:
        raise ValueError("Il faut au moins 3 séries pour un facteur commun.")
    require(int(d.notna().sum().min()), MIN_MONTHS, "un facteur commun", "Compté sur la série la plus courte.")
    mean, sd = d.mean(), d.std()
    if (sd == 0).any():
        raise ValueError("Une des séries est constante.")
    z = ((d - mean) / sd).to_numpy(dtype=float)
    filled, seen = np.nan_to_num(z), np.isfinite(z)
    u, s, vt = np.linalg.svd(filled, full_matrices=False)
    phi = 0.7
    load = vt[0] * s[0] / np.sqrt(len(z)) * np.sqrt(1 - phi * phi)
    noise = np.maximum(np.nanvar(z - np.outer(u[:, 0] * np.sqrt(len(z)), vt[0] * s[0] / np.sqrt(len(z))), axis=0), 0.05)
    previous, converged, ms, loglik = -np.inf, False, np.empty(0), 0.0
    for _ in range(max_iter):
        mp, vp, mf, vf, ll = _filter(z, load, noise, phi, (0.0, 1 / (1 - phi * phi)))
        loglik = float(ll)
        ms, vs, lag = _smooth(mp, vp, mf, vf, phi)
        if loglik - previous < tol * abs(loglik):
            converged = True
            break
        previous = loglik
        second = ms * ms + vs
        load = np.array([np.sum(z[o, i] * ms[o]) / np.sum(second[o]) for i, o in enumerate(seen.T)])
        noise = np.maximum([np.mean((z[o, i] - load[i] * ms[o]) ** 2 + load[i] ** 2 * vs[o]) for i, o in enumerate(seen.T)], 1e-3)
        cross = np.sum(ms[1:] * ms[:-1] + lag[1:])
        phi = float(np.clip(cross / np.sum(second[:-1]), -0.99, 0.99))
        q = np.mean(second[1:] - 2 * phi * (ms[1:] * ms[:-1] + lag[1:]) + phi * phi * second[:-1])
        load = load * np.sqrt(max(q, 1e-8))                                          # variance du choc ramenée à 1 : échelle portée par les charges
    if load.sum() < 0:
        load, ms = -load, -ms
    return {"loadings": pd.Series(load, index=d.columns), "noise": pd.Series(noise, index=d.columns), "phi": phi, "mean": mean, "sd": sd, "loglik": loglik,
            "converged": converged, "factor": pd.Series(ms, index=d.index), "scale": float(1 / np.sqrt(1 - phi * phi)), "n_obs": len(d)}


def known_values(values: pd.DataFrame, released: pd.DataFrame, day: pd.Timestamp) -> pd.DataFrame:
    """Valeurs publiées au plus tard le `day`, mois postérieurs retirés."""
    return values.where(released <= day).loc[:day]


def nowcast(values: pd.DataFrame, released: pd.DataFrame, days: pd.DatetimeIndex, *, refit_every_months: int = 12, tail: int = 24) -> pd.DataFrame:
    """Pour chaque jour : `activity`, facteur attendu du mois en cours (en écarts-types), et une colonne par série, sa valeur prévue pour ce mois.
    Paramètres réestimés tous les `refit_every_months` mois sur ce qui était publié. Le filtre repart `tail` mois plus tôt, assez pour oublier son départ."""
    if not values.index.equals(released.index) or list(values.columns) != list(released.columns):
        raise ValueError("`values` et `released` doivent avoir les mêmes mois et les mêmes séries.")
    fit, fitted_at, rows = None, None, []
    for day in pd.DatetimeIndex(days):
        month = day.to_period("M")
        if fit is None or fitted_at is None or (month - fitted_at).n >= refit_every_months:
            fit, fitted_at = fit_factor(known_values(values, released, day).dropna(how="all")), month
        known = known_values(values, released, day).iloc[-tail:]
        periods = pd.period_range(known.index[0].to_period("M"), month, freq="M")
        known.index = known.index.to_period("M")
        z = ((known.reindex(periods) - fit["mean"]) / fit["sd"]).to_numpy(dtype=float)
        load, noise = fit["loadings"].to_numpy(), fit["noise"].to_numpy()
        x = _filter(z, load, noise, fit["phi"], (0.0, fit["scale"] ** 2))[2][-1]
        rows.append([x / fit["scale"], *(fit["mean"].to_numpy() + fit["sd"].to_numpy() * load * x)])
    return pd.DataFrame(rows, index=pd.DatetimeIndex(days), columns=["activity", *values.columns])


def simulate_panel(months: int, loadings: np.ndarray, phi: float, noise: float, seed: int = 0) -> tuple[pd.DataFrame, np.ndarray]:
    rng = np.random.default_rng(seed)
    x = np.zeros(months)
    for t in range(1, months):
        x[t] = phi * x[t - 1] + rng.standard_normal()
    y = x[:, None] * np.asarray(loadings) + rng.standard_normal((months, len(loadings))) * noise
    return pd.DataFrame(y, index=pd.date_range("2000-01-01", periods=months, freq="MS"), columns=[f"s{i}" for i in range(len(loadings))]), x
