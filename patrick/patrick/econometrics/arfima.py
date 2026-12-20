"""ARFIMA(p, d, q) par maximum de vraisemblance EXACT (gaussien) : pas l'estimateur GPH ni le Whittle local, qui n'estiment que d, ni la
vraisemblance conditionnelle (somme des carrés tronquée), qui coupe la mémoire longue.

Modèle : phi(L) (1 - L)^d (x_t - mu) = theta(L) eps_t, eps_t ~ N(0, sigma^2), -0,5 < d < 0,5 (stationnaire et inversible).

Méthode (Sowell 1992 pour le principe ; calcul « par découpage » de Doornik et Ooms 2003) :
1. autocovariances exactes du bruit fractionnaire : gamma_FI(0) = Gamma(1 - 2d) / Gamma(1 - d)^2, gamma_FI(k) = gamma_FI(k - 1) (k - 1 + d) / (k - d) ;
2. autocovariances de la partie ARMA (`statsmodels.arma_acovf`), puis convolution des deux suites : gamma_x(h) = sum_l gamma_ARMA(l) gamma_FI(h - l).
   La partie MA est finie (aucune troncature) ; la partie AR décroît géométriquement et est tronquée quand elle passe sous 1e-15 de sa valeur en 0 ;
3. vraisemblance exacte de x ~ N(mu 1, sigma^2 Gamma) par l'algorithme de Durbin-Levinson (innovations e_t et variances v_t, O(n^2), aucune matrice n x n) ;
   mu (moindres carrés généralisés) et sigma^2 sont « profilés » : la vraisemblance n'est optimisée que sur (d, AR, MA).

La stationnarité de la partie AR et l'inversibilité de la partie MA sont imposées par la reparamétrisation de Monahan (1984) en autocorrélations
partielles. Les erreurs-types viennent du hessien numérique de la vraisemblance profilée (égal au bloc correspondant de l'information complète).
Le modèle ARMA(p, 0, q) (d = 0) est estimé avec le MÊME code : le rapport de vraisemblance du test « d = 0 » compare deux nombres comparables.
Coût : O(n^2) par évaluation (~ 35 ms à n = 2 500) ; au-delà de `MAX_N` observations, on garde les `MAX_N` plus récentes et on le dit.
"""
from __future__ import annotations

import math
import warnings

import numpy as np
import pandas as pd

from patrick.core.lazy import lazy_module
from patrick.exploration.studies import clean

stats = lazy_module("scipy.stats")
special = lazy_module("scipy.special")
optimize = lazy_module("scipy.optimize")

MIN_OBS = 200
MAX_N = 4000
MAX_ORDER = 2
D_BOUND = 0.49
PACF_MAX = 0.98            # |autocorrélation partielle| < 0,98 : racines AR et MA à distance de 1 (troncature bornée, optimiseur stable)
TRUNC_TOL = 1e-15
MAX_TRUNC = 4000
ACF_LAGS = 100
ALPHA = 0.05
BIC_MARGIN = 2.0


# ---------------------------------------------------------------- autocovariances
def fi_acvf(d: float, n: int) -> np.ndarray:
    """Autocovariances 0..n-1 du bruit fractionnaire (1 - L)^(-d) eps_t, variance d'innovation 1 (formule exacte, Hosking 1981)."""
    if not -0.5 < d < 0.5:
        raise ValueError("d doit être dans ]-0,5 ; 0,5[ (stationnarité et inversibilité).")
    g = np.empty(n)
    g[0] = math.exp(special.gammaln(1.0 - 2.0 * d) - 2.0 * special.gammaln(1.0 - d))
    if n > 1:
        k = np.arange(1, n, dtype=float)
        g[1:] = g[0] * np.cumprod((k - 1.0 + d) / (k - d))
    return g


def _truncation(ar: np.ndarray, q: int) -> int:
    """Nombre de retards au-delà duquel l'autocovariance de la partie ARMA est négligeable (< 1e-15 relatif)."""
    if len(ar) == 0:
        return q                                               # MA pur : autocovariances nulles au-delà de q, rien n'est tronqué
    roots = np.roots(np.r_[1.0, -np.asarray(ar, dtype=float)][::-1])
    if roots.size == 0:                                        # AR tout à zéro (point de départ de l'optimiseur) : MA pur
        return q + 1
    rho = float(np.max(1.0 / np.abs(roots)))
    if rho <= 0.0:
        return q + 1
    return int(min(MAX_TRUNC, math.ceil(math.log(TRUNC_TOL) / math.log(rho)) + q + 1))


