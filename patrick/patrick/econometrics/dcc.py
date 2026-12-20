"""DCC-GARCH (Engle 2002) : corrélations conditionnelles dynamiques entre plusieurs séries de rendements, estimé en deux étapes.

1. Chaque série reçoit un GARCH(1,1) (ou GJR) univarié à moyenne constante (`arch`, via `variance_models`) : résidus standardisés z_i,t = eps_i,t / sigma_i,t.
2. Corrélations : Q_t = (1 - a - b) Qbar + a z_{t-1} z_{t-1}' + b Q_{t-1}, Q_0 = Qbar = (1/T) sum z_t z_t' (« ciblage de la corrélation »),
   R_t = diag(Q_t)^{-1/2} Q_t diag(Q_t)^{-1/2}. (a, b) maximisent la partie « corrélation » de la vraisemblance gaussienne,
   -1/2 sum_t [ln det R_t + z_t' R_t^{-1} z_t - z_t' z_t], sous a, b >= 0 et a + b < 1.
   `arch` ne fournit pas ce modèle : la récurrence (linéaire en Q_t, calculée d'un bloc par un filtre récursif) et la vraisemblance sont écrites ici.

Lecture : a mesure la réaction des corrélations aux chocs du jour, a + b leur persistance (demi-vie ln 0,5 / ln(a + b)). Le modèle à corrélation
CONSTANTE (CCC, Bollerslev 1990) correspond à a = b = 0 ; la comparaison se fait au BIC (le test du rapport de vraisemblance est non standard :
sous a = 0, b n'est pas identifié). Les erreurs-types de (a, b) sont robustes mais conditionnelles à la première étape : elles ignorent
l'incertitude des GARCH univariés et sont donc un peu trop petites. Les corrélations R_t sont FILTRÉES (R_t ne dépend que des chocs
jusqu'à t-1), avec des paramètres estimés sur tout l'échantillon : lecture descriptive, pas une prévision.
"""
from __future__ import annotations

import math
import warnings

import numpy as np
import pandas as pd

from patrick.core.lazy import lazy_module
from patrick.exploration.studies import clean

stats = lazy_module("scipy.stats")
optimize = lazy_module("scipy.optimize")
signal = lazy_module("scipy.signal")

MODELS = ("garch", "gjr")
DISTS = ("normal", "t")
MIN_OBS = 250
MAX_SERIES = 6
PERSISTENCE_MAX = 0.9999
A_NEGLIGIBLE = 1e-4        # en dessous, les corrélations ne réagissent plus aux chocs : b n'est plus identifié
BIC_MARGIN = 2.0
ROLLING_DEFAULT = 60


