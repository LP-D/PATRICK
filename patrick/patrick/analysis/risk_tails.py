"""VaR et perte extrême (ES) par d'autres voies que la simulation historique filtrée (lot 6 des 200 idées quant, ADR 0066).

* `gpd_fit`, `evt_forecasts`       : valeurs extrêmes conditionnelles (McNeil et Frey 2000) (RM1) ;
* `threshold_scan`                 : choix du seuil par tests d'Anderson-Darling et règle ForwardStop (Bader, Yan et Zhang 2018) (RM2) ;
* `caviar_fit`, `caviar_forecasts` : le quantile suit sa propre récurrence (Engle et Manganelli 2004) (RM3) ;
* `fz_fit`, `fz_forecasts`         : VaR et ES estimées ensemble par le score de Fissler et Ziegel (Patton, Ziegel et Chen 2019) (RM4) ;
* `expectile`, `filtered_expectile` : expectile, mesure de risque cohérente et jugeable (RM8).

Fonctions pures : des rendements (décimaux, pertes négatives) en entrée. Les VaR et ES rendues sont des pertes positives. Toute prévision est
de longueur n + 1 : la case t ne connaît que les rendements d'avant t, la dernière est pour demain. NaN tant que l'historique manque.
"""
from __future__ import annotations

import math
from collections.abc import Callable
from functools import lru_cache

import numpy as np

from patrick.analysis.risk_measures import loss_quantile
from patrick.core.lazy import lazy_module

optimize = lazy_module("scipy.optimize")
signal = lazy_module("scipy.signal")

MIN_EXCESS = 30                 # dépassements de seuil nécessaires pour ajuster une loi de Pareto
XI_MAX = 0.95                   # au-delà, la perte moyenne au-delà de la VaR n'est plus finie en pratique


def _clean(x) -> np.ndarray:
    r = np.asarray(x, dtype=float)
    return r[np.isfinite(r)]


# ----------------------------------------------------------------------------------------------- valeurs extrêmes (RM1)
def gpd_fit(excess) -> tuple[np.ndarray, np.ndarray]:
    """Forme ξ et échelle β d'une loi de Pareto généralisée, par l'estimateur de Zhang et Stephens (2009), sur le dernier axe.

    Moyenne pondérée par la vraisemblance profilée : ni optimiseur, ni échec de convergence, et des milliers de fenêtres à la fois. ξ > 0 :
    queue épaisse (1/ξ : nombre de moments finis) ; ξ = 0 : queue exponentielle."""
    x = np.sort(np.asarray(excess, dtype=float), axis=-1)
    n = x.shape[-1]
    if n < MIN_EXCESS:
        raise ValueError(f"{n} dépassements du seuil : il en faut au moins {MIN_EXCESS} pour ajuster une loi de Pareto.")
    if not (np.isfinite(x).all() and (x[..., 0] >= 0).all() and (x[..., -1] > 0).all()):
        raise ValueError("Les dépassements doivent être finis, positifs, et pas tous nuls.")
    m = 20 + int(math.sqrt(n))
    grid = 1.0 - np.sqrt(m / (np.arange(1, m + 1) - 0.5))
    quartile = np.maximum(x[..., int(n / 4 + 0.5) - 1], 1e-12 * x[..., -1])
    theta = 1.0 / x[..., -1:] + grid / (3.0 * quartile[..., None])                                       # … × m
    k = np.stack([np.log1p(-theta[..., [j]] * x).mean(axis=-1) for j in range(m)], axis=-1)
    loglik = n * (np.log(-theta / k) - k - 1.0)
    w = np.exp(loglik - loglik.max(axis=-1, keepdims=True))
    t = (theta * w).sum(axis=-1) / w.sum(axis=-1)
    xi = np.log1p(-t[..., None] * x).mean(axis=-1)
    return xi, -xi / t


def _tail_var_es(u, xi, beta, share, p: float) -> tuple[np.ndarray, np.ndarray]:
    """Quantile et perte moyenne au-delà, d'après une queue de Pareto posée sur le seuil `u` dépassé avec la fréquence `share` > p."""
    xi = np.minimum(np.where(np.abs(xi) < 1e-9, 1e-9, xi), XI_MAX)
    var = u + beta / xi * ((p / share) ** (-xi) - 1.0)
    return var, (var + beta - xi * u) / (1.0 - xi)


