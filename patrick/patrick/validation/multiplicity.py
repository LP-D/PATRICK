"""Beaucoup de tests, un seul verdict (lot 1 des idées quant du 26/12/2026 : VS2, VS8 à VS12, VS17 à VS21 ; ADR 0061).

Complète `fdr.py` (Benjamini-Hochberg), `dsr.py` et `pbo.py`. Fonctions pures, sans base. Aucune ne change une règle de décision."""
from __future__ import annotations

import math
from itertools import combinations

import numpy as np

from patrick.core.lazy import lazy_module
from patrick.validation.fdr import benjamini_hochberg
from patrick.validation.small_sample import MIN_COSINES, cosine_count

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


# ------------------------------------------------------------------------------------------------ VS9 : probabilité de talent
def talent_posterior(effect, se, n_iter: int = 500) -> dict:
    """Mélange à deux groupes ajusté par EM sur tous les champions : sans talent (effet vrai 0, part `pi0`) ou avec (effet vrai de loi N(mu, tau²)).
    `effect` : AUC - 0,5 ; `se` : erreur-type. Rend `p_talent` = P(effet vrai > 0 | effet mesuré), `pi0`, `mu`, `tau`."""
    x, s = np.asarray(effect, dtype=float), np.asarray(se, dtype=float)
    pi0, mu, tau2 = 0.5, max(float(np.average(x, weights=s ** -2)), 1e-3), max(float(np.var(x) - np.mean(s ** 2)), 1e-5)
    f0 = stats.norm.pdf(x, 0, s)
    w = np.full(len(x), 0.5)
    for _ in range(n_iter):
        f1 = stats.norm.pdf(x, mu, np.sqrt(s ** 2 + tau2))
        w = (1 - pi0) * f1 / (pi0 * f0 + (1 - pi0) * f1)
        shrink = tau2 / (tau2 + s ** 2)
        m, v = mu + shrink * (x - mu), shrink * s ** 2
        new = (1 - w.mean(), float((w * m).sum() / w.sum()), max(float((w * (v + (m - mu) ** 2)).sum() / w.sum()), 1e-8))
        done = max(abs(new[0] - pi0), abs(new[1] - mu)) < 1e-7
        pi0, mu, tau2 = float(np.clip(new[0], 1e-4, 1 - 1e-4)), new[1], new[2]
        if done:
            break
    shrink = tau2 / (tau2 + s ** 2)
    m, v = mu + shrink * (x - mu), np.maximum(shrink * s ** 2, 1e-16)
    return {"p_talent": w * stats.norm.sf(0, m, np.sqrt(v)), "pi0": pi0, "mu": mu, "tau": math.sqrt(tau2)}


# ------------------------------------------------------------------------------------------------ VS10 : taux local de fausses découvertes
def local_fdr(z, empirical_null: bool = False, bins: int = 60, degree: int = 5) -> dict:
    """Efron (2004) : P(aucun effet | z) = pi0 f0(z) / f(z), pour des z unilatéraux (grand = bon). `f` : régression de Poisson polynomiale sur
    l'histogramme (méthode de Lindsey). `empirical_null` : centre et largeur de f0 lus sur la moitié centrale des z au lieu de N(0, 1)."""
    z = np.asarray(z, dtype=float)
    n = len(z)
    mu0, sd0 = 0.0, 1.0
    if empirical_null:
        q25, q50, q75 = np.quantile(z, [0.25, 0.5, 0.75])
        mu0, sd0 = float(q50), float((q75 - q25) / 1.349)
    counts, edges = np.histogram(z, bins=bins)
    mid, width = (edges[1:] + edges[:-1]) / 2, edges[1] - edges[0]
    c, scale = mid.mean(), mid.std()
    X = np.vander((mid - c) / scale, degree + 1)
    beta = np.linalg.lstsq(X, np.log(counts + 0.5), rcond=None)[0]
    for _ in range(100):                                            # Newton de la régression de Poisson
        lam = np.exp(np.clip(X @ beta, -30, 30))
        step = np.linalg.lstsq(X.T @ (X * lam[:, None]), X.T @ (counts - lam), rcond=None)[0]
        beta = beta + step
        if np.abs(step).max() < 1e-8:
            break
    f = np.exp(np.clip(np.vander((z - c) / scale, degree + 1) @ beta, -30, 30)) / (n * width)
    # pi0 : part des z sous le centre du nul, où un effet positif ne se trouve presque jamais
    pi0 = min(1.0, float((z <= mu0).mean() * 2))
    lfdr = np.minimum(1.0, pi0 * stats.norm.pdf(z, mu0, sd0) / np.maximum(f, 1e-300))
    return {"lfdr": np.where(z <= mu0, 1.0, lfdr), "pi0": pi0, "null_mean": mu0, "null_sd": sd0}


