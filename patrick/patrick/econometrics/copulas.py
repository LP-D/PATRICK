"""Dépendance extrême de deux séries : copules gaussienne, de Student et de Clayton (QT48 des 300 idées).

Une copule décrit le lien entre deux séries une fois retirée la forme de chacune. On remplace donc chaque valeur par son rang divisé par
n + 1 (pseudo-observations de Genest, Ghoudi et Rivest 1995), puis on ajuste chaque copule par maximum de vraisemblance.

Dépendance de queue λ : limite, quand le seuil devient extrême, de la probabilité que B soit dans sa queue sachant que A y est.
- gaussienne (|ρ| < 1) : λ = 0, quel que soit ρ. Les krachs communs y deviennent de plus en plus rares ;
- Student (ρ, ν) : λ = 2 t_{ν+1}( -racine((ν+1)(1-ρ)/(1+ρ)) ), la même en baisse et en hausse ;
- Clayton (θ > 0) : λ = 2^(-1/θ) en baisse, 0 en hausse ; ne sait décrire qu'un lien positif.

Descriptif : ajusté sur tout l'échantillon, et la vraisemblance suppose des dates indépendantes. Des rendements bruts ont une volatilité
groupée : les krachs communs se suivent, les écarts-types annoncés sont donc trop étroits (mesuré dans `test_copulas.py`).
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from patrick.core.lazy import lazy_module
from patrick.econometrics.sample_size import MINIMUM, require

optimize = lazy_module("scipy.optimize")
special = lazy_module("scipy.special")
stats = lazy_module("scipy.stats")

FAMILIES = ("gaussian", "student", "clayton")
NU_MIN, NU_MAX = 2.05, 100.0            # au-delà de 100 degrés de liberté, la Student ne se distingue plus de la gaussienne
RHO_MAX = 0.999
THETA_MIN, THETA_MAX = 1e-4, 50.0
BIC_MARGIN = 2.0
TAIL_CHECK_Q = 0.05


def pseudo_observations(x: np.ndarray) -> np.ndarray:
    """Rangs moyens / (n + 1), dans ]0, 1[."""
    return stats.rankdata(x) / (len(x) + 1.0)


def gaussian_loglik(u: np.ndarray, v: np.ndarray, rho: float) -> float:
    a, b = special.ndtri(u), special.ndtri(v)
    s = 1.0 - rho * rho
    return float(np.sum(-0.5 * math.log(s) - (rho * rho * (a * a + b * b) - 2.0 * rho * a * b) / (2.0 * s)))


def student_loglik(u: np.ndarray, v: np.ndarray, rho: float, nu: float) -> float:
    a, b = special.stdtrit(nu, u), special.stdtrit(nu, v)
    s = 1.0 - rho * rho
    const = special.gammaln((nu + 2) / 2) + special.gammaln(nu / 2) - 2 * special.gammaln((nu + 1) / 2) - 0.5 * math.log(s)
    joint = -(nu + 2) / 2 * np.log1p((a * a + b * b - 2 * rho * a * b) / (nu * s))
    return float(np.sum(const + joint + (nu + 1) / 2 * (np.log1p(a * a / nu) + np.log1p(b * b / nu))))


def clayton_loglik(u: np.ndarray, v: np.ndarray, theta: float) -> float:
    lu, lv = np.log(u), np.log(v)
    # log(u^-θ + v^-θ - 1), sans dépassement quand θ est grand
    big = np.maximum(-theta * lu, -theta * lv)
    inner = big + np.log(np.exp(-theta * lu - big) + np.exp(-theta * lv - big) - np.exp(-big))
    return float(np.sum(math.log1p(theta) - (theta + 1) * (lu + lv) - (2 + 1 / theta) * inner))


def student_tail(rho: float, nu: float) -> float:
    return float(2.0 * special.stdtr(nu + 1, -math.sqrt((nu + 1) * (1 - rho) / (1 + rho))))


def clayton_tail(theta: float) -> float:
    return float(2.0 ** (-1.0 / theta))


def _fit_gaussian(u, v, tau: float) -> dict:
    res = optimize.minimize_scalar(lambda r: -gaussian_loglik(u, v, r), bounds=(-RHO_MAX, RHO_MAX), method="bounded", options={"xatol": 1e-6})
    return {"params": {"rho": float(res.x)}, "loglik": -float(res.fun), "k": 1, "lower_tail": 0.0, "upper_tail": 0.0, "converged": bool(res.success)}


def _fit_student(u, v, tau: float) -> dict:
    """ρ et 1/ν : cette échelle rend la gaussienne (1/ν = 0) voisine et la vraisemblance plus régulière que ν lui-même."""
    start = float(np.clip(math.sin(math.pi * tau / 2), -0.95, 0.95))
    bounds = [(-RHO_MAX, RHO_MAX), (1 / NU_MAX, 1 / NU_MIN)]
    n = len(u)
    best = min((optimize.minimize(lambda p: -student_loglik(u, v, p[0], 1 / p[1]) / n, [start, inv], method="L-BFGS-B", bounds=bounds)
                for inv in (0.05, 0.25)), key=lambda r: r.fun)
    rho, nu = float(best.x[0]), float(1 / best.x[1])
    lam = student_tail(rho, nu)
    return {"params": {"rho": rho, "nu": nu}, "loglik": -float(best.fun) * n, "k": 2, "lower_tail": lam, "upper_tail": lam,
            "converged": bool(best.success), "nu_at_bound": bool(nu > NU_MAX * 0.99)}


def _fit_clayton(u, v, tau: float) -> dict:
    if tau <= 0:
        return {"params": {}, "loglik": None, "k": 1, "lower_tail": None, "upper_tail": None, "converged": False, "not_applicable": "negative_link"}
    res = optimize.minimize_scalar(lambda t: -clayton_loglik(u, v, math.exp(t)), bounds=(math.log(THETA_MIN), math.log(THETA_MAX)),
                                   method="bounded", options={"xatol": 1e-6})
    theta = float(math.exp(res.x))
    return {"params": {"theta": theta}, "loglik": -float(res.fun), "k": 1, "lower_tail": clayton_tail(theta), "upper_tail": 0.0,
            "converged": bool(res.success)}


_FITS = {"gaussian": _fit_gaussian, "student": _fit_student, "clayton": _fit_clayton}


def _joint_tail_model(family: str, params: dict, q: float) -> float:
    """P(B sous son quantile q | A sous le sien) dans la copule ajustée, à comparer à la fréquence observée au même seuil. Pour les deux copules
    elliptiques : moyenne de la loi conditionnelle de B sur les rangs de A entre 0 et q (Gauss-Legendre)."""
    if family == "clayton":
        theta = params["theta"]
        return float((2 * q ** -theta - 1) ** (-1 / theta) / q)
    rho = params["rho"]
    nodes, weights = np.polynomial.legendre.leggauss(64)
    u = q * (nodes + 1) / 2
    if family == "gaussian":
        cond = special.ndtr((special.ndtri(q) - rho * special.ndtri(u)) / math.sqrt(1 - rho * rho))
    else:
        nu, x = params["nu"], special.stdtrit(params["nu"], u)
        cond = special.stdtr(nu + 1, (special.stdtrit(nu, q) - rho * x) / np.sqrt((nu + x * x) * (1 - rho * rho) / (nu + 1)))
    return float(np.sum(weights * cond) / 2)


def tail_copulas(returns: pd.DataFrame, a: str, b: str) -> dict:
    """Ajuste les trois copules au couple, les classe au BIC et donne la dépendance de queue de chacune.

    `verdict` : `student`, `clayton` ou `gaussian` si la copule est meilleure que la gaussienne d'au moins `BIC_MARGIN`, sinon `gaussian` ;
    `no_link` quand même la gaussienne ne bat pas l'indépendance."""
    if a == b:
        raise ValueError("Choisis deux actifs différents.")
    d = returns[[a, b]].replace([np.inf, -np.inf], np.nan).dropna()
    n = len(d)
    require(n, MINIMUM["copulas"], "des copules")
    x, y = d[a].to_numpy(dtype=float), d[b].to_numpy(dtype=float)
    if np.ptp(x) == 0 or np.ptp(y) == 0:
        raise ValueError("Une des deux séries est constante : pas de dépendance à mesurer.")
    u, v = pseudo_observations(x), pseudo_observations(y)
    tau = float(stats.kendalltau(x, y).statistic)
    rows = []
    for family in FAMILIES:
        fit = _FITS[family](u, v, tau)
        fit["family"] = family
        fit["bic"] = None if fit["loglik"] is None else fit["k"] * math.log(n) - 2 * fit["loglik"]
        fit["joint_tail"] = None if fit["loglik"] is None else _joint_tail_model(family, fit["params"], TAIL_CHECK_Q)
        rows.append(fit)
    rows.sort(key=lambda r: (r["bic"] is None, r["bic"] or 0.0))
    by = {r["family"]: r for r in rows}
    best = rows[0]
    if best["bic"] > -BIC_MARGIN:                              # l'indépendance a une vraisemblance nulle et aucun paramètre : BIC = 0
        verdict = "no_link"
    else:
        verdict = best["family"] if best["bic"] < by["gaussian"]["bic"] - BIC_MARGIN else "gaussian"
    low, high = (u <= TAIL_CHECK_Q), (u >= 1 - TAIL_CHECK_Q)
    from patrick.exploration.studies import clean

    return clean({"a": a, "b": b, "n_obs": n, "kendall_tau": tau, "rows": rows, "verdict": verdict, "chosen": by.get(verdict), "q": TAIL_CHECK_Q,
                  "observed_lower": float((v[low] <= TAIL_CHECK_Q).mean()) if low.any() else None, "observed_lower_n": int(low.sum()),
                  "observed_upper": float((v[high] >= 1 - TAIL_CHECK_Q).mean()) if high.any() else None})