def evt_var_es(losses, level: float = 0.99, threshold: float = 0.10) -> dict:
    """VaR et ES d'un échantillon de pertes : loi de Pareto sur la part `threshold` la plus haute. `threshold` doit dépasser 1 - `level`."""
    x = np.sort(_clean(losses))
    k = int(len(x) * threshold)
    if 1.0 - level >= threshold - 1e-12:
        raise ValueError("Le seuil doit laisser au-dessus de lui plus de pertes que la probabilité de la VaR demandée.")
    if k < MIN_EXCESS:
        raise ValueError(f"{k} pertes au-delà du seuil : il en faut {MIN_EXCESS}, soit {math.ceil(MIN_EXCESS / threshold)} jours.")
    u = x[-k - 1]
    xi, beta = gpd_fit(x[-k:] - u)
    var, es = _tail_var_es(u, xi, beta, k / len(x), 1.0 - level)
    return {"var": float(var), "es": float(es), "xi": float(xi), "beta": float(beta), "u": float(u), "n_tail": k, "n": len(x)}


def evt_forecasts(returns, sigma, level: float = 0.99, window: int = 1000, threshold: float = 0.10) -> dict[str, np.ndarray]:
    """VaR et ES de chaque jour (McNeil et Frey 2000) : rendements divisés par leur volatilité prévue, loi de Pareto sur la queue des `window`
    derniers, puis remise à l'échelle de la volatilité du jour. Même `sigma` que `risk_measures.filtered_var` : seule la queue change."""
    r, s = np.asarray(returns, dtype=float), np.asarray(sigma, dtype=float)
    n, k, p = len(r), int(window * threshold), 1.0 - level
    if p >= threshold - 1e-12 or k < MIN_EXCESS:
        raise ValueError(f"Fenêtre de {window} jours et seuil de {threshold:.0%} : {k} pertes, il en faut {MIN_EXCESS} et plus que {p:.0%}.")
    var, es = np.full(n + 1, np.nan), np.full(n + 1, np.nan)
    if n < window:
        return {"var": var, "es": es}
    z = -np.where(s[:n] > 0, r / np.where(s[:n] > 0, s[:n], 1.0), np.nan)
    past = np.lib.stride_tricks.sliding_window_view(z, window)
    for lo in range(0, len(past), 512):
        block = past[lo:lo + 512]
        ok = np.isfinite(block).all(axis=1)
        if not ok.any():
            continue
        top = np.sort(np.partition(block[ok], window - k - 1, axis=1)[:, window - k - 1:], axis=1)
        u = top[:, 0]
        xi, beta = gpd_fit(top[:, 1:] - u[:, None])
        q, e = _tail_var_es(u, xi, beta, k / window, p)
        at = window + lo + np.flatnonzero(ok)
        var[at], es[at] = np.maximum(q, 0.0) * s[at], np.maximum(e, 0.0) * s[at]
    return {"var": var, "es": es}


# --------------------------------------------------------------------------------------------------- choix du seuil (RM2)
SCAN = (0.20, 0.175, 0.15, 0.125, 0.10, 0.075, 0.05)          # part des pertes au-dessus du seuil, du seuil le plus bas au plus haut
_XI_GRID = (-0.3, -0.1, 0.1, 0.3, 0.5, 0.8)
_N_NULL = 2000


def _anderson_darling(excess: np.ndarray, xi, beta) -> np.ndarray:
    x = np.sort(excess, axis=-1)
    n = x.shape[-1]
    xi = np.where(np.abs(xi) < 1e-9, 1e-9, xi)[..., None]
    base = np.maximum(1.0 + xi * x / np.asarray(beta)[..., None], 1e-300)
    sf = np.clip(base ** (-1.0 / xi), 1e-12, 1.0 - 1e-12)
    i = np.arange(1, n + 1)
    return -n - ((2 * i - 1) * (np.log1p(-sf) + np.log(sf[..., ::-1]))).sum(axis=-1) / n


@lru_cache(maxsize=16)
def _null_statistics(n: int) -> np.ndarray:
    """Loi de la statistique quand la loi de Pareto est juste mais ses paramètres estimés, pour chaque ξ de la grille (tirages triés)."""
    u = np.random.default_rng(0).random((_N_NULL, n))
    out = np.empty((len(_XI_GRID), _N_NULL))
    for j, xi in enumerate(_XI_GRID):
        x = (u ** (-xi) - 1.0) / xi
        out[j] = np.sort(_anderson_darling(x, *gpd_fit(x)))
    return out


