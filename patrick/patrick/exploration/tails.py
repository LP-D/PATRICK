"""Indice de queue de Hill, avec choix du seuil et intervalle (QT50 des 300 idées).

L'indice α dit à quelle vitesse les valeurs extrêmes se raréfient : P(|perte| > x) décroît comme x^(-α). Les moments d'ordre supérieur à α
sont infinis : sous 4, la kurtosis d'un échantillon ne converge vers rien. Estimateur de Hill (1975) sur les k plus grandes valeurs.

Choix de k : trop petit, l'estimation est du bruit ; trop grand, elle mord sur le centre de la loi, où elle est biaisée. On retient le k qui
rend la queue ajustée la plus proche de la queue observée (distance de Kolmogorov-Smirnov, Clauset, Shalizi et Newman 2009).

Biais : même au meilleur seuil, Hill sous-estime α quand la loi n'est une puissance qu'à l'infini (Student : 3,4 lu pour 5 vrai). Huisman,
Koedijk, Kool et Palm (2001) remarquent que 1/α(k) varie à peu près en ligne droite avec k : l'ordonnée à l'origine de cette droite donne une
estimation presque sans biais, au prix d'une dispersion plus forte. C'est l'estimation retenue (`alpha`) ; celle du seuil choisi est `hill`.

Intervalle : hill ± z hill/racine(k) suppose des dates indépendantes, un seuil fixé d'avance et aucun biais, trois hypothèses fausses ici. Celui qui
accompagne `alpha` vient d'un bootstrap par blocs (la volatilité groupée est gardée). Annoncé à 95 %, il contient la vraie valeur moins souvent
que cela : taux mesurés dans `test_tails.py` et donnés dans le cours.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from patrick.econometrics.sample_size import MINIMUM, require

SIDES = ("lower", "upper", "both")
MIN_K = 20
MAX_SHARE = 0.15                # la queue ne dépasse jamais 15 % de l'échantillon
GRID = 40
REPLICATIONS = 300
BLOCK = 20
LEVEL = 0.95
MAX_OBS = 5000
CORRECTED_SHARE = 0.10          # part de la queue sur laquelle la droite de Huisman est ajustée


def hill(sorted_desc: np.ndarray, k: int) -> float:
    """α de Hill sur les `k` plus grandes valeurs (tableau positif trié en décroissant), seuil = la (k+1)-ième."""
    logs = np.log(sorted_desc[:k + 1])
    gap = float(logs[:k].mean() - logs[k])
    return 1.0 / gap if gap > 0 else float("nan")


def _grid(n: int) -> np.ndarray:
    top = max(MIN_K + 1, int(MAX_SHARE * n))
    return np.unique(np.linspace(MIN_K, top, GRID).astype(int))


def choose_threshold(sorted_desc: np.ndarray) -> tuple[int, float, float]:
    """`(k, α, distance)` du seuil qui minimise l'écart entre la queue observée et la loi de Pareto ajustée."""
    logs = np.log(sorted_desc)
    cum = np.cumsum(logs)
    best = (0, float("nan"), float("inf"))
    for k in _grid(len(sorted_desc)):
        gap = cum[k - 1] / k - logs[k]
        if gap <= 0:
            continue
        alpha = 1.0 / gap
        model = np.exp(-alpha * (logs[:k] - logs[k]))          # P(X > x_i) dans la loi ajustée ; observée : (i-1)/k à i/k
        rank = np.arange(1, k + 1) / k
        dist = float(np.maximum(np.abs(model - rank), np.abs(model - rank + 1.0 / k)).max())
        if dist < best[2]:
            best = (int(k), float(alpha), dist)
    return best


