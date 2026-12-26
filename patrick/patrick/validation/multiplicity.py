"""Beaucoup de tests, un seul verdict (idées VS2, VS8, VS11, VS17, VS18 et VS25 du 26/12/2026 ; ADR 0061).

Complète `fdr.py` (Benjamini-Hochberg, LORD++), `dsr.py` et `tracking/live_record.e_process`. Fonctions pures, sans base, branchées sur aucune
décision. Mesures : `docs/research/quant-1-inference-2026-12-26.md`."""
from __future__ import annotations

import math

import numpy as np

from patrick.core.lazy import lazy_module
from patrick.validation.fdr import benjamini_hochberg
from patrick.validation.small_sample import (
    MIN_COSINES,
    auc_influence,
    cosine_count,
    cosine_long_run_variance,
)

stats = lazy_module("scipy.stats")
_NAN = float("nan")


# ------------------------------------------------------------------------------------------------ VS2 : Romano-Wolf pas à pas
def romano_wolf(gains, h: int = 1, alpha: float = 0.05, n_draws: int = 1999, seed: int = 0) -> dict:
    """Romano et Wolf (2005), pas à pas : quels essais battent la référence, avec P(au moins une fausse découverte) <= `alpha` sous dépendance
    quelconque entre essais ?

    `gains` : T x N, perte de la référence moins perte de l'essai, dates communes. Le bootstrap par blocs de l'article rejette trop dès que les
    étiquettes se recouvrent (mesuré : 20 % au lieu de 5 % à h = 5, 260 lignes, 20 essais). Il est remplacé par un test de rotation (Langsrud
    2005) : sous H0, la moyenne et les `B` projections sur la base des cosinus (`small_sample`) sont des vecteurs gaussiens de même loi, donc
    toute rotation aléatoire de l'ensemble est aussi probable que l'observé ; la corrélation entre essais est gardée telle quelle.
    Rend `p_adjusted` (ordre des colonnes), `rejected`, `t`, `df`. NaN avec trop peu de blocs indépendants."""
    x = np.asarray(gains, dtype=float)
    T, N = x.shape
    b = cosine_count(T, h)
    if b < MIN_COSINES:
        return {"p_adjusted": np.full(N, _NAN), "rejected": np.zeros(N, dtype=bool), "t": np.full(N, _NAN), "df": b}
    grid = (np.arange(T) + 0.5) / T
    basis = np.vstack([np.full(T, 1 / math.sqrt(T)), math.sqrt(2.0 / T) * np.cos(np.pi * np.outer(np.arange(1, b + 1), grid))])
    q = basis @ x                                                    # ligne 0 : moyenne x racine(T) ; les autres : bruit seul
    total = (q ** 2).sum(axis=0)

    def student(first: np.ndarray) -> np.ndarray:
        return first / np.sqrt(np.maximum(total - first ** 2, 1e-300) / b)

    t = student(q[0])
    u = np.random.default_rng(seed).normal(size=(n_draws, b + 1))
    null = student(u / np.linalg.norm(u, axis=1, keepdims=True) @ q)
    order = np.argsort(-t, kind="stable")
    # maximum sur l'essai et tous ceux qui le suivent (moins bons) : la famille se réduit à chaque rejet
    tail_max = np.maximum.accumulate(null[:, order][:, ::-1], axis=1)[:, ::-1]
    adjusted = np.empty(N)
    adjusted[order] = np.maximum.accumulate((1 + (tail_max >= t[order]).sum(axis=0)) / (1 + n_draws))
    return {"p_adjusted": adjusted, "rejected": adjusted <= alpha, "t": t, "df": b}


# ------------------------------------------------------------------------------------------------ VS8 : décote de Harvey et Liu
def sharpe_haircut(sharpe: float, n_obs: int, n_trials: int) -> dict:
    """Harvey et Liu (2015), version de Bonferroni : le t du Sharpe PÉRIODIQUE devient une p-value, multipliée par le nombre d'essais, puis
    reconvertie en Sharpe. `{"sharpe", "p_value", "p_adjusted", "adjusted", "haircut"}` ; `haircut` : part du Sharpe perdue."""
    if not (np.isfinite(sharpe) and n_obs > 2):
        return {"sharpe": sharpe, "p_value": _NAN, "p_adjusted": _NAN, "adjusted": _NAN, "haircut": _NAN}
    p = float(2 * stats.t.sf(abs(sharpe) * math.sqrt(n_obs), n_obs - 1))
    p_adj = min(1.0, p * max(int(n_trials), 1))
    adjusted = float(np.sign(sharpe) * stats.t.isf(p_adj / 2, n_obs - 1) / math.sqrt(n_obs)) if p_adj < 1 else 0.0
    return {"sharpe": sharpe, "p_value": p, "p_adjusted": p_adj, "adjusted": adjusted, "haircut": 1 - adjusted / sharpe if sharpe else _NAN}