def arfima_acvf(d: float, ar=(), ma=(), n: int = 100) -> np.ndarray:
    """Autocovariances 0..n-1 d'un ARFIMA(p, d, q) de variance d'innovation 1. `ar` : phi_i de x_t = sum phi_i x_{t-i} + ... ; `ma` : theta_j."""
    from statsmodels.tsa.arima_process import arma_acovf

    ar, ma = np.asarray(ar, dtype=float), np.asarray(ma, dtype=float)
    if len(ar) == 0 and len(ma) == 0:
        return fi_acvf(d, n)
    big = _truncation(ar, len(ma))
    gu = np.asarray(arma_acovf(np.r_[1.0, -ar], np.r_[1.0, ma], nobs=big + 1), dtype=float)
    if d == 0.0:
        out = np.zeros(n)
        out[:min(n, big + 1)] = gu[:n]
        return out
    gfi = fi_acvf(d, n + big)
    a = np.r_[gfi[big:0:-1], gfi]                              # gamma_FI aux retards -big .. n+big-1
    b = np.r_[gu[big:0:-1], gu]                                # gamma_ARMA aux retards -big .. big
    if big > 200:
        from scipy.signal import fftconvolve

        return np.asarray(fftconvolve(a, b, mode="valid"), dtype=float)[:n]
    return np.convolve(a, b, mode="valid")[:n]