# ------------------------------------------------------------------------------------------------ VS11, VS12 : BH pondéré, BH hiérarchique
def weighted_bh(p_values: dict, weights: dict, alpha: float = 0.10) -> dict:
    """Genovese, Roeder et Wasserman (2006) : BH sur `p / poids`, poids ramenés à une moyenne de 1. Les poids doivent être fixés SANS regarder les
    p-values testées, sinon la garantie tombe."""
    keys = [k for k, p in p_values.items() if np.isfinite(p)]
    w = np.array([float(weights[k]) for k in keys])
    w = w / w.mean() if len(w) else w
    scaled = {k: min(1.0, p_values[k] / wk) if wk > 0 else 1.0 for k, wk in zip(keys, w, strict=True)}
    return benjamini_hochberg(scaled, alpha)


def hierarchical_bh(p_values: dict, alpha: float = 0.10) -> dict:
    """Benjamini et Bogomolov (2014) : clés `(cible, horizon)`. D'abord les cibles (BH sur la p-value de Simes de leurs horizons), puis, dans chacune
    des R cibles retenues sur m, BH au niveau `alpha R / m`. Rend `{"targets", "selected"}`."""
    groups: dict = {}
    for (target, horizon), p in p_values.items():
        if np.isfinite(p):
            groups.setdefault(target, {})[(target, horizon)] = p
    simes = {t: min(p * len(g) / (i + 1) for i, p in enumerate(sorted(g.values()))) for t, g in groups.items()}
    kept = [t for t, r in benjamini_hochberg(simes, alpha)["results"].items() if r["significant"]]
    level = alpha * len(kept) / len(groups) if groups else alpha
    selected = [k for t in kept for k, r in benjamini_hochberg(groups[t], level)["results"].items() if r["significant"]]
    return {"targets": sorted(kept), "selected": selected}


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


# ------------------------------------------------------------------------------------------------ VS18 : méta-analyse
def random_effects(effect, se) -> dict:
    """Effets aléatoires (DerSimonian et Laird) avec l'intervalle de Hartung, Knapp, Sidik et Jonkman. `mean`, `ci` (95 %), `p_value`, `tau`
    (dispersion des vrais effets), `i2` (part de la dispersion observée qui n'est pas du bruit), `prediction` (où tomberait un nouvel actif)."""
    x, s = np.asarray(effect, dtype=float), np.asarray(se, dtype=float)
    k = len(x)
    if k < 3:
        return {"k": k, "mean": _NAN, "ci": None, "p_value": _NAN, "tau": _NAN, "i2": _NAN, "prediction": None}
    w = s ** -2
    fixed = (w * x).sum() / w.sum()
    q = float((w * (x - fixed) ** 2).sum())
    tau2 = max(0.0, (q - (k - 1)) / (w.sum() - (w ** 2).sum() / w.sum()))
    w = 1 / (s ** 2 + tau2)
    mean = float((w * x).sum() / w.sum())
    # jamais plus étroit que l'intervalle classique (recommandation de Cochrane) : facteur borné à 1
    sem = math.sqrt(max(1.0, float((w * (x - mean) ** 2).sum()) / (k - 1)) / w.sum())
    c = float(stats.t.ppf(0.975, k - 1))
    half = float(stats.t.ppf(0.975, max(k - 2, 1))) * math.sqrt(tau2 + sem ** 2)
    return {"k": k, "mean": mean, "ci": (mean - c * sem, mean + c * sem), "p_value": float(2 * stats.t.sf(abs(mean) / sem, k - 1)),
            "tau": math.sqrt(tau2), "i2": max(0.0, 1 - (k - 1) / q) if q > 0 else 0.0, "prediction": (mean - half, mean + half)}


