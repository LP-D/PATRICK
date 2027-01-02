"""Mesures de risque complémentaires de la page `/risque`, sans accès aux données : des rendements et des poids en entrée, des nombres en sortie.

* `var_es_intervals`     : intervalle bootstrap de la VaR et de l'ES (AM9) ;
* `es_contributions`     : part de chaque ligne dans la perte moyenne au-delà de la VaR (QT5) ;
* `effective_bets`       : nombre effectif de paris (QT7) ;
* `correlation_intervals`: intervalle bootstrap de chaque corrélation (RP12) ;
* `correlation_regimes`  : corrélations en période calme et agitée (AF8) ;
* `filtered_var`         : VaR historique remise à l'échelle de la volatilité du jour (IM9), avec EWMA ou GARCH comme volatilité (QT3).
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

EWMA_LAMBDA = 0.94                          # RiskMetrics (1996), rendements journaliers : aucun paramètre estimé


def loss_quantile(r: np.ndarray, level: float, axis=None):
    """Quantile bas de rang (n + 1)·p. Avec cette définition, le rendement suivant passe dessous avec la probabilité p exactement si les
    rendements sont échangeables ; l'interpolation par défaut de numpy donnerait 1,4 % de dépassements au lieu de 1 % sur 250 jours."""
    return np.quantile(r, 1.0 - level, axis=axis, method="weibull")


# ------------------------------------------------------------------------------------------------------- intervalles (AM9)
BOOT_BLOCK = 10


def var_es_intervals(returns, level: float = 0.95, n: int = 1000, block: int = BOOT_BLOCK, seed: int = 0) -> dict:
    """Intervalle à 95 % (percentiles) de la VaR et de l'ES historiques à un jour, par bootstrap de blocs stationnaires.

    `tail` : nombre de jours au-delà de la VaR. Sous `MIN_TAIL` jours, l'intervalle ne peut pas être juste (il ne peut pas dépasser la pire
    journée observée) : il n'est pas donné. Couverture mesurée : voir `tests/analysis/test_risk_measures.py`."""
    from patrick.strategylab.robustness import stationary_bootstrap

    r = np.asarray(returns, dtype=float)
    r = r[np.isfinite(r)]
    expected = len(r) * (1.0 - level)
    out: dict = {"level": level, "n": n, "block": block, "tail": round(expected, 1), "min_tail": MIN_TAIL, "var": None, "es": None}
    if expected < MIN_TAIL:
        return out
    paths = r[stationary_bootstrap(r, n, block, seed)]
    q = loss_quantile(paths, level, axis=1)
    beyond = paths <= q[:, None]
    es = -(paths * beyond).sum(axis=1) / np.maximum(beyond.sum(axis=1), 1)
    for key, draws in (("var", -q), ("es", es)):
        lo, hi = np.percentile(draws, [2.5, 97.5])
        out[key] = {"lo": max(0.0, float(lo)), "hi": max(0.0, float(hi))}
    return out


MIN_TAIL = 10


# ---------------------------------------------------------------------------------------------------- contributions (QT5)
def es_contributions(returns: pd.DataFrame, weights: dict[str, float], level: float = 0.95) -> dict[str, dict]:
    """Part de chaque ligne dans la perte moyenne au-delà de la VaR (Tasche 1999) : moyenne de -w_i·r_i sur les jours où le portefeuille est
    au-delà de sa VaR. La somme vaut exactement l'ES historique à un jour ; une part négative amortit les pires journées."""
    contrib = returns.to_numpy() * np.array([weights[c] for c in returns.columns])
    port = contrib.sum(axis=1)
    tail = port <= loss_quantile(port, level)
    if not tail.any():
        return {}
    by_line = -contrib[tail].mean(axis=0)
    total = float(by_line.sum())
    return {c: {"es": float(v), "es_share": float(v) / total if total > 0 else None} for c, v in zip(returns.columns, by_line, strict=True)}


# ------------------------------------------------------------------------------------------------ nombre de paris (QT7)
def effective_bets(weights, cov) -> dict | None:
    """Nombre effectif de paris, deux lectures.

    * `entropy` (Meucci 2009) : la variance du portefeuille est répartie sur les composantes principales, indépendantes entre elles ; le nombre
      est l'exponentielle de l'entropie de ces parts. 1 : tout le risque vient d'une seule composante.
    * `diversification` : carré du ratio de diversification (Choueifaty et Coignard 2008), (somme des w·σ)² / variance. Il vaut N pour N lignes
      indépendantes de même risque et 1 pour des lignes parfaitement corrélées, sans dépendre d'une base.

    Les deux sont donnés parce que l'entropie saute : pour deux lignes de même volatilité elle passe de 2 à 1 dès que la corrélation quitte
    zéro, même à 0,01. Les deux supposent des poids positifs."""
    w, C = np.asarray(weights, dtype=float), np.asarray(cov, dtype=float)
    var = float(w @ C @ w)
    if var <= 0:
        return None
    vals, vecs = np.linalg.eigh(C)
    p = np.clip((vecs.T @ w) ** 2 * np.clip(vals, 0, None) / var, 0, None)
    p = p[p > 1e-15] / p.sum()
    return {"entropy": float(np.exp(-(p * np.log(p)).sum())), "diversification": float((w @ np.sqrt(np.diag(C))) ** 2 / var), "n": int((np.abs(w) > 0).sum()),
            "first_share": float(p.max())}