def correlation_path(z: np.ndarray, a: float, b: float, qbar: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
    """Q_t et R_t (T, k, k) pour des résidus standardisés `z` (T, k). La récurrence est linéaire : Q_t - Qbar = b (Q_{t-1} - Qbar) + a (z_{t-1} z_{t-1}' - Qbar),
    calculée pour toutes les cases d'un coup par `scipy.signal.lfilter` (aucune boucle Python sur le temps)."""
    t, k = z.shape
    if qbar is None:
        qbar = z.T @ z / t
    outer = z[:, :, None] * z[:, None, :]
    shock = np.zeros((t, k * k))
    shock[1:] = (outer[:-1] - qbar).reshape(t - 1, k * k)          # z_{t-1} z_{t-1}' - Qbar, nul en t = 0 (Q_0 = Qbar)
    dev = signal.lfilter([a], [1.0, -b], shock, axis=0) if (a or b) else np.zeros_like(shock)
    q = qbar[None, :, :] + dev.reshape(t, k, k)
    dq = np.sqrt(np.einsum("tii->ti", q))
    return q, q / (dq[:, :, None] * dq[:, None, :])


def correlation_loglik(z: np.ndarray, a: float, b: float, qbar: np.ndarray | None = None) -> np.ndarray:
    """Partie « corrélation » de la log-vraisemblance gaussienne, par observation : -1/2 [ln det R_t + z_t' R_t^-1 z_t - z_t' z_t]."""
    _, r = correlation_path(z, a, b, qbar)
    sign, logdet = np.linalg.slogdet(r)
    if np.any(sign <= 0):
        raise np.linalg.LinAlgError("corrélation non définie positive")
    quad = np.einsum("ti,ti->t", z, np.linalg.solve(r, z[:, :, None])[:, :, 0])
    return -0.5 * (logdet + quad - np.einsum("ti,ti->t", z, z))


def estimate_dcc(z: np.ndarray, qbar: np.ndarray | None = None) -> dict:
    """Estime (a, b) sur des résidus standardisés `z` (T, k) : SLSQP depuis le meilleur point d'une petite grille, erreurs-types robustes (sandwich)
    conditionnelles à ces résidus. Renvoie aussi la vraisemblance du modèle à corrélation constante (a = b = 0)."""
    from statsmodels.tools.numdiff import approx_fprime, approx_hess3

    z = np.asarray(z, dtype=float)
    t = len(z)
    qbar = z.T @ z / t if qbar is None else qbar

    def nll(theta):
        a, b = float(theta[0]), float(theta[1])
        if a < 0 or b < 0 or a + b >= 1:
            return 1e10
        try:
            return -float(np.sum(correlation_loglik(z, a, b, qbar))) / t
        except (np.linalg.LinAlgError, FloatingPointError, ValueError):
            return 1e10

    grid = [(a, b) for a in (0.01, 0.03, 0.06) for b in (0.80, 0.90, 0.95)]
    start = min(grid, key=nll)
    with warnings.catch_warnings(), np.errstate(all="ignore"):
        warnings.simplefilter("ignore")
        res = optimize.minimize(nll, np.asarray(start, dtype=float), method="SLSQP", bounds=[(0.0, 1.0), (0.0, 1.0)],
                                constraints=[{"type": "ineq", "fun": lambda th: PERSISTENCE_MAX - th[0] - th[1]}],
                                options={"maxiter": 300, "ftol": 1e-12})
    theta = np.clip(np.asarray(res.x, dtype=float), 0.0, 1.0)
    ll = -nll(theta) * t
    ll_ccc = float(np.sum(correlation_loglik(z, 0.0, 0.0, qbar)))
    se = np.full(2, np.nan)
    with warnings.catch_warnings(), np.errstate(all="ignore"):
        warnings.simplefilter("ignore")
        try:
            hess = approx_hess3(theta, lambda th: -nll(th) * t)
            scores = approx_fprime(theta, lambda th: correlation_loglik(z, float(th[0]), float(th[1]), qbar), centered=True)
            inv = np.linalg.inv(-hess)
            cov = inv @ (scores.T @ scores) @ inv
            se = np.sqrt(np.where(np.diag(cov) > 0, np.diag(cov), np.nan))
        except (np.linalg.LinAlgError, FloatingPointError, ValueError):
            pass
    on_bound = bool(theta[0] < 1e-6 or theta[1] < 1e-6 or theta.sum() > PERSISTENCE_MAX - 1e-6)
    b_unidentified = bool(theta[0] < A_NEGLIGIBLE)
    if b_unidentified:                                         # a ≈ 0 : Q_t ne réagit plus aux chocs, b n'a plus d'effet ; son erreur-type ne veut rien dire
        se[1] = np.nan
    return {"a": float(theta[0]), "b": float(theta[1]), "se": se, "loglik": ll, "loglik_ccc": ll_ccc, "converged": bool(res.success) and ll > -1e9,
            "message": str(res.message).strip()[:160], "on_bound": on_bound, "b_unidentified": b_unidentified, "qbar": qbar}


def _param(v: float, s: float) -> dict:
    ok = bool(np.isfinite(s) and s > 0)
    return {"value": float(v), "se": float(s) if ok else None, "p": float(2.0 * stats.norm.sf(abs(v / s))) if ok else None}


def _univariate(y: pd.Series, model: str, dist: str) -> tuple[np.ndarray, dict]:
    from patrick.econometrics.variance_models import _core, _fit_one

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        res = _fit_one(y, model, dist, "constant", None)
    core = _core(res, model, dist, "constant")
    keep = {k: v["value"] for k, v in core["params"].items()}
    return np.asarray(res.std_resid, dtype=float), {"params": keep, "persistence": core["persistence"], "converged": core["converged"],
                                                     "message": core["message"], "loglik": core["loglik"]}


def fit_dcc(returns: pd.DataFrame, model: str = "garch", dist: str = "normal", *, rolling: int = ROLLING_DEFAULT) -> dict:
    """DCC-GARCH sur `returns` (rendements décimaux, une colonne par série, dates communes). `rolling` : fenêtre de la corrélation glissante
    affichée à côté de la corrélation DCC (référence sans modèle). Renvoie les GARCH univariés, (a, b) et leur persistance, la comparaison au
    modèle à corrélation constante (BIC), les corrélations de chaque paire au fil du temps, et les matrices de corrélation inconditionnelle,
    du dernier jour et du jour suivant (une période après la dernière date)."""
    if model not in MODELS:
        raise ValueError(f"modèle inconnu : {model} (attendu : {', '.join(MODELS)})")
    if dist not in DISTS:
        raise ValueError(f"loi inconnue : {dist} (attendue : {', '.join(DISTS)})")
    d = pd.DataFrame(returns).replace([np.inf, -np.inf], np.nan).dropna()
    k = d.shape[1]
    if k < 2:
        raise ValueError(f"Il faut au moins 2 séries pour des corrélations dynamiques (reçu {k}).")
    if k > MAX_SERIES:
        raise ValueError(f"Au plus {MAX_SERIES} séries pour un DCC (reçu {k}).")
    if len(d) < MIN_OBS:
        raise ValueError(f"Pas assez d'observations communes pour un DCC (minimum {MIN_OBS}, reçu {len(d)}).")
    if (d.std() == 0).any():
        raise ValueError("Une série est constante sur la période : corrélation indéfinie.")
    names = [str(c) for c in d.columns]
    zs, uni = [], []
    for c in d.columns:
        z, info = _univariate(d[c] * 100.0, model, dist)
        zs.append(z)
        uni.append({"name": str(c), **info})
    z = np.column_stack(zs)
    est = estimate_dcc(z)
    a, b = est["a"], est["b"]
    t = len(z)
    q, r = correlation_path(z, a, b, est["qbar"])
    q_next = (1 - a - b) * est["qbar"] + a * np.outer(z[-1], z[-1]) + b * q[-1]
    dn = np.sqrt(np.diag(q_next))
    r_next = q_next / np.outer(dn, dn)
    dq = np.sqrt(np.diag(est["qbar"]))
    r_uncond = est["qbar"] / np.outer(dq, dq)
    bic = -2 * est["loglik"] + 2 * math.log(t)
    bic_ccc = -2 * est["loglik_ccc"]
    delta = bic - bic_ccc                                       # mêmes GARCH univariés et même Qbar : seuls a et b diffèrent
    pers = a + b
    pairs = []
    roll = int(rolling)
    for i in range(k):
        for j in range(i + 1, k):
            path = r[:, i, j]
            rc = d.iloc[:, i].rolling(roll).corr(d.iloc[:, j])
            pairs.append({"a": names[i], "b": names[j], "values": path, "rolling": rc.to_numpy(), "mean": float(path.mean()), "min": float(path.min()),
                          "max": float(path.max()), "last": float(path[-1]), "next": float(r_next[i, j]), "unconditional": float(r_uncond[i, j]),
                          "date_min": d.index[int(path.argmin())].strftime("%Y-%m-%d"), "date_max": d.index[int(path.argmax())].strftime("%Y-%m-%d")})
    out = {"names": names, "n_obs": t, "model": model, "dist": dist, "rolling": roll,
           "univariate": uni, "params": {"a": _param(a, est["se"][0]), "b": _param(b, est["se"][1])}, "persistence": pers,
           "half_life": float(math.log(0.5) / math.log(pers)) if 0.0 < pers < 1.0 else None,
           "loglik": est["loglik"], "loglik_ccc": est["loglik_ccc"], "bic": bic, "bic_ccc": bic_ccc, "delta_bic": delta, "bic_margin": BIC_MARGIN,
           "verdict": "dynamic" if delta <= -BIC_MARGIN else "constant", "converged": est["converged"], "message": est["message"],
           "on_bound": est["on_bound"], "b_unidentified": est["b_unidentified"], "dates": [x.strftime("%Y-%m-%d") for x in d.index], "pairs": pairs,
           "matrix_last": {"labels": names, "matrix": r[-1]}, "matrix_next": {"labels": names, "matrix": r_next},
           "matrix_unconditional": {"labels": names, "matrix": r_uncond}, "method": "two_step_engle_2002"}
    return clean(out)