# ------------------------------------------------------------------------------------------------ VS11 : BH pondéré
def weighted_bh(p_values: dict, weights: dict, alpha: float = 0.10) -> dict:
    """Genovese, Roeder et Wasserman (2006) : BH sur `p / poids`, poids ramenés à une moyenne de 1. Les poids doivent être fixés SANS regarder les
    p-values testées, sinon la garantie tombe."""
    keys = [k for k, p in p_values.items() if np.isfinite(p)]
    w = np.array([float(weights[k]) for k in keys])
    w = w / w.mean() if len(w) else w
    scaled = {k: min(1.0, p_values[k] / wk) if wk > 0 else 1.0 for k, wk in zip(keys, w, strict=True)}
    return benjamini_hochberg(scaled, alpha)


# ------------------------------------------------------------------------------------------------ VS17 : dépense d'alpha
def obrien_fleming_bounds(fractions, alpha: float = 0.05) -> np.ndarray:
    """Seuils unilatéraux de z aux relectures successives (Lan et DeMets 1983, dépense de type O'Brien et Fleming). `fractions` : part de
    l'information acquise à chaque lecture, croissante, 1 à la dernière. La probabilité de franchir un seuil à une lecture quelconque sous H0
    vaut `alpha`."""
    t = np.asarray(fractions, dtype=float)
    spent = 2 * stats.norm.sf(stats.norm.isf(alpha / 2) / np.sqrt(t))
    grid = np.linspace(-8, 8, 1601)                                 # score S = z sqrt(t), densité des trajectoires encore en course
    dx = grid[1] - grid[0]
    bounds, density, last, used = [], None, 0.0, 0.0
    for tk, target in zip(t, spent, strict=True):
        step = math.sqrt(tk - last)
        if density is None:
            g = stats.norm.pdf(grid, 0, step)
        else:
            g = stats.norm.pdf(grid[:, None], grid[None, :], step) @ density * dx
        tail = np.cumsum(g[::-1])[::-1] * dx
        b = float(np.interp(-(target - used), -tail, grid))
        bounds.append(b / math.sqrt(tk))
        density, last, used = np.where(grid < b, g, 0.0), tk, target
    return np.array(bounds)


# ------------------------------------------------------------------------------------------------ VS18 : effet moyen d'un groupe d'actifs
def panel_auc(assets: list[dict], h: int = 1) -> dict:
    """AUC moyenne d'un groupe d'actifs et son intervalle à 95 %, sans supposer les actifs indépendants : ils partagent les mêmes dates de marché.
    `assets` : `[{"dates", "y", "p"}]`, dates croissantes. Les erreurs des AUC sont additionnées date par date, puis la variance de long terme de
    cette somme est jugée par la loi fixed-b. Rend `mean`, `se`, `ci`, `p_value` (bilatérale, H0 : 0,5), `k`, `design` = variance obtenue / variance
    si les actifs étaient indépendants."""
    dates = sorted({d for a in assets for d in a["dates"]})
    where = {d: i for i, d in enumerate(dates)}
    T, b = len(dates), cosine_count(len(dates), h)
    out = {"k": len(assets), "mean": _NAN, "se": _NAN, "ci": None, "p_value": _NAN, "design": _NAN}
    if not assets or b < MIN_COSINES:
        return out
    total, alone, aucs = np.zeros(T), 0.0, []
    for a in assets:
        auc, psi = auc_influence(a["y"], a["p"])
        row = np.zeros(T)
        row[[where[d] for d in a["dates"]]] = psi[0] / psi.shape[1] / len(assets)
        total += row
        alone += cosine_long_run_variance(row, b) * T
        aucs.append(float(auc[0]))
    var = cosine_long_run_variance(total, b) * T
    mean, se = float(np.mean(aucs)), math.sqrt(var)
    c = float(stats.t.ppf(0.975, b))
    return {**out, "mean": mean, "se": se, "ci": (mean - c * se, mean + c * se), "p_value": float(2 * stats.t.sf(abs(mean - 0.5) / se, b)),
            "design": var / alone}


# ------------------------------------------------------------------------------------------------ VS25 : contrôle négatif
def control_labels(rng: np.random.Generator, n: int, h: int, up_rate: float) -> np.ndarray:
    """Direction (0/1) d'une marche aléatoire tirée après coup, donc sans lien possible avec les variables, avec le recouvrement de `h` lignes et le
    taux de hausse attendu de la vraie cible. À passer dans la chaîne de tests avec les VRAIES prédictions : tout rejet est une fausse alerte."""
    c = np.concatenate([[0.0], np.cumsum(rng.normal(size=n + h))])
    move = (c[h:h + n] - c[:n]) / math.sqrt(h)
    return (move < stats.norm.ppf(np.clip(up_rate, 0.01, 0.99))).astype(float)
