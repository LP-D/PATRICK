"""GARCH-M (Engle, Lilien et Robins 1987) : la volatilité conditionnelle entre dans l'équation de la moyenne, ce qui mesure une prime de risque.

    r_t = mu + lambda g(sigma_t^2) + eps_t,     eps_t = sigma_t z_t,
    sigma_t^2 = omega + (alpha + gamma 1[eps_{t-1} < 0]) eps_{t-1}^2 + beta sigma_{t-1}^2      (gamma = 0 sans asymétrie : GARCH ; sinon GJR),
    g = sigma_t (`vol`), sigma_t^2 (`var`) ou ln sigma_t^2 (`logvar`) ; z_t normale ou Student standardisée.

`arch` ne propose pas ce modèle : la vraisemblance est écrite ici et maximisée par SLSQP (scipy), sous les contraintes omega > 0, alpha >= 0,
alpha + gamma >= 0, beta >= 0, alpha + gamma/2 + beta < 1, nu > 2. La récurrence porte sur eps_t, le choc APRÈS la moyenne (qui dépend elle-même de
sigma_t) : elle est donc séquentielle. sigma_0^2 part de la même « moyenne arrière » qu'`arch` (moyenne pondérée 0,94^i des 75 premiers carrés),
si bien qu'avec lambda = 0 ce code et `arch` donnent le même GARCH (vérifié par les tests).

Conventions identiques à `variance_models` : rendements décimaux en entrée, calcul en POURCENT (omega en %^2), volatilité rendue en % annualisés,
erreurs-types robustes (sandwich de Bollerslev-Wooldridge, comme `arch`). Le modèle sans prime (lambda = 0) est réestimé avec le MÊME code :
le rapport de vraisemblance du test « lambda = 0 » compare deux nombres comparables. Paramètres estimés sur tout l'échantillon : lecture descriptive.
"""
from __future__ import annotations

import math
import warnings

import numpy as np
import pandas as pd

from patrick.core import compiled
from patrick.core.lazy import lazy_module
from patrick.econometrics.sample_size import MINIMUM, require
from patrick.exploration.studies import clean

stats = lazy_module("scipy.stats")
special = lazy_module("scipy.special")
optimize = lazy_module("scipy.optimize")

RISKS = ("vol", "var", "logvar")
DISTS = ("normal", "t")
MIN_OBS = MINIMUM["garch_m"]
BACKCAST_TAU = 75
BACKCAST_DECAY = 0.94
PERSISTENCE_MAX = 0.99999
ALPHA = 0.05
BIC_MARGIN = 2.0
LAMBDA_UNITS = {"vol": "per_pct_vol", "var": "per_pct2_var", "logvar": "pct_per_log_var"}


def _check(risk: str, dist: str) -> None:
    if risk not in RISKS:
        raise ValueError(f"terme de risque inconnu : {risk} (attendu : {', '.join(RISKS)})")
    if dist not in DISTS:
        raise ValueError(f"loi inconnue : {dist} (attendue : {', '.join(DISTS)})")


def backcast(resid: np.ndarray) -> float:
    """Variance de départ d'`arch` : moyenne des premiers carrés pondérée par 0,94^i (i = 0..74)."""
    tau = min(BACKCAST_TAU, len(resid))
    w = BACKCAST_DECAY ** np.arange(tau)
    w = w / w.sum()
    return float(np.sum(resid[:tau] ** 2 * w))


def _names(asym: bool, dist: str, with_lambda: bool) -> list[str]:
    return (["mu"] + (["lambda"] if with_lambda else []) + ["omega", "alpha[1]"] + (["gamma[1]"] if asym else []) + ["beta[1]"]
            + (["nu"] if dist == "t" else []))


def _split(theta: np.ndarray, asym: bool, dist: str, with_lambda: bool) -> tuple:
    it = iter(theta)
    mu = next(it)
    lam = next(it) if with_lambda else 0.0
    omega, alpha = next(it), next(it)
    gamma = next(it) if asym else 0.0
    beta = next(it)
    nu = next(it) if dist == "t" else None
    return mu, lam, omega, alpha, gamma, beta, nu