# ------------------------------------------------------------------------------------------- volatilité et VaR filtrée (IM9, QT3)
def ewma_vol(returns, lam: float = EWMA_LAMBDA, warm: int = 30) -> np.ndarray:
    """Volatilité de chaque jour t connue la veille : h_t = λ·h_(t-1) + (1-λ)·r²_(t-1). Longueur n + 1, la dernière valeur est celle de demain.
    NaN pendant les `warm` premiers jours, qui servent à l'amorcer."""
    r = np.asarray(returns, dtype=float)
    out = np.full(len(r) + 1, np.nan)
    if len(r) <= warm:
        return out
    h = float(np.mean(r[:warm] ** 2))
    out[warm] = math.sqrt(h)
    for t in range(warm, len(r)):
        h = lam * h + (1 - lam) * r[t] ** 2
        out[t + 1] = math.sqrt(h)
    return out


def filtered_var(returns, sigma, level: float = 0.95, window: int = 250) -> dict[str, np.ndarray]:
    """Simulation historique filtrée (Hull et White 1998 ; Barone-Adesi, Giannopoulos et Vosper 1999).

    Les `window` rendements passés sont divisés par leur volatilité prévue (`sigma`, connue la veille, longueur n + 1), leur quantile est pris,
    puis multiplié par la volatilité prévue du jour. Renvoie `var` et `es` (pertes positives, longueur n + 1 : la dernière est pour demain)."""
    r, s = np.asarray(returns, dtype=float), np.asarray(sigma, dtype=float)
    n = len(r)
    var, es = np.full(n + 1, np.nan), np.full(n + 1, np.nan)
    z = np.where(s[:n] > 0, r / np.where(s[:n] > 0, s[:n], 1.0), np.nan)
    if n >= window:
        past = np.lib.stride_tricks.sliding_window_view(z, window)            # ligne i : z des jours i … i + window - 1, pour le jour i + window
        for lo in range(0, len(past), 4096):
            block = past[lo:lo + 4096]
            q = loss_quantile(block, level, axis=1)
            beyond = block <= q[:, None]
            mean = np.where(beyond, block, 0.0).sum(axis=1) / np.maximum(beyond.sum(axis=1), 1)
            at = slice(window + lo, window + lo + len(block))
            var[at], es[at] = np.maximum(0.0, -q) * s[at], np.maximum(0.0, -mean) * s[at]
    return {"var": var, "es": es}


# ------------------------------------------------------------------------------------------- incertitude des corrélations (RP12)
def correlation_intervals(returns: pd.DataFrame, n: int = 400, block: int = BOOT_BLOCK, seed: int = 0) -> dict:
    """Intervalle à 95 % de chaque corrélation (`lo`, `hi`, matrices), par blocs de jours consécutifs tirés ensemble pour toutes les lignes.

    La formule de Fisher suppose des rendements gaussiens et indépendants : sur des rendements réels, dont les grands mouvements se groupent, elle
    donne un intervalle trop étroit."""
    from patrick.strategylab.robustness import stationary_bootstrap

    X = returns.to_numpy(dtype=float)
    with np.errstate(invalid="ignore", divide="ignore"):
        draws = np.array([np.corrcoef(X[i].T) for i in stationary_bootstrap(X[:, 0], n, block, seed)]).reshape(n, X.shape[1], X.shape[1])
    lo, hi = np.nanpercentile(draws, [2.5, 97.5], axis=0)
    return {"lo": lo.tolist(), "hi": hi.tolist(), "n": len(X)}


# ---------------------------------------------------------------------------------------------- corrélations par régime (AF8)
CALM, STRESSED = 0.5, 0.8                   # période calme : moitié la moins volatile ; agitée : cinquième le plus volatil
MIN_REGIME_DAYS = 60


def correlation_regimes(returns: pd.DataFrame, weights: dict[str, float]) -> dict:
    """Corrélations des jours calmes et des jours agités, sur tout l'historique commun.

    Un jour est classé d'après la volatilité du portefeuille connue LA VEILLE. Trier sur les rendements du jour (les pires journées) gonflerait
    la corrélation mécaniquement, même entre des séries dont le lien ne change jamais (Boyer, Gibson et Loretan 1999)."""
    port = returns.to_numpy() @ np.array([weights[c] for c in returns.columns])
    vol = ewma_vol(port)[:-1]
    known = np.isfinite(vol)
    if known.sum() * (1 - STRESSED) < MIN_REGIME_DAYS or returns.shape[1] < 2:
        return {"available": False, "n": int(known.sum()), "needed": round(MIN_REGIME_DAYS / (1 - STRESSED))}
    low, high = np.quantile(vol[known], [CALM, STRESSED])
    out: dict = {"available": True, "symbols": list(returns.columns), "start": str(returns.index[0].date()), "end": str(returns.index[-1].date())}
    draws = []
    for key, mask in (("calm", known & (vol <= low)), ("stressed", known & (vol >= high))):
        days = returns.to_numpy()[mask]
        corr = np.corrcoef(days.T)
        draws.append(_mean_correlation_draws(days))
        out[key] = {"n": int(mask.sum()), "values": corr.tolist(), "mean": _mean_off_diagonal(corr), "vol": float(np.std(port[mask], ddof=1) * math.sqrt(252))}
    lo, hi = np.nanpercentile(draws[1] - draws[0], [2.5, 97.5])
    out["gap_ci"] = {"lo": float(lo), "hi": float(hi)}
    return out


def _mean_off_diagonal(corr: np.ndarray) -> float:
    return float(np.nanmean(corr[np.triu_indices(len(corr), 1)]))


def _mean_correlation_draws(days: np.ndarray, n: int = 300) -> np.ndarray:
    """Corrélation moyenne de `n` échantillons tirés par blocs parmi les jours d'un régime."""
    from patrick.strategylab.robustness import stationary_bootstrap
    return np.array([_mean_off_diagonal(np.corrcoef(days[i].T)) for i in stationary_bootstrap(days[:, 0], n, BOOT_BLOCK, 0)])
