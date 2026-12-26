"""Scénarios : ce que perd un portefeuille quand une ligne, un marché ou un facteur bouge (lot 6 des 200 idées quant, ADR 0066).

* `covar`                       : VaR du portefeuille quand une ligne est en détresse, CoVaR d'Adrian et Brunnermeier (RM9) ;
* `marginal_losses`             : perte moyenne de chaque ligne les jours où le marché chute (RM10) ;
* `conditional_scenario`        : « si tel facteur bouge de tant », le reste suit par covariance (RM13) ;
* `reverse_stress`              : le choc le plus plausible qui fait perdre un montant donné (RM14) ;
* `transpose_crisis`            : une crise passée appliquée à un titre qui n'existait pas, par ses facteurs (RM15) ;
* `entropy_pooling`, `pooled_var` : repondérer les jours passés pour qu'ils respectent une vue (Meucci 2008) (RM16).

Ce sont des calculs conditionnels, pas des prévisions : aucun ne dit si le choc aura lieu. Rendements décimaux, poids en part du total.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from patrick.analysis.risk_measures import loss_quantile
from patrick.core.lazy import lazy_module

optimize = lazy_module("scipy.optimize")
stats = lazy_module("scipy.stats")

MIN_DISTRESS = 50               # jours au-delà du quantile nécessaires pour une régression quantile
MIN_CRASH_DAYS = 10


# --------------------------------------------------------------------------------------------------------- CoVaR (RM9)
def quantile_line(x, y, p: float) -> tuple[float, float]:
    """Droite y = a + b·x laissant une part `p` des points sous elle (régression quantile, programme linéaire exact)."""
    x, y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    n = len(x)
    if n * p < 5:
        raise ValueError(f"{n} jours : il en faut {math.ceil(5 / p)} pour un quantile à {p:.0%}.")
    sx, sy = float(x.std()) or 1.0, float(y.std()) or 1.0
    X = np.column_stack([np.ones(n), x / sx])
    # dual : max y'd sous X'd = (1 - p)·X'1, 0 ≤ d ≤ 1 ; les multiplicateurs des deux égalités sont les coefficients
    res = optimize.linprog(-y / sy, A_eq=X.T, b_eq=(1.0 - p) * X.sum(axis=0), bounds=(0.0, 1.0), method="highs")
    if not res.success:
        raise ValueError("La régression quantile n'a pas abouti.")
    a, b = -np.asarray(res.eqlin.marginals, dtype=float)
    # dual pour le quantile 1 - (1 - p) = p : d_i = 1 au-dessus de la droite
    return float(a * sy), float(b * sy / sx)


def covar(returns: pd.DataFrame, weights: dict[str, float], level: float = 0.95) -> dict:
    """Pour chaque ligne : VaR du portefeuille quand la ligne est à sa propre VaR, et surcroît (`delta`) par rapport à une ligne à sa médiane.

    Une association mesurée, pas une cause : la ligne peut n'être que la plus exposée au choc commun."""
    p, need = 1.0 - level, math.ceil(MIN_DISTRESS / (1.0 - level))
    if len(returns) < need:
        return {"available": False, "reason": "too_few_days", "n": len(returns), "needed": need}
    X = returns.to_numpy(dtype=float)
    port = X @ np.array([weights[c] for c in returns.columns])
    rows = []
    for j, c in enumerate(returns.columns):
        a, b = quantile_line(X[:, j], port, p)
        q, med = float(loss_quantile(X[:, j], level)), float(np.median(X[:, j]))
        rows.append({"symbol": c, "line_var": -q, "covar": -(a + b * q), "delta": -b * (q - med), "slope": b, "intercept": a})
    rows.sort(key=lambda r: -r["delta"])
    return {"available": True, "n": len(returns), "level": level, "var": -float(loss_quantile(port, level)), "rows": rows}