@compiled.loop
def _garch_m_path(r: np.ndarray, mu: float, lam: float, omega: float, alpha: float, gamma: float, beta: float, bc: float,
                  risk: int) -> tuple[np.ndarray, np.ndarray, bool]:
    """`risk` : 0 écart-type, 1 variance, 2 log de la variance. Le drapeau est faux si une variance n'est pas positive."""
    s2, eps = np.empty(len(r)), np.empty(len(r))
    h = omega + (alpha + 0.5 * gamma + beta) * bc
    prev = 0.0
    for t in range(len(r)):
        if t:
            h = omega + (alpha + (gamma if prev < 0.0 else 0.0)) * prev * prev + beta * h
        if not h > 0.0:
            return s2, eps, False
        g = math.sqrt(h) if risk == 0 else (h if risk == 1 else math.log(h))
        prev = r[t] - mu - lam * g
        s2[t], eps[t] = h, prev
    return s2, eps, True


def filter_garch_m(theta, r: np.ndarray, risk: str, asym: bool, dist: str, bc: float, with_lambda: bool = True) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Récurrence : renvoie (log-vraisemblances par observation, sigma_t^2, eps_t). sigma_t^2 ne dépend que du passé (variance filtrée)."""
    mu, lam, omega, alpha, gamma, beta, nu = _split(np.asarray(theta, dtype=float), asym, dist, with_lambda)
    s2, eps, ok = _garch_m_path(np.asarray(r, dtype=np.float64), float(mu), float(lam), float(omega), float(alpha), float(gamma), float(beta),
                                float(bc), {"vol": 0, "var": 1}.get(risk, 2))
    if not ok:
        raise FloatingPointError("variance conditionnelle non positive")
    if dist == "normal":
        ll = -0.5 * (np.log(2.0 * np.pi) + np.log(s2) + eps ** 2 / s2)
    else:
        c = special.gammaln((nu + 1.0) / 2.0) - special.gammaln(nu / 2.0) - 0.5 * np.log(np.pi * (nu - 2.0))
        ll = c - 0.5 * np.log(s2) - (nu + 1.0) / 2.0 * np.log1p(eps ** 2 / (s2 * (nu - 2.0)))
    return ll, s2, eps


def _bounds(r: np.ndarray, asym: bool, dist: str, with_lambda: bool) -> list[tuple[float, float]]:
    v = float(np.var(r))
    m = float(np.std(r)) * 10.0
    b = [(-m, m)] + ([(-50.0, 50.0)] if with_lambda else []) + [(1e-8 * v, 10.0 * v), (0.0, 1.0)]
    b += [(-1.0, 2.0)] if asym else []
    b += [(0.0, 1.0)]
    b += [(2.05, 500.0)] if dist == "t" else []
    return b


def _optimise(r: np.ndarray, start: np.ndarray, risk: str, asym: bool, dist: str, bc: float, with_lambda: bool) -> dict:
    names = _names(asym, dist, with_lambda)
    ia, ib = names.index("alpha[1]"), names.index("beta[1]")
    ig = names.index("gamma[1]") if asym else None
    n = len(r)

    def nll(theta):
        try:
            ll, _, _ = filter_garch_m(theta, r, risk, asym, dist, bc, with_lambda)
        except (FloatingPointError, ValueError, OverflowError):
            return 1e10
        s = float(np.sum(ll))
        return -s / n if np.isfinite(s) else 1e10

    cons = [{"type": "ineq", "fun": lambda th: PERSISTENCE_MAX - th[ia] - th[ib] - (0.5 * th[ig] if ig is not None else 0.0)}]
    if ig is not None:
        cons.append({"type": "ineq", "fun": lambda th: th[ia] + th[ig]})
    with warnings.catch_warnings(), np.errstate(all="ignore"):
        warnings.simplefilter("ignore")
        res = optimize.minimize(nll, start, method="SLSQP", bounds=_bounds(r, asym, dist, with_lambda), constraints=cons,
                                options={"maxiter": 500, "ftol": 1e-10})
    return {"theta": np.asarray(res.x, dtype=float), "nll": float(res.fun), "converged": bool(res.success) and float(res.fun) < 1e9,
            "message": str(res.message).strip()[:160], "names": names, "nit": int(getattr(res, "nit", 0))}


def _robust_se(theta: np.ndarray, r: np.ndarray, risk: str, asym: bool, dist: str, bc: float, with_lambda: bool) -> tuple[np.ndarray, np.ndarray]:
    """Erreurs-types classiques (inverse du hessien) et robustes (sandwich H^-1 J H^-1, J = somme des produits des scores par observation)."""
    from statsmodels.tools.numdiff import approx_fprime, approx_hess3

    def per_obs(th):
        return filter_garch_m(th, r, risk, asym, dist, bc, with_lambda)[0]

    nan = np.full(len(theta), np.nan)
    with warnings.catch_warnings(), np.errstate(all="ignore"):
        warnings.simplefilter("ignore")
        try:
            hess = approx_hess3(theta, lambda th: float(np.sum(per_obs(th))))
            scores = approx_fprime(theta, per_obs, centered=True)
            inv = np.linalg.inv(-hess)
        except (np.linalg.LinAlgError, FloatingPointError, ValueError):
            return nan, nan
    opg = scores.T @ scores
    robust = inv @ opg @ inv
    se = np.sqrt(np.where(np.diag(inv) > 0, np.diag(inv), np.nan))
    rse = np.sqrt(np.where(np.diag(robust) > 0, np.diag(robust), np.nan))
    return se, rse


def _params(names: list[str], theta: np.ndarray, rse: np.ndarray) -> dict:
    out = {}
    for k, v, s in zip(names, theta, rse, strict=True):
        ok = bool(np.isfinite(s) and s > 0)
        out[k] = {"value": float(v), "se": float(s) if ok else None, "p": float(2.0 * stats.norm.sf(abs(v / s))) if ok else None}
    return out


def _start(y: pd.Series, asym: bool, dist: str) -> np.ndarray:
    """Départ : GARCH (ou GJR) à moyenne constante estimé par `arch`, avec la même loi ; repli sur des valeurs usuelles s'il échoue."""
    from patrick.econometrics.variance_models import _fit_one

    try:
        res = _fit_one(y, "gjr" if asym else "garch", dist, "constant", None)
        p = res.params
        start = [p["mu"], p["omega"], p["alpha[1]"]] + ([p["gamma[1]"]] if asym else []) + [p["beta[1]"]] + ([p["nu"]] if dist == "t" else [])
        start = np.asarray(start, dtype=float)
    except Exception:  # noqa: BLE001 -- arch a échoué : départ de repli ci-dessous
        start = np.full(1, np.nan)
    if np.all(np.isfinite(start)):
        return start
    v = float(np.var(y))
    return np.asarray([float(np.mean(y)), 0.05 * v, 0.05] + ([0.05] if asym else []) + [0.90] + ([8.0] if dist == "t" else []), dtype=float)