# ---------------------------------------------------------------- vraisemblance exacte
def durbin_levinson(gamma: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Innovations e_t = y_t - E[y_t | y_{t-1}, ..., y_1] et leurs variances relatives v_t, pour un processus gaussien stationnaire centré
    d'autocovariances `gamma`. `y` : (n,) ou (n, m) (plusieurs séries traitées par le même filtre). Exact : log det Gamma = sum log v_t,
    y' Gamma^-1 y = sum e_t^2 / v_t."""
    gamma = np.asarray(gamma, dtype=float)
    y2 = np.asarray(y, dtype=float)
    flat = y2.ndim == 1
    if flat:
        y2 = y2[:, None]
    n = len(gamma)
    e = np.empty_like(y2)
    v = np.empty(n)
    phi = np.zeros(n)
    var = gamma[0]
    e[0], v[0] = y2[0], var
    for t in range(1, n):
        if t == 1:
            k = gamma[1] / var
        else:
            k = (gamma[t] - phi[:t - 1] @ gamma[t - 1:0:-1]) / var
            phi[:t - 1] = phi[:t - 1] - k * phi[t - 2::-1]
        phi[t - 1] = k
        var *= (1.0 - k * k)
        if var <= 0.0:
            raise ValueError("matrice d'autocovariance non définie positive")
        v[t] = var
        e[t] = y2[t] - phi[:t] @ y2[t - 1::-1]
    return (e[:, 0] if flat else e), v


def profile_loglik(x: np.ndarray, d: float, ar=(), ma=()) -> dict:
    """Log-vraisemblance gaussienne exacte de x pour (d, ar, ma) donnés, mu (MCG) et sigma^2 profilés. Renvoie aussi les innovations standardisées."""
    x = np.asarray(x, dtype=float)
    n = len(x)
    gamma = arfima_acvf(d, ar, ma, n)
    e, v = durbin_levinson(gamma, np.column_stack([x, np.ones(n)]))
    w = 1.0 / v
    s11 = float(np.sum(e[:, 1] ** 2 * w))
    mu = float(np.sum(e[:, 0] * e[:, 1] * w) / s11)
    innov = e[:, 0] - mu * e[:, 1]                             # innovations de x - mu (Durbin-Levinson est linéaire)
    sigma2 = float(np.sum(innov ** 2 * w) / n)
    ll = -0.5 * (n * math.log(2.0 * math.pi * sigma2) + float(np.sum(np.log(v))) + n)
    return {"loglik": ll, "mu": mu, "sigma2": sigma2, "mu_var": sigma2 / s11, "z": innov / np.sqrt(sigma2 * v), "gamma": gamma}


# ---------------------------------------------------------------- paramétrisation
def _pacf_to_poly(r: np.ndarray) -> np.ndarray:
    """Autocorrélations partielles (|r_k| < 1) -> coefficients phi d'un AR stationnaire (récurrence de Durbin-Levinson, Monahan 1984)."""
    phi = np.zeros(0)
    for rk in r:
        phi = np.r_[phi - rk * phi[::-1], rk]
    return phi


def _poly_to_pacf(phi: np.ndarray) -> np.ndarray:
    """Inverse de `_pacf_to_poly` (récurrence descendante) ; lève ValueError hors de la région stationnaire."""
    phi = np.asarray(phi, dtype=float).copy()
    r = np.zeros(len(phi))
    for k in range(len(phi) - 1, -1, -1):
        rk = phi[k]
        if abs(rk) >= 1.0:
            raise ValueError("hors de la région stationnaire")
        r[k] = rk
        if k:
            phi = (phi[:k] + rk * phi[:k][::-1]) / (1.0 - rk * rk)
    return r


def _unpack(u: np.ndarray, p: int, q: int) -> tuple[np.ndarray, np.ndarray]:
    ar = _pacf_to_poly(PACF_MAX * np.tanh(u[:p]))
    ma = -_pacf_to_poly(PACF_MAX * np.tanh(u[p:p + q]))
    return ar, ma


def _pack(ar, ma) -> np.ndarray:
    def inv(r):
        return np.arctanh(np.clip(np.asarray(r) / PACF_MAX, -0.999999, 0.999999))
    return np.r_[inv(_poly_to_pacf(ar)), inv(_poly_to_pacf(-np.asarray(ma, dtype=float)))]


# ---------------------------------------------------------------- estimation
def _fit(x: np.ndarray, p: int, q: int, *, estimate_d: bool, starts: list[np.ndarray]) -> dict:
    """Maximise la vraisemblance profilée sur (d si `estimate_d`, AR, MA). `starts` : points de départ (d en tête si estimé, puis u AR et MA)."""
    n = len(x)

    def nll(theta: np.ndarray) -> float:
        d = float(theta[0]) if estimate_d else 0.0
        ar, ma = _unpack(theta[1:] if estimate_d else theta, p, q)
        try:
            return -profile_loglik(x, d, ar, ma)["loglik"] / n
        except (ValueError, FloatingPointError, np.linalg.LinAlgError):
            return 1e10

    k = (1 if estimate_d else 0) + p + q
    if k == 0:
        return {"theta": np.zeros(0), "nll": nll(np.zeros(0)), "converged": True, "message": "", "nfev": 1}
    if k == 1 and estimate_d:                                   # d seul : recherche bornée en une dimension (Brent), un seul départ suffit
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            res = optimize.minimize_scalar(lambda dd: nll(np.array([dd])), bounds=(-D_BOUND, D_BOUND), method="bounded", options={"xatol": 1e-6})
        return {"theta": np.array([float(res.x)]), "nll": float(res.fun), "converged": bool(res.success),
                "message": str(getattr(res, "message", "")), "nfev": int(res.nfev)}
    best = None
    bounds = ([(-D_BOUND, D_BOUND)] if estimate_d else []) + [(-6.0, 6.0)] * (p + q)
    for s in starts:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            res = optimize.minimize(nll, np.asarray(s, dtype=float), method="L-BFGS-B", bounds=bounds,
                                    options={"maxiter": 300, "ftol": 1e-12, "gtol": 1e-7})
        cand = {"theta": np.asarray(res.x, dtype=float), "nll": float(res.fun), "converged": bool(res.success),
                "message": str(res.message), "nfev": int(res.nfev)}
        if best is None or cand["nll"] < best["nll"]:
            best = cand
    return best


def _hessian_se(x: np.ndarray, d: float | None, ar: np.ndarray, ma: np.ndarray) -> tuple[np.ndarray, bool]:
    """Erreurs-types de (d, AR, MA) dans leur paramétrisation naturelle : inverse du hessien numérique de la log-vraisemblance profilée."""
    from statsmodels.tools.numdiff import approx_hess3

    p = len(ar)
    nat = np.r_[[d] if d is not None else [], ar, ma]

    def ll(theta):
        dd = float(theta[0]) if d is not None else 0.0
        rest = theta[1:] if d is not None else theta
        try:
            return profile_loglik(x, dd, rest[:p], rest[p:])["loglik"]
        except (ValueError, FloatingPointError, np.linalg.LinAlgError):
            return np.nan

    if len(nat) == 0:
        return np.zeros(0), True
    with warnings.catch_warnings(), np.errstate(all="ignore"):
        warnings.simplefilter("ignore")
        hess = approx_hess3(nat, ll)
    try:
        cov = np.linalg.inv(-hess)
        se = np.sqrt(np.diag(cov))
        ok = bool(np.all(np.isfinite(se)) and np.all(np.diag(cov) > 0))
    except np.linalg.LinAlgError:
        se, ok = np.full(len(nat), np.nan), False
    return np.where(np.isfinite(se), se, np.nan), ok


def _param(value: float, se: float | None) -> dict:
    if se is None or not np.isfinite(se) or se <= 0:
        return {"value": float(value), "se": None, "p": None}
    return {"value": float(value), "se": float(se), "p": float(2.0 * stats.norm.sf(abs(value / se)))}


def _summary(x: np.ndarray, p: int, q: int, fit: dict, estimate_d: bool, *, with_se: bool = True) -> dict:
    theta = fit["theta"]
    d = float(theta[0]) if estimate_d else 0.0
    ar, ma = _unpack(theta[1:] if estimate_d else theta, p, q)
    prof = profile_loglik(x, d, ar, ma)
    if with_se:
        se, se_ok = _hessian_se(x, d if estimate_d else None, ar, ma)
    else:                                                       # ARMA emboîté : seule sa vraisemblance sert (test et ΔBIC)
        se, se_ok = np.full(len(theta), np.nan), False
    params = {}
    i = 0
    if estimate_d:
        params["d"] = _param(d, se[0])
        i = 1
    for j, a in enumerate(ar, start=1):
        params[f"ar.L{j}"] = _param(a, se[i])
        i += 1
    for j, m in enumerate(ma, start=1):
        params[f"ma.L{j}"] = _param(m, se[i])
        i += 1
    params["mean"] = _param(prof["mu"], math.sqrt(prof["mu_var"]) if prof["mu_var"] > 0 else None)
    params["sigma2"] = {"value": prof["sigma2"], "se": None, "p": None}
    n = len(x)
    k = len(theta) + 2                                          # + moyenne et variance d'innovation
    ll = prof["loglik"]
    return {"d": d, "ar": ar, "ma": ma, "params": params, "loglik": ll, "aic": -2 * ll + 2 * k, "bic": -2 * ll + k * math.log(n), "k": k,
            "converged": bool(fit["converged"]), "message": fit["message"].strip()[:160], "se_ok": se_ok, "nfev": fit["nfev"],
            "z": prof["z"], "gamma": prof["gamma"], "sigma2": prof["sigma2"], "d_at_bound": bool(estimate_d and abs(d) > D_BOUND - 0.005)}


def _statsmodels_start(y: np.ndarray, p: int, q: int) -> np.ndarray | None:
    """Point de départ de l'ARMA emboîté : l'estimation exacte de `statsmodels` (même vraisemblance à d = 0, optimiseur rapide et ses propres
    départs). Le code d'ici repart de ce point et calcule lui-même la vraisemblance comparée à l'ARFIMA. None si p = q = 0 ou en cas d'échec."""
    if p + q == 0:
        return None
    from statsmodels.tsa.arima.model import ARIMA

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            res = ARIMA(y, order=(p, 0, q), trend="c").fit()
        params = np.asarray(res.params, dtype=float)
        ar, ma = params[1:1 + p], params[1 + p:1 + p + q]
        start = _pack(ar, ma)
    except (ValueError, np.linalg.LinAlgError):
        return None
    return start if np.all(np.isfinite(start)) else None


def _sample_acf(x: np.ndarray, nlags: int) -> np.ndarray:
    c = x - x.mean()
    denom = float(np.dot(c, c))
    return np.array([float(np.dot(c[:-k], c[k:]) / denom) for k in range(1, nlags + 1)])


def fit_arfima(x: pd.Series, p: int = 0, q: int = 0, *, max_n: int = MAX_N, d_start: float | None = None) -> dict:
    """ARFIMA(p, d, q) par maximum de vraisemblance exact, comparé à l'ARMA(p, 0, q) estimé par le même code (test du rapport de vraisemblance
    de d = 0 et ΔBIC). `d_start` : point de départ de d (par exemple l'estimation GPH) ; un second départ part de l'ARMA ajusté, ce qui garantit
    que la vraisemblance de l'ARFIMA n'est jamais inférieure à celle de l'ARMA emboîté. Les paramètres sont estimés sur tout l'échantillon :
    lecture descriptive."""
    if not (0 <= p <= MAX_ORDER and 0 <= q <= MAX_ORDER):
        raise ValueError(f"p et q doivent être entre 0 et {MAX_ORDER}.")
    s = pd.Series(x).replace([np.inf, -np.inf], np.nan).dropna()
    n_total = len(s)
    if n_total < MIN_OBS:
        raise ValueError(f"Pas assez d'observations pour un ARFIMA exact (minimum {MIN_OBS}, reçu {n_total}).")
    if float(s.std(ddof=1)) == 0.0:
        raise ValueError("Série constante : rien à estimer.")
    s = s.iloc[-max_n:]
    v = s.to_numpy(dtype=float)
    scale = float(v.std(ddof=1))
    y = (v - v.mean()) / scale                                  # même vraisemblance à une constante près ; optimiseur mieux conditionné

    zero = np.zeros(p + q)
    sm = _statsmodels_start(y, p, q)
    arma = _summary(y, p, q, _fit(y, p, q, estimate_d=False, starts=[zero] if sm is None else [sm]), estimate_d=False, with_se=False)
    d0 = float(np.clip(d_start if d_start is not None and np.isfinite(d_start) else 0.2, -0.4, 0.4))
    starts = [np.r_[d0, zero], np.r_[0.0, _pack(arma["ar"], arma["ma"])]]
    full = _summary(y, p, q, _fit(y, p, q, estimate_d=True, starts=starts), estimate_d=True)

    lr = max(0.0, 2.0 * (full["loglik"] - arma["loglik"]))
    lr_p = float(stats.chi2.sf(lr, 1))
    d_par = full["params"]["d"]
    if lr_p < ALPHA and full["d"] > 0:
        verdict = "long_memory"
    elif lr_p < ALPHA and full["d"] < 0:
        verdict = "anti_persistent"
    else:
        verdict = "short_memory"

    # remise à l'échelle de la série : moyenne, variance d'innovation (les paramètres d, AR, MA sont sans unité)
    log_scale = math.log(scale)
    for m in (full, arma):
        mean = m["params"]["mean"]
        m["params"]["mean"] = _param(float(v.mean() + scale * mean["value"]), None if mean["se"] is None else mean["se"] * scale)  # p : moyenne = 0
        m["params"]["sigma2"]["value"] = m["sigma2"] * scale ** 2
        m["loglik"] -= len(y) * log_scale                          # vraisemblance de la série d'origine (jacobien du changement d'échelle)
        m["aic"] = -2 * m["loglik"] + 2 * m["k"]
        m["bic"] = -2 * m["loglik"] + m["k"] * math.log(len(y))

    nlags = int(min(ACF_LAGS, len(y) // 4))
    from patrick.econometrics.mean_models import _diagnostics

    diag = _diagnostics(np.asarray(full["z"], dtype=float), p + q)
    out = {"p": p, "q": q, "n_obs": len(y), "n_total": n_total, "truncated": n_total > len(y), "max_n": max_n,
           "start": s.index[0].strftime("%Y-%m-%d") if hasattr(s.index[0], "strftime") else str(s.index[0]),
           "end": s.index[-1].strftime("%Y-%m-%d") if hasattr(s.index[-1], "strftime") else str(s.index[-1]),
           "params": full["params"], "loglik": full["loglik"], "aic": full["aic"], "bic": full["bic"], "k": full["k"],
           "converged": full["converged"], "message": full["message"], "se_ok": full["se_ok"], "d_at_bound": full["d_at_bound"],
           "arma": {"params": arma["params"], "loglik": arma["loglik"], "aic": arma["aic"], "bic": arma["bic"], "k": arma["k"],
                    "converged": arma["converged"]},
           "lr_d0": {"stat": lr, "p": lr_p, "df": 1}, "delta_bic": full["bic"] - arma["bic"], "bic_margin": BIC_MARGIN,
           "verdict": verdict, "d": d_par["value"], "d_se": d_par["se"],
           "acf": {"lags": list(range(1, nlags + 1)), "sample": _sample_acf(y, nlags),
                   "arfima": full["gamma"][1:nlags + 1] / full["gamma"][0], "arma": arma["gamma"][1:nlags + 1] / arma["gamma"][0]},
           "diagnostics": diag, "method": "exact_gaussian_durbin_levinson"}
    return clean(out)
