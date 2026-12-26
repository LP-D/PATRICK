"""Covariances mieux estimées et découpages du risque (lot 6 des 200 idées quant, ADR 0066).

* `factor_var`                : VaR à facteurs, risque commun et risque propre séparés (RM11) ;
* `denoised_correlation`      : bruit retiré par la loi de Marchenko et Pastur (RM20) ;
* `nonlinear_shrinkage`       : rétrécissement non linéaire analytique de Ledoit et Wolf (2020) (RM21) ;
* `synchronized_covariance`   : clôtures non simultanées corrigées par les covariances décalées d'un jour (RM22) ;
* `currency_risk`             : part du risque due aux devises, effet d'une couverture (RM23) ;
* `exposure_groups`           : lignes qui ne font qu'un seul pari (RM24).
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from patrick.analysis import risk_measures as rm
from patrick.core.lazy import lazy_module

hierarchy = lazy_module("scipy.cluster.hierarchy")


def _corr(cov: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    sd = np.sqrt(np.diag(cov))
    if (sd <= 0).any():
        raise ValueError("Une ligne a une variance nulle.")
    return cov / np.outer(sd, sd), sd


def nearest_psd(corr: np.ndarray, floor: float = 1e-6) -> np.ndarray:
    """Valeurs propres négatives relevées à `floor`, diagonale ramenée à 1 (Rebonato et Jäckel 1999)."""
    vals, vecs = np.linalg.eigh((corr + corr.T) / 2)
    if vals[0] >= floor:
        return corr
    fixed = (vecs * np.maximum(vals, floor)) @ vecs.T
    return _corr(fixed)[0]


# -------------------------------------------------------------------------------------------------- VaR à facteurs (RM11)
def factor_var(returns, factors, level: float = 0.95, beta_window: int = 500, window: int = 250, refit: int = 21) -> dict:
    """VaR et ES du portefeuille quand sa volatilité est la somme d'une part commune (sensibilités × facteurs) et d'une part propre.

    Chaque part a sa volatilité EWMA, connue la veille ; sensibilités réestimées tous les `refit` jours sur les `beta_window` jours passés.
    `common` : part de la variance prévue due aux facteurs, chaque jour. Longueur n + 1 ; la dernière sensibilité sert pour demain."""
    y, F = np.asarray(returns, dtype=float), np.asarray(factors, dtype=float)
    F = F[:, None] if F.ndim == 1 else F
    n, need = len(y), beta_window + 30 + window
    if len(F) != n or not (np.isfinite(y).all() and np.isfinite(F).all()):
        raise ValueError("Rendements et facteurs doivent être alignés et sans trou.")
    if n < need:
        return {"available": False, "reason": "too_few_days", "n": n, "needed": need}
    common, beta = np.full(n, np.nan), np.zeros(F.shape[1])
    for t in range(beta_window, n, refit):
        X = np.column_stack([np.ones(beta_window), F[t - beta_window:t]])
        beta = np.linalg.lstsq(X, y[t - beta_window:t], rcond=None)[0][1:]
        common[t:t + refit] = F[t:t + refit] @ beta
    c, own = common[beta_window:], (y - common)[beta_window:]
    vc, vo = rm.ewma_vol(c) ** 2, rm.ewma_vol(own) ** 2
    sigma = np.concatenate([np.full(beta_window, np.nan), np.sqrt(vc + vo)])
    fc = rm.filtered_var(y, sigma, level, window)
    return {"available": True, "n": n, **fc, "common": np.concatenate([np.full(beta_window, np.nan), vc / (vc + vo)]), "beta": beta.tolist()}


# ---------------------------------------------------------------------------------------------- Marchenko et Pastur (RM20)
def marchenko_pastur_edge(n_assets: int, n_days: int, variance: float = 1.0) -> float:
    """Plus grande valeur propre qu'un pur bruit de cette taille produit : variance·(1 + √(N/T))²."""
    return variance * (1.0 + math.sqrt(n_assets / n_days)) ** 2