def _fit_summary(fit: dict, y: np.ndarray, risk: str, asym: bool, dist: str, bc: float, with_lambda: bool) -> dict:
    theta = fit["theta"]
    ll_obs, s2, eps = filter_garch_m(theta, y, risk, asym, dist, bc, with_lambda)
    _, rse = _robust_se(theta, y, risk, asym, dist, bc, with_lambda)
    params = _params(fit["names"], theta, rse)
    ll = float(np.sum(ll_obs))
    k, n = len(theta), len(y)
    _, lam, _, alpha, gamma, beta, _ = _split(theta, asym, dist, with_lambda)
    pers = alpha + beta + gamma / 2.0
    return {"params": params, "loglik": ll, "aic": -2 * ll + 2 * k, "bic": -2 * ll + k * math.log(n), "k": k, "converged": fit["converged"],
            "message": fit["message"], "se_missing": any(p["se"] is None for p in params.values()), "persistence": pers,
            "half_life": float(math.log(0.5) / math.log(pers)) if 0.0 < pers < 1.0 else None, "s2": s2, "eps": eps, "lam": lam}


def fit_garch_m(x: pd.Series, risk: str = "vol", dist: str = "normal", *, asym: bool = False, periods_per_year: int = 252) -> dict:
    """Ajuste un GARCH-M (ou GJR-M si `asym`) sur `x` (rendements décimaux) et le compare au même modèle sans prime (lambda = 0) :
    test du rapport de vraisemblance de lambda = 0 (chi2 à 1 ddl), ΔBIC, prime de risque moyenne annualisée, volatilité conditionnelle et
    prime au fil du temps, diagnostics des résidus standardisés (mêmes tests que l'onglet Variance)."""
    _check(risk, dist)
    s = pd.Series(x).replace([np.inf, -np.inf], np.nan).dropna()
    require(len(s), MIN_OBS, "un GARCH-M")
    yser = s * 100.0
    y = yser.to_numpy(dtype=float)
    if float(np.std(y)) == 0.0:
        raise ValueError("Série constante : rien à estimer.")
    bc = backcast(y - y.mean())

    start0 = _start(yser, asym, dist)
    restricted = _fit_summary(_optimise(y, start0, risk, asym, dist, bc, with_lambda=False), y, risk, asym, dist, bc, with_lambda=False)
    rt = np.asarray([p["value"] for p in restricted["params"].values()])
    start1 = np.r_[rt[0], 0.0, rt[1:]]                       # lambda = 0 : point de départ où la vraisemblance vaut celle du modèle sans prime
    fit = _optimise(y, start1, risk, asym, dist, bc, with_lambda=True)
    full = _fit_summary(fit, y, risk, asym, dist, bc, with_lambda=True)
    if full["loglik"] < restricted["loglik"]:                 # l'optimiseur n'a pas amélioré le départ : on garde le départ (emboîtement respecté)
        fit = {**fit, "theta": start1}
        full = _fit_summary(fit, y, risk, asym, dist, bc, with_lambda=True)

    lr = max(0.0, 2.0 * (full["loglik"] - restricted["loglik"]))
    lr_p = float(stats.chi2.sf(lr, 1))
    lam = full["lam"]
    verdict = ("premium_positive" if lam > 0 else "premium_negative") if lr_p < ALPHA else "no_premium"
    g = {"vol": np.sqrt, "var": lambda v: v, "logvar": np.log}[risk](full["s2"])
    premium = lam * g                                          # % par période
    scale = math.sqrt(periods_per_year)
    z = full["eps"] / np.sqrt(full["s2"])
    from patrick.econometrics.variance_models import _diagnostics

    out = {"risk": risk, "dist": dist, "asym": asym, "model": "gjr_m" if asym else "garch_m", "n_obs": len(y), "periods_per_year": periods_per_year,
           "scale": "percent", "lambda_unit": LAMBDA_UNITS[risk],
           "params": full["params"], "loglik": full["loglik"], "aic": full["aic"], "bic": full["bic"], "k": full["k"],
           "converged": full["converged"], "message": full["message"], "se_missing": full["se_missing"],
           "persistence": full["persistence"], "half_life": full["half_life"],
           "restricted": {k: restricted[k] for k in ("params", "loglik", "aic", "bic", "k", "converged", "persistence")},
           "lr_lambda0": {"stat": lr, "p": lr_p, "df": 1}, "delta_bic": full["bic"] - restricted["bic"], "bic_margin": BIC_MARGIN,
           "verdict": verdict, "lambda": lam,
           "premium_mean_annual": float(np.mean(premium) * periods_per_year), "premium_sd_annual": float(np.std(premium) * periods_per_year),
           "conditional_vol": {"dates": [d.strftime("%Y-%m-%d") for d in yser.index], "values": np.sqrt(full["s2"]) * scale, "unit": "pct_annualized"},
           "premium": {"values": premium * periods_per_year, "unit": "pct_annualized"},
           "diagnostics": _diagnostics(z, False), "method": "slsqp_exact_likelihood"}
    return clean(out)