def gpd_pvalue(excess) -> float:
    """p du test d'Anderson-Darling « ces dépassements suivent une loi de Pareto généralisée », paramètres estimés. Loi nulle simulée : elle ne
    dépend que de ξ, interpolé entre les valeurs de la grille, et peu de la taille, arrondie à 25 près."""
    x = np.asarray(excess, dtype=float)
    xi, beta = gpd_fit(x)
    stat = _anderson_darling(x, xi, beta)
    null = _null_statistics(int(np.clip(round(len(x) / 25) * 25, MIN_EXCESS, 200)))
    ps = [(1 + (_N_NULL - np.searchsorted(row, stat))) / (1 + _N_NULL) for row in null]
    return float(np.interp(xi, _XI_GRID, ps))


def threshold_scan(losses, shares=SCAN, alpha: float = 0.10) -> dict:
    """Seuil le plus bas qui laisse une queue compatible avec une loi de Pareto.

    Un test par seuil, du plus bas au plus haut, puis ForwardStop (G'Sell et al. 2016) : les seuils rejetés sont les premiers de la liste, avec
    un taux de fausses découvertes d'au plus `alpha`. `share` : None si tous sont rejetés (aucun seuil ne convient)."""
    x = np.sort(_clean(losses))
    ks = [int(len(x) * s) for s in shares]
    if min(ks) < MIN_EXCESS:
        raise ValueError(f"{min(ks)} pertes au-delà du seuil le plus haut : il en faut {MIN_EXCESS}, soit {math.ceil(MIN_EXCESS / min(shares))} jours.")
    ps = np.array([gpd_pvalue(x[-k:] - x[-k - 1]) for k in ks])
    stop = np.cumsum(-np.log1p(-np.minimum(ps, 1 - 1e-12))) / np.arange(1, len(ps) + 1)
    rejected = np.flatnonzero(stop <= alpha)
    first = int(rejected[-1]) + 1 if len(rejected) else 0
    return {"share": shares[first] if first < len(shares) else None, "rejected": first, "pvalues": ps.tolist(), "shares": list(shares)}


# ----------------------------------------------------------------------------------------------------------- CAViaR (RM3)
CAVIAR = ("sav", "asymmetric")


def _lagged(first: float, drive: np.ndarray, decay: float) -> np.ndarray:
    """x_0 = `first`, x_(t+1) = `decay`·x_t + drive_t : longueur n + 1."""
    return np.asarray(signal.lfilter([1.0], [1.0, -decay], np.concatenate([[first], drive])))


def caviar_path(returns, params, kind: str = "sav", start: float | None = None, level: float = 0.95) -> np.ndarray:
    """VaR de chaque jour (longueur n + 1). `sav` : V_t = ω + β·V_(t-1) + a·|r_(t-1)| ; `asymmetric` : a⁺ sur les hausses, a⁻ sur les baisses."""
    r = np.asarray(returns, dtype=float)
    omega, beta, *a = params
    drive = omega + (a[0] * np.abs(r) if kind == "sav" else a[0] * np.maximum(r, 0.0) + a[1] * np.maximum(-r, 0.0))
    v0 = start if start is not None else max(0.0, -float(loss_quantile(r[:300], level)))
    return _lagged(v0, drive, beta)