# ------------------------------------------------------------------------------------------ perte marginale attendue (RM10)
def marginal_losses(returns: pd.DataFrame, weights: dict[str, float], market: pd.Series, drop: float = -0.02, n_boot: int = 1000, seed: int = 0) -> dict:
    """Perte moyenne de chaque ligne les jours où `market` perd plus que `drop` (Acharya et al. 2017), avec intervalle à 95 % par tirage des jours.

    `contribution` : poids × perte ; leur somme est la perte moyenne du portefeuille ces jours-là. Refusé sous `MIN_CRASH_DAYS` jours."""
    both = returns.join(market.rename("__market__"), how="inner").dropna()
    crash = both[both["__market__"] <= drop]
    if len(crash) < MIN_CRASH_DAYS:
        return {"available": False, "reason": "too_few_crash_days", "n": len(crash), "needed": MIN_CRASH_DAYS}
    X = -np.asarray(crash[list(returns.columns)], dtype=float)
    w = np.array([weights[c] for c in returns.columns])
    draws = X[np.random.default_rng(seed).integers(0, len(X), (n_boot, len(X)))].mean(axis=1)                       # tirages × lignes
    lo, hi = np.percentile(draws, [2.5, 97.5], axis=0)
    mean, total = X.mean(axis=0), float(X.mean(axis=0) @ w)
    rows = [{"symbol": c, "loss": float(mean[j]), "lo": float(lo[j]), "hi": float(hi[j]), "contribution": float(w[j] * mean[j]),
             "share": float(w[j] * mean[j] / total) if total > 0 else None} for j, c in enumerate(returns.columns)]
    plo, phi = np.percentile(draws @ w, [2.5, 97.5])
    return {"available": True, "n": len(crash), "days": len(both), "drop": drop, "market_loss": -float(np.mean(np.asarray(crash["__market__"], dtype=float))),
            "portfolio": {"loss": total, "lo": float(plo), "hi": float(phi)}, "rows": sorted(rows, key=lambda r: -r["contribution"])}


# ------------------------------------------------------------------------------------------- scénario conditionnel (RM13)
def conditional_scenario(cov: pd.DataFrame, shocks: dict[str, float], weights: dict[str, float], mean: pd.Series | None = None) -> dict:
    """Mouvement attendu de tout le reste sachant que les variables de `shocks` ont bougé d'autant : m₂ + Σ₂₁Σ₁₁⁻¹(s - m₁).

    `cov` couvre les facteurs ET les lignes, sur la même période que le choc (une covariance hebdomadaire pour un choc d'une semaine).
    Contrairement à `risk_factors.factor_shocks`, les autres facteurs ne restent pas fixes : ils suivent. `sd` : dispersion du portefeuille
    qui reste une fois le choc connu. `distance` : taille du choc en écarts-types, toutes variables choquées ensemble."""
    names = list(cov.columns)
    unknown = [s for s in (*shocks, *weights) if s not in names]
    if unknown or not shocks:
        raise ValueError(f"Absents de la covariance : {unknown}." if unknown else "Aucun choc donné.")
    S = cov.to_numpy(dtype=float)
    m = np.zeros(len(names)) if mean is None else mean.reindex(names).to_numpy(dtype=float)
    i = [names.index(s) for s in shocks]
    gap = np.array(list(shocks.values()), dtype=float) - m[i]
    S11 = S[np.ix_(i, i)]
    if np.linalg.cond(S11) > 1e12:
        raise ValueError("Les variables choquées sont presque identiques entre elles : le scénario n'est pas défini.")
    gain = np.linalg.solve(S11, S[i])                                                                    # Σ₁₁⁻¹ Σ₁.
    move = m + gain.T @ gap
    left = S - S[:, i] @ gain
    w = np.array([weights.get(s, 0.0) for s in names])
    return {"moves": {s: float(v) for s, v in zip(names, move, strict=True)}, "portfolio": float(w @ move), "sd": float(math.sqrt(max(0.0, w @ left @ w))),
            "distance": float(math.sqrt(gap @ np.linalg.solve(S11, gap))), "contributions": {s: float(weights[s] * move[names.index(s)]) for s in weights}}