def panel_auc(assets: list[dict], h: int = 1) -> dict:
    """AUC moyenne d'un groupe d'actifs et son intervalle à 95 %, sans supposer les actifs indépendants : ils partagent les mêmes dates de marché.
    `assets` : `[{"dates", "y", "p"}]`, dates croissantes. Les erreurs des AUC sont additionnées date par date, puis la variance de long terme de
    cette somme est jugée par la loi fixed-b. Rend `mean`, `se`, `ci`, `p_value` (bilatérale, H0 : 0,5), `k`, `design` = variance obtenue / variance
    si les actifs étaient indépendants."""
    from patrick.validation.small_sample import auc_influence, cosine_long_run_variance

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


# ------------------------------------------------------------------------------------------------ VS19 : holdout réutilisable
class Thresholdout:
    """Holdout réutilisable de Dwork et al. (2015) : rend la mesure d'entraînement tant qu'elle s'accorde au holdout à un seuil bruité près, sinon la
    mesure du holdout, bruitée. `budget` : nombre de désaccords avant de ne plus répondre (None)."""

    def __init__(self, threshold: float, sigma: float, budget: int, seed: int = 0):
        self.threshold, self.sigma, self.budget = threshold, sigma, budget
        self.rng = np.random.default_rng(seed)
        self._gate = threshold + self.rng.laplace(scale=2 * sigma)

    def query(self, train_value: float, holdout_value: float) -> float | None:
        if self.budget <= 0:
            return None
        if abs(holdout_value - train_value) > self._gate + self.rng.laplace(scale=4 * self.sigma):
            self.budget -= 1
            self._gate = self.threshold + self.rng.laplace(scale=2 * self.sigma)
            return holdout_value + self.rng.laplace(scale=self.sigma)
        return train_value


# ------------------------------------------------------------------------------------------------ VS20 : borne de Rademacher
def rademacher_bound(scores, delta: float = 0.05, n_draws: int = 2000, seed: int = 0) -> dict:
    """Borne inférieure simultanée sur la vraie moyenne de chaque essai : `moyenne - 2 R - 3 c sqrt(ln(2 / delta) / 2T)`, `R` complexité de Rademacher
    empirique de la famille, `c` étendue des scores. `scores` : T blocs indépendants x N essais."""
    x = np.asarray(scores, dtype=float)
    T = x.shape[0]
    signs = np.random.default_rng(seed).choice((1.0, -1.0), size=(n_draws, T))
    complexity = float((signs @ (x - x.mean(axis=0)) / T).max(axis=1).mean())
    spread = 3 * float(np.ptp(x)) * math.sqrt(math.log(2 / delta) / (2 * T))
    return {"complexity": complexity, "deviation": spread, "lower": x.mean(axis=0) - 2 * complexity - spread}


# ------------------------------------------------------------------------------------------------ VS21 : dégradation CSCV
def cscv_degradation(perf_matrix, chance: float = 0.5) -> dict | None:
    """Mêmes partitions que `pbo.compute_pbo` (blocs en deux moitiés). `slope` : pente de la performance hors échantillon du gagnant sur sa performance
    en échantillon ; `prob_loss` : part des partitions où le gagnant finit sous `chance` ; `shrinkage` : perte moyenne entre les deux."""
    from patrick.validation.pbo import finite_trials

    m = finite_trials(np.asarray(perf_matrix, dtype=float))
    if m.shape[1] % 2:
        m = m[:, 1:]
    n_trials, blocks = m.shape
    if n_trials < 2 or blocks < 4:
        return None
    ins, oos = [], []
    for half in combinations(range(blocks), blocks // 2):
        rest = [b for b in range(blocks) if b not in half]
        a = m[:, list(half)].mean(axis=1)
        best = int(np.argmax(a))
        ins.append(a[best])
        oos.append(m[best, rest].mean())
    x, y = np.array(ins), np.array(oos)
    slope = float(np.cov(x, y, ddof=0)[0, 1] / x.var()) if x.var() > 0 else _NAN
    return {"slope": slope, "prob_loss": float((y < chance).mean()), "shrinkage": float((x - y).mean()), "n": len(x)}
