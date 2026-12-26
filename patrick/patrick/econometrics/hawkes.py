"""Intensité de Hawkes sur des jours de choc (VO22) : un choc rend-il le suivant plus probable, et pour combien de temps ?

En temps quotidien, avec N_t = 1 si le jour t est un choc :
    P(N_t = 1 | passé) = 1 - exp(-lambda_t),   lambda_t = mu + n · somme_{k>=1} (1 - e^-b) e^{-b (k-1)} N_{t-k}
`n` (ratio de branchement, 0 <= n < 1) : nombre moyen de chocs déclenchés directement par un choc. ln 2 / b : demi-vie en jours.

Le résultat dépend de la DÉFINITION du choc. Un seuil fixe sur |r| capte surtout la persistance de la volatilité, déjà décrite par un HAR ; un choc
défini relativement à la volatilité prévue mesure ce qui reste. `shock_days` fait les deux.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.optimize import minimize
from scipy.signal import lfilter

from patrick.econometrics.sample_size import require

MIN_OBS = 250
MIN_EVENTS = 15
_BAD = 1e10


def shock_days(returns: pd.Series, *, rate: float = 0.05, window: int = 500, volatility: pd.Series | None = None) -> pd.Series:
    """1 si |r_t| (ou |r_t| / volatilité prévue) dépasse son quantile 1 - `rate` des `window` jours PRÉCÉDENTS ; les premiers jours sont retirés."""
    if not 0 < rate < 0.5:
        raise ValueError("rate entre 0 et 0,5 attendu.")
    x = pd.Series(returns).abs()
    if volatility is not None:
        x = (x / pd.Series(volatility)).replace([np.inf, -np.inf], np.nan)
    x = x.dropna()
    limit = x.shift(1).rolling(window).quantile(1 - rate)
    return (x > limit)[limit.notna()].astype(int)


def intensity(events: np.ndarray, mu: float, n: float, b: float) -> np.ndarray:
    """lambda_t pour chaque jour, à partir des seuls jours précédents."""
    decay = np.exp(-b)
    excite = lfilter([0.0, n * (1 - decay)], [1.0, -decay], events)
    return mu + np.asarray(excite)


def _loglik(events: np.ndarray, lam: np.ndarray) -> float:
    lam = np.maximum(lam, 1e-12)
    return float(np.sum(np.where(events > 0, np.log(-np.expm1(-lam)), -lam)))


def _unpack(x) -> tuple[float, float, float]:
    return float(np.exp(np.clip(x[0], -20, 3))), float(0.999 / (1 + np.exp(-np.clip(x[1], -20, 20)))), float(np.exp(np.clip(x[2], -6, 3)))


def _fit(events: np.ndarray, starts=((-1.0, -1.5), (0.0, -3.5))) -> tuple[tuple[float, float, float], float]:
    base = np.log(max(events.mean(), 1e-6) * 0.7)
    best = min((minimize(lambda x: -_loglik(events, intensity(events, *_unpack(x))), np.array([base, *s]), method="Nelder-Mead",
                         options={"maxiter": 300, "xatol": 1e-3, "fatol": 1e-4}) for s in starts), key=lambda r: r.fun)
    return _unpack(best.x), -float(best.fun)


def _poisson_loglik(events: np.ndarray) -> float:
    p = float(events.mean())
    return len(events) * (p * np.log(p) + (1 - p) * np.log(1 - p))


def _check(events: pd.Series) -> np.ndarray:
    e = pd.Series(events).dropna().to_numpy(dtype=float)
    require(len(e), MIN_OBS, "un processus de Hawkes")
    if not np.isin(e, (0.0, 1.0)).all():
        raise ValueError("Une série de 0 et de 1 est attendue (1 = jour de choc).")
    if e.sum() < MIN_EVENTS or e.mean() > 0.5:
        raise ValueError(f"Il faut au moins {MIN_EVENTS} chocs, et moins d'un jour sur deux ({int(e.sum())} sur {len(e)}).")
    return e


def fit_hawkes(events: pd.Series, *, reps: int = 199, seed: int = 0) -> dict:
    """Estimation et test contre des chocs sans mémoire. La p-value vient de permutations des jours : n = 0 est au bord du domaine et b n'y est plus
    identifié, un khi-deux serait faux. `reps=0` : pas de test."""
    e = _check(events)
    (mu, n, b), loglik = _fit(e)
    lr = 2 * max(0.0, loglik - _poisson_loglik(e))
    pvalue = None
    if reps:
        rng = np.random.default_rng(seed)
        null = [2 * max(0.0, _fit(rng.permutation(e))[1] - _poisson_loglik(e)) for _ in range(reps)]
        pvalue = float((1 + np.sum(np.array(null) >= lr)) / (reps + 1))
    return {"mu": mu, "branching": n, "decay": b, "half_life": float(np.log(2) / b), "loglik": loglik, "lr_stat": lr, "pvalue": pvalue,
            "n_obs": len(e), "n_events": int(e.sum()), "intensity": pd.Series(intensity(e, mu, n, b), index=pd.Series(events).dropna().index)}


def hawkes_forecasts(events: pd.Series, min_train: int, refit_every: int) -> pd.DataFrame:
    """Probabilité de choc du jour, hors échantillon : `hawkes`, `constant` (fréquence passée) et la réalisation `actual`."""
    e = _check(events)
    index = pd.Series(events).dropna().index
    n = len(e)
    if n <= min_train + 10 or e[:min_train].sum() < MIN_EVENTS:
        raise ValueError("Apprentissage trop court ou trop peu de chocs pour une prévision hors échantillon.")
    rows = np.empty((n - min_train, 2))
    for start in range(min_train, n, refit_every):
        stop = min(start + refit_every, n)
        params, _ = _fit(e[:start], starts=((-1.0, -1.5),))
        rows[start - min_train:stop - min_train, 0] = -np.expm1(-intensity(e[:stop], *params)[start:])
        rows[start - min_train:stop - min_train, 1] = e[:start].mean()
    return pd.DataFrame({"hawkes": rows[:, 0], "constant": rows[:, 1], "actual": e[min_train:]}, index=index[min_train:])


def simulate_hawkes(n_days: int, mu: float, branching: float, decay: float, seed: int = 0) -> pd.Series:
    if not 0 <= branching < 1:
        raise ValueError("Le ratio de branchement doit être entre 0 et 1.")
    u, out, excite, d = np.random.default_rng(seed).random(n_days), np.zeros(n_days, dtype=int), 0.0, np.exp(-decay)
    for t in range(n_days):
        out[t] = u[t] < -np.expm1(-(mu + excite))
        excite = d * excite + branching * (1 - d) * out[t]
    return pd.Series(out, index=pd.bdate_range("2000-01-03", periods=n_days))