def corrected_alpha(sorted_desc: np.ndarray) -> float:
    """α de Huisman et al. : régression pondérée (poids k) de 1/α(k) sur k, lue en k = 0. `inf` si l'ordonnée à l'origine n'est pas positive (la
    queue ne se distingue pas d'une queue fine)."""
    top = max(MIN_K, int(CORRECTED_SHARE * len(sorted_desc)))
    logs = np.log(sorted_desc[:top + 1])
    k = np.arange(1, top + 1, dtype=float)
    gamma = np.cumsum(logs[:top]) / k - logs[1:]
    mean_k, mean_g = float((k * k).sum() / k.sum()), float((k * gamma).sum() / k.sum())
    slope = float((k * (k - mean_k) * (gamma - mean_g)).sum() / (k * (k - mean_k) ** 2).sum())
    intercept = mean_g - slope * mean_k
    return 1.0 / intercept if intercept > 0 else float("inf")


def _side(x: np.ndarray, side: str) -> np.ndarray:
    v = -x if side == "lower" else (x if side == "upper" else np.abs(x))
    return np.sort(v[v > 0])[::-1]


def _bootstrap(x: np.ndarray, side: str, reps: int, seed: int) -> np.ndarray:
    n, rng = len(x), np.random.default_rng(seed)
    blocks = math.ceil(n / BLOCK)
    out = []
    for _ in range(reps):
        starts = rng.integers(0, n, blocks)
        sample = x[((starts[:, None] + np.arange(BLOCK)) % n).ravel()[:n]]
        tail = _side(sample, side)
        if len(tail) > MIN_K + 1:
            out.append(corrected_alpha(tail))
    return np.asarray(out)


def tail_index(returns: pd.Series, side: str = "lower", *, reps: int = REPLICATIONS, level: float = LEVEL, seed: int = 0) -> dict:
    """Indice de queue des baisses (`lower`), des hausses (`upper`) ou des deux ensemble (`both`), avec l'intervalle par blocs et, à titre de
    comparaison, l'intervalle classique."""
    if side not in SIDES:
        raise ValueError("queue inconnue (lower, upper ou both)")
    r = pd.Series(returns).replace([np.inf, -np.inf], np.nan).dropna()
    require(len(r), MINIMUM["tail_index"], "un indice de queue")
    x = r.to_numpy(dtype=float)[-MAX_OBS:]
    tail = _side(x - np.median(x), side)
    if len(tail) <= MIN_K + 1 or len(np.unique(tail)) <= MIN_K:
        raise ValueError("Trop peu de valeurs différentes dans cette queue pour estimer un indice.")
    k, raw, dist = choose_threshold(tail)
    alpha = corrected_alpha(tail)
    draws = _bootstrap(x - np.median(x), side, reps, seed)
    # `nearest` : des tirages infinis (queue fine) ne doivent pas être interpolés
    low, high = np.quantile(draws, [(1 - level) / 2, (1 + level) / 2], method="nearest") if len(draws) >= reps // 2 else (None, None)
    half = 1.959964 * raw / math.sqrt(k)
    verdict = "unknown" if low is None else ("heavy" if high < 4 else ("light" if low > 4 else "uncertain"))
    from patrick.exploration.studies import clean

    return clean({"side": side, "n_obs": len(x), "k": k, "share": k / len(x), "threshold": float(tail[k]), "hill": raw, "alpha": alpha, "ks_distance": dist,
                  "low": low, "high": high, "level": level, "unbounded": high is not None and not math.isfinite(high),
                  "classic_low": raw - half, "classic_high": raw + half, "reps": len(draws),
                  "verdict": verdict})


def tail_table(returns: pd.DataFrame, *, reps: int = 200) -> dict:
    """Indice de queue de chaque actif, baisses et hausses ; un actif sans queue exploitable garde sa ligne avec la raison."""
    rows = []
    for name in returns.columns:
        for side in ("lower", "upper"):
            try:
                rows.append({"symbol": str(name), **tail_index(returns[name], side, reps=reps)})
            except ValueError as exc:
                rows.append({"symbol": str(name), "side": side, "error": str(exc)})
    return {"rows": rows, "n_obs": len(returns), "level": LEVEL}