# ----------------------------------------------------------------------------------------- test de résistance inverse (RM14)
def reverse_stress(cov: pd.DataFrame, weights: dict[str, float], loss: float = 0.20, dof: float | None = None) -> dict:
    """Le mouvement le plus vraisemblable parmi tous ceux qui font perdre `loss` (positif) au portefeuille : -loss·Σw / w'Σw.

    C'est le point de plus petite distance de Mahalanobis, donc le plus dense pour une loi normale ou de Student. `distance` : perte divisée par
    la volatilité du portefeuille. `probability` : chance de perdre au moins autant sur la période de `cov`, loi normale, ou de Student à
    `dof` degrés de liberté de même variance ; sans `dof`, elle est bien trop faible pour des marchés réels."""
    if not loss > 0:
        raise ValueError("La perte visée doit être positive.")
    if dof is not None and dof <= 2:
        raise ValueError("Il faut plus de deux degrés de liberté pour une variance finie.")
    names = list(cov.columns)
    S, w = cov.to_numpy(dtype=float), np.array([weights.get(s, 0.0) for s in names])
    var = float(w @ S @ w)
    if var <= 0:
        raise ValueError("Portefeuille sans risque : aucun choc ne produit cette perte.")
    move = -loss * (S @ w) / var
    d = loss / math.sqrt(var)
    prob = stats.norm.sf(d) if dof is None else stats.t.sf(d * math.sqrt(dof / (dof - 2.0)), dof)
    sd = np.sqrt(np.diag(S))
    rows = [{"symbol": s, "move": float(move[j]), "in_sd": float(move[j] / sd[j]) if sd[j] > 0 else 0.0, "contribution": float(w[j] * move[j])}
            for j, s in enumerate(names)]
    return {"loss": loss, "distance": d, "probability": float(prob), "impossible": bool((move < -1.0).any()), "rows": sorted(rows, key=lambda r: r["contribution"])}


# ------------------------------------------------------------------------------------------------ crises transposées (RM15)
def transpose_crisis(asset: pd.Series, factors: pd.DataFrame, crisis: pd.DataFrame, min_obs: int = 104) -> dict:
    """Rendement qu'aurait eu un titre pendant une crise antérieure à sa cotation, d'après ses sensibilités actuelles aux facteurs.

    `asset` et `factors` : rendements récents, même pas de temps que `crisis` (rendements des facteurs pendant la crise). `lo`, `hi` : 90 %, du
    seul aléa propre du titre et de l'incertitude des sensibilités ; un titre dont la sensibilité a changé depuis peut en sortir."""
    both = pd.concat([asset.rename("__asset__"), factors], axis=1, join="inner").dropna()
    if len(both) < min_obs:
        return {"available": False, "reason": "short_history", "n": len(both), "needed": min_obs}
    path = crisis[list(factors.columns)].dropna()
    if not len(path):
        return {"available": False, "reason": "no_crisis_data", "n": 0, "needed": 1}
    X, y = np.column_stack([np.ones(len(both)), both[list(factors.columns)].to_numpy()]), both["__asset__"].to_numpy()
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    resid = y - X @ beta
    s2 = float(resid @ resid) / (len(y) - X.shape[1])
    F = path.to_numpy(dtype=float)
    steps = np.maximum(F @ beta[1:], -0.99)                       # sans la constante : la dérive récente n'a rien à voir avec la crise
    total = float(np.prod(1.0 + steps) - 1.0)
    fsum = F.sum(axis=0)
    cov_beta = s2 * np.linalg.inv(X.T @ X)[1:, 1:]
    sd = math.sqrt(s2 * len(F) + float(fsum @ cov_beta @ fsum))
    r2 = 1.0 - float(resid @ resid) / float(((y - y.mean()) ** 2).sum())
    return {"available": True, "return": total, "lo": float((1 + total) * math.exp(-1.645 * sd) - 1), "hi": float((1 + total) * math.exp(1.645 * sd) - 1),
            "betas": {c: float(b) for c, b in zip(factors.columns, beta[1:], strict=True)}, "r2": r2, "n": len(both)}