def denoised_correlation(returns: pd.DataFrame) -> pd.DataFrame:
    """Corrélations où les valeurs propres indiscernables du bruit sont remplacées par leur moyenne (Laloux et al. 1999).

    La variance du bruit est celle qui reste une fois retirées les valeurs propres au-dessus du seuil, recalculée jusqu'à stabilité.
    `attrs` : `kept` (composantes gardées), `edge`, `noise` (variance du bruit)."""
    X = returns.to_numpy(dtype=float)
    T, N = X.shape
    if N < 2 or T <= N:
        raise ValueError(f"{T} jours pour {N} lignes : il faut plus de jours que de lignes, et deux lignes au moins.")
    corr = _corr(np.cov(X.T))[0]
    vals, vecs = np.linalg.eigh(corr)
    kept = 0
    for _ in range(N):
        noise = float(vals[:N - kept].mean())
        now = int((vals > marchenko_pastur_edge(N, T, noise)).sum())
        if now <= kept or now >= N:
            break
        kept = now
    noise = float(vals[:N - kept].mean())
    clean = np.where(np.arange(N) < N - kept, noise, vals)
    out = pd.DataFrame(_corr((vecs * clean) @ vecs.T)[0], index=returns.columns, columns=returns.columns)
    out.attrs.update({"kept": kept, "edge": marchenko_pastur_edge(N, T, noise), "noise": noise})
    return out


# ------------------------------------------------------------------------------------- rétrécissement non linéaire (RM21)
def nonlinear_shrinkage(returns) -> np.ndarray:
    """Covariance dont chaque valeur propre est corrigée selon la densité des autres (Ledoit et Wolf 2020, formule analytique).

    Le rétrécissement linéaire ramène toutes les valeurs propres vers leur moyenne avec la même force ; celui-ci corrige chacune à sa mesure.
    Noyau d'Epanechnikov, fenêtre T^(-1/3) proportionnelle à chaque valeur propre. Moyenne retirée, soit un degré de liberté."""
    X = np.asarray(returns, dtype=float)
    T, N = X.shape
    n = T - 1
    if n < 12 or N >= n:
        raise ValueError(f"{T} jours pour {N} lignes : il faut au moins 13 jours et plus de jours que de lignes.")
    X = X - X.mean(axis=0)
    vals, vecs = np.linalg.eigh(X.T @ X / n)
    if vals[0] <= 0:
        raise ValueError("Lignes redondantes : la covariance n'est pas inversible.")
    h = n ** (-1.0 / 3.0)
    x = (vals[:, None] - vals[None, :]) / (h * vals[None, :])
    r5 = math.sqrt(5.0)
    f = (3 / (4 * r5) * np.maximum(1 - x * x / 5, 0) / (h * vals[None, :])).mean(axis=1)
    with np.errstate(divide="ignore", invalid="ignore"):
        log = np.log(np.abs((r5 - x) / (r5 + x)))
    core = np.where(np.isclose(np.abs(x), r5), 0.0, 3 / (4 * r5 * math.pi) * (1 - x * x / 5) * log)
    hilbert = ((-3 / (10 * math.pi) * x + core) / (h * vals[None, :])).mean(axis=1)
    c = N / n
    fixed = vals / ((math.pi * c * vals * f) ** 2 + (1 - c - math.pi * c * vals * hilbert) ** 2)
    return (vecs * fixed) @ vecs.T


# ------------------------------------------------------------------------------------------- clôtures non simultanées (RM22)
def synchronized_covariance(returns: pd.DataFrame, lags: int = 1) -> pd.DataFrame:
    """Covariance journalière corrigée des heures de clôture : Γ₀ + Σ (Γ_k + Γ_k') pour k = 1 … `lags` (Cohen et al. 1983), hors diagonale.

    Tokyo ferme avant New York : une même nouvelle y paraît le lendemain, et la corrélation du jour est trop basse. Les variances restent
    celles du jour, la correction ne porte que sur les liens. Un jour d'écart suffit entre places boursières. Corrélations ramenées à une
    matrice valide si besoin (`attrs["repaired"]`)."""
    X = returns.to_numpy(dtype=float)
    T, N = X.shape
    if T < 60 or N < 2:
        raise ValueError(f"{T} jours et {N} lignes : il faut au moins 60 jours et deux lignes.")
    X = X - X.mean(axis=0)
    g0 = X.T @ X / T
    total = g0.copy()
    own = np.diag(g0).copy()
    for k in range(1, lags + 1):
        g = X[k:].T @ X[:-k] / T
        total += g + g.T
        own += 2 * np.diag(g)
    own = np.where(own > 0.2 * np.diag(g0), own, np.diag(g0))
    corr = total / np.sqrt(np.outer(own, own))                                   # même correction au dénominateur : une corrélation reste une corrélation
    np.fill_diagonal(corr, 1.0)
    corr = np.clip(corr, -1.0, 1.0)
    fixed = nearest_psd(corr)
    sd = np.sqrt(np.diag(g0))
    out = pd.DataFrame(fixed * np.outer(sd, sd), index=returns.columns, columns=returns.columns)
    out.attrs["repaired"] = fixed is not corr
    return out


