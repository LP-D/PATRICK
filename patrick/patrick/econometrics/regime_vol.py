"""Volatilité à composantes : GARCH-MIDAS (VO3) et GARCH à changement de régime de Haas, Mittnik et Paolella (2004) (VO4).

GARCH-MIDAS (Engle, Ghysels et Sohn 2013) : r_t = sqrt(tau_t g_t) z_t. La composante longue log tau_t = m + theta · somme_k phi_k(w) X_{k} suit une
série macro mensuelle, lue à ses dates de DISPONIBILITÉ ; la composante courte g_t est un GARCH(1,1) de moyenne 1.

MS-GARCH : deux GARCH(1,1) qui tournent en parallèle, chacun avec sa propre variance passée, et une chaîne de Markov qui choisit lequel s'applique.
La forme de Haas évite la dépendance à tout le chemin des régimes ; la variance prévue est la moyenne des deux, pondérée par la probabilité prévue.

Rendements décimaux en entrée, estimation en pourcent.
"""
from __future__ import annotations

from math import exp, log, pi, sqrt

import numpy as np
import pandas as pd
from scipy.optimize import minimize
from scipy.signal import lfilter

from patrick.econometrics.midas import beta_weights, lag_matrix
from patrick.econometrics.sample_size import MINIMUM, require

_BAD = 1e10
MIDAS_LAGS = 24


def _sig(x: float) -> float:
    return 1.0 / (1.0 + exp(-min(max(x, -30.0), 30.0)))


def _logit(p: float) -> float:
    return log(p / (1 - p))


def _recursion(const: np.ndarray, beta: float, first: float) -> np.ndarray:
    """h_0 = first, h_t = const_t + beta h_{t-1}."""
    out = np.empty(len(const) + 1)
    out[0] = first
    out[1:] = lfilter([1.0], [1.0, -beta], const, zi=np.array([beta * first]))[0]
    return out


def _clean(returns: pd.Series, minimum: int, what: str) -> pd.Series:
    s = pd.Series(returns).replace([np.inf, -np.inf], np.nan).dropna()
    require(len(s), minimum, what)
    if float(np.ptp(s)) == 0.0:
        raise ValueError("Série constante : la variance conditionnelle n'est pas identifiable.")
    return s * 100.0


def _simplex(fun, x0, maxiter: int):
    return minimize(fun, x0, method="Nelder-Mead", options={"maxiter": maxiter, "xatol": 1e-3, "fatol": 1e-3, "adaptive": True})


# ---------------------------------------------------------------- GARCH-MIDAS
def _midas_unpack(x) -> dict:
    persistence = 0.9999 * _sig(x[3])
    return {"m": float(x[0]), "theta": float(x[1]), "w": 1.0 + exp(min(x[2], 4.0)), "alpha": persistence * _sig(x[4]), "beta": persistence * (1 - _sig(x[4]))}