def caviar_fit(returns, level: float = 0.95, kind: str = "sav", start=None) -> dict:
    """Paramètres qui minimisent la perte de quantile. `start` : paramètres d'un ajustement voisin, essayés en premier."""
    if kind not in CAVIAR:
        raise ValueError(f"Forme inconnue : {kind!r} ({CAVIAR}).")
    r, p = _clean(returns), 1.0 - level
    if len(r) * p < 10 or len(r) < 300:
        raise ValueError(f"{len(r)} jours : il en faut {max(300, math.ceil(10 / p))} pour estimer un quantile à {level:.0%}.")
    scale = float(np.std(r))
    if scale == 0:
        raise ValueError("Rendements constants : pas de quantile à modéliser.")
    x = r / scale
    v0 = max(0.0, -float(loss_quantile(x[:300], level)))

    def objective(b) -> float:
        if not 0.0 <= b[1] < 0.999 or min(b[2:]) < -0.5:
            return 1e6
        q = -caviar_path(x, b, kind, v0)[:-1]
        return float(((p - (x < q)) * (x - q)).mean())

    c = -float(loss_quantile(x, level))
    news = [(0.05, 0.90), (0.15, 0.80), (0.10, 0.70)]
    starts = [[c * (1 - b) - a * c * 0.5, b] + ([a * c] if kind == "sav" else [a * c * 0.3, a * c * 1.7]) for a, b in news]
    if start is not None:
        starts = [[start[0] / scale, *start[1:]], starts[0]]
    best = min((optimize.minimize(objective, s, method="Nelder-Mead", options={"maxiter": 600, "xatol": 1e-4, "fatol": 1e-7}) for s in starts),
               key=lambda res: res.fun)
    params = [float(best.x[0]) * scale, *map(float, best.x[1:])]
    var = caviar_path(r, params, kind, v0 * scale)[:-1]
    beyond = (r < -var) & (var > 0)
    ratio = float((-r[beyond] / var[beyond]).mean()) if beyond.sum() >= 5 else 1.25
    return {"params": params, "kind": kind, "level": level, "start": v0 * scale, "es_ratio": max(1.0, ratio), "loss": float(best.fun) * scale,
            "converged": bool(best.success), "n": len(r)}


def _walk(returns, fit: Callable, path: Callable, min_train: int, refit: int) -> dict[str, np.ndarray]:
    """Prévisions hors échantillon : tous les `refit` jours, ajuste sur tout le passé, puis déroule la récurrence sur les jours suivants."""
    r = np.asarray(returns, dtype=float)
    n, params = len(r), None
    var, es = np.full(n + 1, np.nan), np.full(n + 1, np.nan)
    for t0 in range(min_train, n + 1, refit):
        t1 = min(t0 + refit, n + 1)
        params = fit(r[:t0], params)
        v, e = path(r[:t1 - 1], params)
        var[t0:t1], es[t0:t1] = np.maximum(v[t0:t1], 0.0), np.maximum(e[t0:t1], 0.0)
    return {"var": var, "es": es}


def caviar_forecasts(returns, level: float = 0.95, kind: str = "sav", min_train: int = 1000, refit: int = 250) -> dict[str, np.ndarray]:
    """VaR CAViaR hors échantillon ; ES = VaR × rapport moyen perte / VaR des dépassements passés (CAViaR ne modélise que le quantile)."""
    def path(r, f):
        v = caviar_path(r, f["params"], kind, f["start"])
        return v, v * f["es_ratio"]
    return _walk(returns, lambda r, prev: caviar_fit(r, level, kind, prev and prev["params"]), path, min_train, refit)


# --------------------------------------------------------------------------------- VaR et ES conjointes, score FZ (RM4)
FZ_MODELS = ("garch_fz", "gas_1f")


def _fz_path(r: np.ndarray, params, model: str, p: float, h0: float) -> tuple[np.ndarray, np.ndarray]:
    """(VaR, ES) positives, longueur n + 1. a > b > 0 : VaR et ES par unité d'échelle.

    `garch_fz` : l'échelle suit un GARCH(1,1) de constante fixée (h = 1 - β - γ·m… laissé libre par a et b) ;
    `gas_1f`   : le logarithme de l'échelle avance selon la dérivée du score (modèle GAS à un facteur de l'article)."""
    beta, gamma, v, extra = params
    e = v + extra
    if model == "garch_fz":
        h = _lagged(h0, (1.0 - beta) * h0 + gamma * (r * r - h0), beta)
        s = np.sqrt(np.maximum(h, 1e-12))
        return v * s, e * s
    k, out = 0.0, np.empty(len(r) + 1)
    root = math.sqrt(h0)
    for t, y in enumerate(r.tolist()):
        out[t] = k
        s = math.exp(k) * root
        hit = -y / (p * e * s) if y < -v * s else 0.0                                         # espérance 1 si VaR et ES sont justes
        k = min(4.0, max(-4.0, beta * k + gamma * (hit - 1.0)))
    out[-1] = k
    s = np.exp(out) * root
    return v * s, e * s