# --------------------------------------------------------------------------------------------- pooling d'entropie (RM16)
def entropy_pooling(views: np.ndarray, targets, prior=None, tol: float = 1e-10) -> dict:
    """Probabilités des scénarios les plus proches (entropie relative) de `prior` telles que E[views] = `targets`.

    `views` : scénarios × vues (rendement d'une ligne pour une vue sur sa moyenne, son carré pour une vue sur sa variance). Résolu dans le
    dual. `effective` : nombre de scénarios équivalents ; bas, la vue contredit tant l'histoire que quelques jours portent tout le poids."""
    V = np.asarray(views, dtype=float)
    V = V[:, None] if V.ndim == 1 else V
    b = np.atleast_1d(np.asarray(targets, dtype=float))
    n = len(V)
    q = np.full(n, 1.0 / n) if prior is None else np.asarray(prior, dtype=float) / np.sum(prior)
    if V.shape[1] != len(b):
        raise ValueError("Une cible par vue.")
    if (b <= V.min(axis=0)).any() or (b >= V.max(axis=0)).any():
        raise ValueError("Vue hors de portée : aucun mélange des scénarios passés ne l'atteint.")
    mu, sd = V.mean(axis=0), V.std(axis=0)
    Z, t = (V - mu) / sd, (b - mu) / sd
    lam = np.zeros(len(b))

    def dual(x):
        e = Z @ x
        top = e.max()
        return math.log(float(q @ np.exp(e - top))) + top - float(x @ t)
    value = dual(lam)
    for _ in range(200):
        e = Z @ lam
        pr = q * np.exp(e - e.max())
        pr /= pr.sum()
        g = Z.T @ pr - t
        if np.abs(g).max() < tol:
            break
        H = (Z * pr[:, None]).T @ Z - np.outer(Z.T @ pr, Z.T @ pr)
        step = np.linalg.solve(H + 1e-12 * np.eye(len(b)), g)
        size, new = 1.0, dual(lam - step)
        while size > 1e-8 and new > value + 1e-14:
            size /= 2
            new = dual(lam - size * step)
        lam, value = lam - size * step, new
    else:
        raise ValueError("Vues incompatibles entre elles : aucune pondération ne les respecte toutes.")
    keep = pr > 0
    kl = float((pr[keep] * np.log(pr[keep] / q[keep])).sum())
    return {"p": pr, "kl": kl, "effective": float(np.exp(-(pr[keep] * np.log(pr[keep])).sum())), "n": n}


def weighted_var_es(returns, p, level: float = 0.95) -> tuple[float, float]:
    """VaR et ES (pertes positives) de scénarios pondérés."""
    r, p = np.asarray(returns, dtype=float), np.asarray(p, dtype=float)
    o = np.argsort(r)
    r, cum = r[o], np.cumsum(p[o])
    k = min(int(np.searchsorted(cum, 1.0 - level)), len(r) - 1)
    mass = cum[k]
    return max(0.0, -float(r[k])), max(0.0, -float((r[:k + 1] * p[o][:k + 1]).sum() / mass))


def pooled_var(returns, sigma, level: float = 0.95, window: int = 1000) -> dict[str, np.ndarray]:
    """VaR et ES de chaque jour (longueur n + 1) par pooling d'entropie : les `window` jours passés sont repondérés pour que leur variance
    soit celle prévue pour le jour. Autre voie que la VaR filtrée, qui remet les rendements à l'échelle au lieu de les repondérer."""
    r, s = np.asarray(returns, dtype=float), np.asarray(sigma, dtype=float)
    n = len(r)
    var, es = np.full(n + 1, np.nan), np.full(n + 1, np.nan)
    for t in range(window, n + 1):
        if not (math.isfinite(s[t]) and s[t] > 0):
            continue
        past = r[t - window:t]
        sq = past * past
        goal = min(max(s[t] ** 2, 1.02 * sq.min() + 1e-12), 0.5 * float(sq.max()))
        var[t], es[t] = weighted_var_es(past, entropy_pooling(sq, goal, tol=1e-6)["p"], level)
    return {"var": var, "es": es}