# -------------------------------------------------------------------------------------------------- risque de change (RM23)
def currency_risk(local: pd.DataFrame, fx: pd.DataFrame, currency: dict[str, str], weights: dict[str, float], hedge: float = 1.0) -> dict:
    """Part du risque due aux devises pour un investisseur dont la monnaie de référence n'est pas celle de toutes les lignes.

    `local` : rendements en monnaie locale ; `fx` : rendement de chaque devise contre la monnaie de référence (une colonne par devise ; une
    devise absente est la monnaie de référence). `share` : part de la variance portée par les devises (covariances partagées à égalité) ; négative, le
    change amortit. `vol_hedged` : volatilité si la part `hedge` du change était couverte, coût de la couverture non compté."""
    both = local.join(fx, how="inner").dropna()
    if len(both) < 60:
        return {"available": False, "reason": "too_few_days", "n": len(both), "needed": 60}
    L = pd.DataFrame(both[list(local.columns)])
    w = np.array([weights[c] for c in L.columns])
    exposure = {k: sum(weights[c] for c in L.columns if currency[c] == k) for k in fx.columns}
    asset = np.asarray(L, dtype=float) @ w
    by = {k: both[k].to_numpy() * v for k, v in exposure.items()}
    cross = sum((L[c].to_numpy() * both[currency[c]].to_numpy() * weights[c] for c in L.columns if currency[c] in exposure), np.zeros(len(both)))
    change = sum(by.values(), np.zeros(len(both)))
    total = asset + change + cross
    var = float(np.var(total))
    if var <= 0:
        return {"available": False, "reason": "no_risk", "n": len(both), "needed": 60}

    def share(part) -> float:
        return float(np.cov(part, total, bias=True)[0, 1] / var)
    hedged = asset + (1.0 - hedge) * (change + cross)
    return {"available": True, "n": len(both), "vol": float(math.sqrt(var * 252)), "vol_local": float(np.std(asset) * math.sqrt(252)), "share": share(change + cross),
            "vol_hedged": float(np.std(hedged) * math.sqrt(252)), "hedge": hedge,
            "rows": [{"currency": k, "exposure": float(exposure[k]), "share": share(v)} for k, v in by.items()]}


# --------------------------------------------------------------------------------------------- concentration cachée (RM24)
def exposure_groups(cov: pd.DataFrame, weights: dict[str, float], threshold: float = 0.6) -> dict:
    """Regroupe les lignes dont la corrélation moyenne dépasse `threshold` et donne la part de risque de chaque groupe.

    Regroupement hiérarchique à lien moyen. `effective` : nombre effectif de groupes (inverse de la somme des parts de risque au carré)."""
    names = list(cov.columns)
    S, w = cov.to_numpy(dtype=float), np.array([weights[c] for c in names])
    var = float(w @ S @ w)
    if len(names) < 2 or var <= 0:
        raise ValueError("Il faut au moins deux lignes et un risque positif.")
    corr = np.clip(_corr(S)[0], -1, 1)
    dist = 1.0 - (corr + corr.T) / 2
    tree = hierarchy.linkage(dist[np.triu_indices(len(names), 1)], method="average")
    label = hierarchy.fcluster(tree, 1.0 - threshold, criterion="distance")
    risk = w * (S @ w) / var
    groups = []
    for g in np.unique(label):
        at = np.flatnonzero(label == g)
        groups.append({"symbols": [names[j] for j in at], "weight": float(w[at].sum()), "risk_share": float(risk[at].sum())})
    groups.sort(key=lambda g: -g["risk_share"])
    parts = np.array([g["risk_share"] for g in groups])
    return {"groups": groups, "n_lines": len(names), "n_groups": len(groups), "effective": float(parts.sum() ** 2 / (parts ** 2).sum()), "threshold": threshold,
            "labels": {s: int(k) for s, k in zip(names, label, strict=True)}}