def fz_fit(returns, level: float = 0.95, model: str = "garch_fz", start=None) -> dict:
    """Paramètres (β, γ, VaR et ES par unité d'échelle) qui minimisent le score de Fissler et Ziegel moyen."""
    if model not in FZ_MODELS:
        raise ValueError(f"Modèle inconnu : {model!r} ({FZ_MODELS}).")
    from patrick.analysis.risk_backtests import fz_loss
    r, p = _clean(returns), 1.0 - level
    if len(r) * p < 10 or len(r) < 500:
        raise ValueError(f"{len(r)} jours : il en faut {max(500, math.ceil(10 / p))} pour estimer VaR et ES à {level:.0%}.")
    h0 = float(np.mean(r * r))
    if h0 == 0:
        raise ValueError("Rendements nuls : pas de risque à modéliser.")

    def objective(b) -> float:
        if not (0.0 <= b[0] < 0.9999 and 0.0 <= b[1] < 0.5 and b[2] > 0.05 and b[3] > 0.01):
            return 1e6
        if model == "garch_fz" and b[1] > b[0] + 0.2:
            return 1e6
        v, e = _fz_path(r, b, model, p, h0)
        return float(fz_loss(r, v[:-1], e[:-1], level).mean())

    q = -float(loss_quantile(r, level)) / math.sqrt(h0)
    guess = [0.97, 0.08] if model == "garch_fz" else [0.98, 0.02]
    starts = [[*guess, q, 0.4 * q]] if start is None else [list(start)]
    best = min((optimize.minimize(objective, s, method="Nelder-Mead", options={"maxiter": 500, "xatol": 1e-4, "fatol": 1e-6}) for s in starts),
               key=lambda res: res.fun)
    return {"params": [float(v) for v in best.x], "model": model, "level": level, "h0": h0, "loss": float(best.fun), "converged": bool(best.success), "n": len(r)}


def fz_forecasts(returns, level: float = 0.95, model: str = "garch_fz", min_train: int = 1000, refit: int = 250) -> dict[str, np.ndarray]:
    return _walk(returns, lambda r, prev: fz_fit(r, level, model, prev and prev["params"]),
                 lambda r, f: _fz_path(r, f["params"], model, 1.0 - level, f["h0"]), min_train, refit)


# --------------------------------------------------------------------------------------------------------- expectiles (RM8)
NORMAL_TAU = {0.95: 0.0123873, 0.975: 0.0047735, 0.99: 0.0014524}     # expectile égal à la VaR de ce niveau pour une loi normale


def expectile(returns, tau: float, axis: int = -1, tol: float = 1e-12) -> np.ndarray:
    """Expectile : le point e où τ·E[(r - e)⁺] = (1 - τ)·E[(e - r)⁺]. Contrairement à la VaR il voit la taille des pertes extrêmes ; contrairement
    à l'ES il se juge seul (Ziegel 2016). -e est une mesure cohérente si τ ≤ 1/2. Point fixe des moindres carrés asymétriques."""
    if not 0.0 < tau < 1.0:
        raise ValueError("τ doit être strictement entre 0 et 1.")
    x = np.moveaxis(np.asarray(returns, dtype=float), axis, -1)
    if x.shape[-1] < 2:
        raise ValueError("Il faut au moins deux rendements.")
    e = x.mean(axis=-1, keepdims=True)
    for _ in range(200):
        w = np.where(x < e, 1.0 - tau, tau)
        new = (w * x).sum(axis=-1, keepdims=True) / w.sum(axis=-1, keepdims=True)
        done = np.max(np.abs(new - e)) <= tol
        e = new
        if done:
            break
    return e[..., 0]


def expectile_loss(returns, risk, tau: float) -> np.ndarray:
    """Score de l'expectile annoncé -`risk` : minimal en moyenne pour le vrai expectile. Plus bas = mieux."""
    d = np.asarray(returns, dtype=float) + np.asarray(risk, dtype=float)
    return np.where(d < 0, 1.0 - tau, tau) * d * d


def filtered_expectile(returns, sigma, tau: float = NORMAL_TAU[0.99], window: int = 250) -> np.ndarray:
    """Expectile de chaque jour (perte positive, longueur n + 1), avec la même mise à l'échelle que la VaR filtrée."""
    r, s = np.asarray(returns, dtype=float), np.asarray(sigma, dtype=float)
    n, out = len(r), np.full(len(r) + 1, np.nan)
    if n < window:
        return out
    z = np.where(s[:n] > 0, r / np.where(s[:n] > 0, s[:n], 1.0), np.nan)
    past = np.lib.stride_tricks.sliding_window_view(z, window)
    ok = np.isfinite(past).all(axis=1)
    at = window + np.flatnonzero(ok)
    out[at] = np.maximum(0.0, -expectile(past[ok], tau, tol=1e-9)) * s[at]
    return out