def _midas_paths(p: dict, y: np.ndarray, lags: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    tau = np.exp(np.clip(p["m"] + p["theta"] * (lags @ beta_weights(lags.shape[1], p["w"])), -30, 30))
    g = _recursion(1 - p["alpha"] - p["beta"] + p["alpha"] * y[:-1] ** 2 / tau[:-1], p["beta"], 1.0)
    return tau, g


def _midas_nll(x, y, lags) -> float:
    tau, g = _midas_paths(_midas_unpack(x), y, lags)
    h = tau * g
    if not np.all(np.isfinite(h)) or h.min() <= 0:
        return _BAD
    return 0.5 * float(np.sum(np.log(h) + y * y / h))


def _midas_estimate(y, lags, start=None):
    x0 = np.array([log(float(np.mean(y * y))), 0.0, 1.0, _logit(0.98), _logit(0.08)]) if start is None else start
    res = _simplex(lambda x: _midas_nll(x, y, lags), x0, 1500)
    if res.fun >= _BAD:
        raise ValueError("GARCH-MIDAS : l'estimation n'a pas trouvé de point admissible.")
    return res


def _midas_inputs(returns: pd.Series, macro: pd.Series, k: int) -> tuple[pd.Series, np.ndarray]:
    s = _clean(returns, MINIMUM["variance"], "un GARCH-MIDAS")
    lags = lag_matrix(macro, pd.DatetimeIndex(s.index), k)
    keep = np.isfinite(lags).all(axis=1)
    require(int(keep.sum()), MINIMUM["variance"], "un GARCH-MIDAS", "La série macro commence trop tard.")
    return s[keep], lags[keep]


def fit_garch_midas(returns: pd.Series, macro: pd.Series, k: int = MIDAS_LAGS) -> dict:
    """`macro` : indexée par dates de disponibilité. `theta` se lit pour une hausse d'un écart-type de la série. `lr_stat` compare à theta = 0."""
    s, lags = _midas_inputs(returns, macro, k)
    mean, sd = float(lags[:, 0].mean()), float(lags[:, 0].std())
    if sd == 0:
        raise ValueError("Série macro constante : son effet n'est pas identifiable.")
    y, z = s.to_numpy() - float(s.mean()), (lags - mean) / sd
    res = _midas_estimate(y, z)
    null = _simplex(lambda x: _midas_nll([x[0], 0.0, 0.0, x[1], x[2]], y, z), np.array([res.x[0], res.x[3], res.x[4]]), 600)
    p = _midas_unpack(res.x)
    tau, g = _midas_paths(p, y, z)
    return {"params": p, "nll": float(res.fun), "lr_stat": 2 * max(0.0, float(null.fun - res.fun)), "converged": bool(res.success), "n_obs": len(s),
            "scale": "percent", "long_run": pd.Series(tau / 1e4, index=s.index), "variance": pd.Series(tau * g / 1e4, index=s.index)}


def garch_midas_forecasts(returns: pd.Series, macro: pd.Series, min_train: int, refit_every: int, k: int = MIDAS_LAGS) -> pd.DataFrame:
    s, lags = _midas_inputs(returns, macro, k)
    raw = s.to_numpy()

    def fit(start, x):
        mean, sd = lags[:start, 0].mean(), lags[:start, 0].std()
        return _midas_estimate(raw[:start] - raw[:start].mean(), (lags[:start] - mean) / sd, x)

    def predict(start, stop, x):
        mean, sd = lags[:start, 0].mean(), lags[:start, 0].std()
        tau, g = _midas_paths(_midas_unpack(x), raw[:stop] - raw[:start].mean(), (lags[:stop] - mean) / sd)
        return (tau * g)[start:]

    return _walk(s, min_train, refit_every, fit, predict)


def _walk(s: pd.Series, min_train: int, refit_every: int, fit, predict) -> pd.DataFrame:
    n = len(s)
    if n <= min_train + 10:
        raise ValueError(f"Série trop courte pour une prévision hors échantillon ({n} observations, apprentissage minimal {min_train}).")
    out, x, not_converged = np.empty(n - min_train), None, 0
    for start in range(min_train, n, refit_every):
        stop = min(start + refit_every, n)
        res = fit(start, x)
        x = res.x
        not_converged += not res.success
        out[start - min_train:stop - min_train] = predict(start, stop, x)
    frame = pd.DataFrame({"var": out / 1e4}, index=s.index[min_train:])
    frame.attrs["n_not_converged"] = not_converged
    return frame


def simulate_garch_midas(n: int, macro: pd.Series, m: float, theta: float, w: float, alpha: float, beta: float, k: int = MIDAS_LAGS,
                         seed: int = 0) -> pd.Series:
    """Rendements décimaux d'un GARCH-MIDAS connu (échelle pourcent). `macro` doit commencer au moins `k` observations avant 2005."""
    idx = pd.bdate_range("2005-01-03", periods=n)
    tau = np.exp(m + theta * (lag_matrix(macro, idx, k) @ beta_weights(k, w)))
    if not np.isfinite(tau).all():
        raise ValueError("Série macro trop courte pour couvrir la simulation.")
    z, g, out = np.random.default_rng(seed).standard_normal(n), 1.0, np.empty(n)
    for t in range(n):
        out[t] = sqrt(tau[t] * g) * z[t]
        g = 1 - alpha - beta + alpha * out[t] ** 2 / tau[t] + beta * g
    return pd.Series(out / 100, index=idx, name="r")


# ---------------------------------------------------------------- MS-GARCH
def _ms_unpack(x) -> dict:
    """Régime 0 calme, régime 1 agité : l'ordre des niveaux de variance est imposé par la forme (écart positif)."""
    pers = [0.9999 * _sig(x[2]), 0.9999 * _sig(x[3])]
    share = [_sig(x[4]), _sig(x[5])]
    level = [exp(min(x[0], 20.0)), exp(min(x[0] + exp(min(x[1], 4.0)), 20.0))]
    return {"omega": [level[k] * (1 - pers[k]) for k in (0, 1)], "alpha": [pers[k] * share[k] for k in (0, 1)],
            "beta": [pers[k] * (1 - share[k]) for k in (0, 1)], "stay": [_sig(x[6]), _sig(x[7])], "level": level}


def _ms_filter(p: dict, y: np.ndarray) -> tuple[float, np.ndarray, np.ndarray, np.ndarray]:
    """Log-vraisemblance opposée, variances des deux régimes et probabilité PRÉVUE du régime agité. Les trajectoires ont une date de plus que `y`."""
    h = [_recursion(p["omega"][k] + p["alpha"][k] * y * y, p["beta"][k], p["level"][k]) for k in (0, 1)]
    dens = [np.exp(-0.5 * y * y / h[k][:-1]) / np.sqrt(2 * pi * h[k][:-1]) for k in (0, 1)]
    p00, p11 = p["stay"]
    prob = (1 - p00) / (2 - p00 - p11)
    path, like = [prob], []
    for a, b in zip(dens[0].tolist(), dens[1].tolist(), strict=True):
        joint = prob * b
        total = (1 - prob) * a + joint
        if not total > 1e-300:                                          # rendement impossible sous les deux régimes : point rejeté
            return _BAD, h[0], h[1], np.array(path)
        like.append(total)
        post = joint / total
        prob = post * p11 + (1 - post) * (1 - p00)
        path.append(prob)
    return -float(np.sum(np.log(like))), h[0], h[1], np.array(path)


def _ms_estimate(y, start=None):
    if start is None:
        base = log(float(np.mean(y * y)))
        starts = [np.array([base - 0.7, 0.3, _logit(pc), _logit(0.95), _logit(0.06), _logit(0.1), 4.0, 3.0]) for pc in (0.9, 0.98)]
    else:
        starts = [start]
    best = min((_simplex(lambda x: _ms_filter(_ms_unpack(x), y)[0], x0, 1200) for x0 in starts), key=lambda r: r.fun)
    if best.fun >= _BAD:
        raise ValueError("MS-GARCH : l'estimation n'a pas trouvé de point admissible.")
    return best


def fit_ms_garch(returns: pd.Series) -> dict:
    s = _clean(returns, 2 * MINIMUM["variance"], "un GARCH à changement de régime")
    y = s.to_numpy() - float(s.mean())
    res = _ms_estimate(y)
    p = _ms_unpack(res.x)
    _, h0, h1, prob = _ms_filter(p, y)
    var = (1 - prob) * h0 + prob * h1
    return {"params": p, "nll": float(res.fun), "converged": bool(res.success), "n_obs": len(s), "scale": "percent",
            "prob_turbulent": pd.Series(prob[:-1], index=s.index), "variance": pd.Series(var[:-1] / 1e4, index=s.index)}


def ms_garch_forecasts(returns: pd.Series, min_train: int, refit_every: int) -> pd.DataFrame:
    s = _clean(returns, 2 * MINIMUM["variance"], "un GARCH à changement de régime")
    raw = s.to_numpy()

    def predict(start, stop, x):
        nll, h0, h1, prob = _ms_filter(_ms_unpack(x), raw[:stop] - raw[:start].mean())
        if nll >= _BAD:
            raise ValueError("MS-GARCH : le filtre a échoué hors échantillon.")
        return ((1 - prob) * h0 + prob * h1)[start:stop]

    return _walk(s, min_train, refit_every, lambda start, x: _ms_estimate(raw[:start] - raw[:start].mean(), x), predict)


def simulate_ms_garch(n: int, omega, alpha, beta, stay, seed: int = 0) -> tuple[pd.Series, np.ndarray]:
    """Rendements décimaux et régimes vrais d'un MS-GARCH de Haas (échelle pourcent)."""
    rng = np.random.default_rng(seed)
    h = [omega[k] / (1 - alpha[k] - beta[k]) for k in (0, 1)]
    z, u, state = rng.standard_normal(n), rng.random(n), 0
    out, states = np.empty(n), np.empty(n, dtype=int)
    for t in range(n):
        state = state if u[t] < stay[state] else 1 - state
        out[t], states[t] = sqrt(h[state]) * z[t], state
        h = [omega[k] + alpha[k] * out[t] ** 2 + beta[k] * h[k] for k in (0, 1)]
    return pd.Series(out / 100, index=pd.bdate_range("2005-01-03", periods=n), name="r"), states
