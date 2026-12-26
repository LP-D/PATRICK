"""Contrôle d'une stratégie : SX16 (validation croisée combinatoire purgée des réglages), SX17 (marchés synthétiques), SX19 (règle d'arrêt en
réel), SX23 (demi-vie d'un signal), SX25 (stops, avec correction des essais multiples)."""
from __future__ import annotations

import math
from collections.abc import Callable

import numpy as np
import pandas as pd

from patrick.core.perf import TRADING_DAYS as TD
from patrick.strategylab.robustness import stationary_bootstrap



def sharpe(x: np.ndarray, axis: int = -1) -> np.ndarray:
    sd = x.std(axis=axis, ddof=1)
    return np.where(sd > 0, x.mean(axis=axis) / np.where(sd > 0, sd, 1.0), np.nan) * math.sqrt(TD)


# ---------------------------------------------------------------------------------------------------------------- SX16
def purged_combinatorial(returns: pd.DataFrame, n_groups: int = 8, k_test: int = 2, purge: int = 5, embargo: int = 252) -> dict:
    """Choix du meilleur réglage (Sharpe) sur chaque combinaison de tranches d'entraînement, mesure sur les tranches tenues à part, puis reconstitution
    des trajectoires hors échantillon. `purge` séances ôtées avant une tranche de test ; `embargo` après (fenêtre la plus longue des signaux)."""
    from patrick.validation.cpcv import all_combinations, path_assignment
    R = returns.to_numpy(dtype=float)
    blocks = np.array_split(np.arange(len(R)), n_groups)
    combos = all_combinations(n_groups, k_test)
    chosen = []
    for combo in combos:
        train = np.ones(len(R), dtype=bool)
        for g in combo:
            a, b = blocks[g][0], blocks[g][-1]
            train[max(a - purge, 0):b + 1 + embargo] = False
        chosen.append(int(np.nanargmax(np.nan_to_num(sharpe(R[train], axis=0), nan=-np.inf))) if train.sum() > TD else -1)
    paths = []
    for pairs in path_assignment(n_groups, k_test).values():
        paths.append(np.concatenate([R[blocks[g], chosen[c]] if chosen[c] >= 0 else np.zeros(len(blocks[g])) for g, c in sorted(pairs)]))
    best = int(np.nanargmax(sharpe(R, axis=0)))
    return {"paths": sharpe(np.array(paths)), "in_sample_best": float(sharpe(R, axis=0)[best]), "best": returns.columns[best],
            "chosen": pd.Series([returns.columns[c] if c >= 0 else None for c in chosen]).value_counts().to_dict(), "median_setting": float(np.nanmedian(sharpe(R, axis=0)))}


# ---------------------------------------------------------------------------------------------------------------- SX17
def synthetic_closes(close: pd.DataFrame, n: int, mean_block: int = 126, seed: int = 17):
    """`n` marchés rejoués : les MÊMES dates sont tirées par blocs pour tous les instruments (corrélations du jour et queues gardées). Un bloc de 126
    séances en moyenne casse les tendances plus longues : le résultat est prudent pour un suivi de tendance."""
    r = close.pct_change(fill_method=None).iloc[1:].dropna()
    draws = stationary_bootstrap(r.iloc[:, 0].to_numpy(), n, mean_block, seed)
    values = r.to_numpy()
    for idx in draws:
        yield pd.DataFrame(100 * np.cumprod(1 + values[idx], axis=0), index=r.index, columns=r.columns)


def synthetic_distribution(close: pd.DataFrame, strategy: Callable[[pd.DataFrame], pd.Series], reference: Callable[[pd.DataFrame], pd.Series],
                           n: int = 200, mean_block: int = 126, seed: int = 17) -> pd.DataFrame:
    """Une ligne par marché : Sharpe et pire repli de la stratégie, Sharpe de la référence."""
    rows = []
    for c in synthetic_closes(close, n, mean_block, seed):
        s, b = strategy(c).to_numpy(dtype=float), reference(c).to_numpy(dtype=float)
        eq = np.cumprod(1 + s)
        peak = np.maximum.accumulate(np.concatenate([[1.0], eq]))[1:]
        rows.append({"sharpe": float(sharpe(s)), "max_dd": float((eq / peak - 1).min()), "reference": float(sharpe(b))})
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------------------------------------------- SX19
def cusum_alarm(live: np.ndarray, expected_mean: float, expected_sd: float, drift: float, threshold: float) -> int | None:
    """Première séance où la somme cumulée des déficits (en écarts types du backtest, moins `drift`) dépasse `threshold`."""
    z = (np.asarray(live, dtype=float) - expected_mean) / expected_sd
    c = 0.0
    for t, v in enumerate(z):
        c = max(0.0, c - v - drift)
        if c > threshold:
            return t
    return None


def _peaks(z: np.ndarray, drift: float) -> np.ndarray:
    """Plus haut niveau du CUSUM de chaque trajectoire (lignes)."""
    c, top = np.zeros(len(z)), np.zeros(len(z))
    for t in range(z.shape[1]):
        c = np.maximum(0.0, c - z[:, t] - drift)
        top = np.maximum(top, c)
    return top


def calibrate_cusum(backtest: np.ndarray, years: float = 3.0, false_alarm: float = 0.10, lost_sharpe: float = 1.0, n: int = 2000, mean_block: int = 20,
                    seed: int = 19) -> dict:
    """Seuil tel qu'une stratégie CONFORME à son backtest ne soit arrêtée à tort que `false_alarm` fois sur 1 en `years` ans, d'après des rejeux par
    blocs du backtest. `drift` : la moitié de la perte de Sharpe à détecter (choix optimal de Page). Rend aussi la puissance quand elle est perdue."""
    r = np.asarray(backtest, dtype=float)
    mean, sd = float(r.mean()), float(r.std(ddof=1))
    lost = lost_sharpe / math.sqrt(TD)
    z = (r - mean) / sd
    paths = z[stationary_bootstrap(z, n, mean_block, seed, length=int(years * TD))]
    threshold = float(np.quantile(_peaks(paths, lost / 2), 1 - false_alarm))
    fresh = z[stationary_bootstrap(z, n, mean_block, seed + 1, length=int(years * TD))]
    return {"mean": mean, "sd": sd, "drift": lost / 2, "threshold": threshold, "false_alarm": float((_peaks(fresh, lost / 2) > threshold).mean()),
            "power": float((_peaks(fresh - lost, lost / 2) > threshold).mean()), "years": years, "lost_sharpe": lost_sharpe}


# ---------------------------------------------------------------------------------------------------------------- SX23
def information_by_age(score: pd.DataFrame, close: pd.DataFrame, ages=(1, 2, 3, 5, 10, 21, 42, 63, 126), start=None) -> pd.DataFrame:
    """Corrélation de rang entre le signal de t et le rendement de la SEULE séance t + 1 + âge (exécution le lendemain), moyenne sur les séances."""
    r = close.pct_change(fill_method=None)
    ranks = score.rank(axis=1)
    rows = []
    for k in ages:
        ic: pd.Series = ranks.corrwith(r.shift(-1 - k).where(score.notna()).rank(axis=1), axis=1)
        ic = (ic.loc[pd.Timestamp(start):] if start else ic).dropna()
        rows.append({"age": k, "ic": float(ic.mean()), "se": float(ic.std() / math.sqrt(max(len(ic), 1))), "days": len(ic)})
    return pd.DataFrame(rows).set_index("age")


def half_life(table: pd.DataFrame) -> float | None:
    """Demi-vie de ic(âge) = a exp(-âge / tau) par moindres carrés pondérés. None si l'IC de départ n'est pas distinct de zéro (|t| < 3) : la
    demi-vie d'un signal absent n'existe pas. Infini si elle dépasse le dernier âge mesuré : la courbe est plate, le chiffre serait inventé."""
    from scipy.optimize import curve_fit
    age, ic, se = table.index.to_numpy(dtype=float), table["ic"].to_numpy(), np.maximum(table["se"].to_numpy(), 1e-9)
    first = slice(0, 3)
    w = 1 / se[first] ** 2
    if abs(float((ic[first] * w).sum() / math.sqrt(w.sum()))) < 3:
        return None
    try:
        (_, tau), _ = curve_fit(lambda x, a, tau: a * np.exp(-x / tau), age, ic, p0=(ic[0], 20.0), sigma=se, bounds=([-1, 0.1], [1, 5000]))
    except RuntimeError:
        return None
    life = float(tau * math.log(2))
    return life if life <= age[-1] else math.inf


# ---------------------------------------------------------------------------------------------------------------- SX25
def best_of_many(variants: pd.DataFrame, base: pd.Series, n: int = 2000, mean_block: int = 20, seed: int = 25) -> pd.DataFrame:
    """Écart de Sharpe de chaque variante avec la base et valeur p corrigée du nombre de variantes : loi du MAXIMUM des écarts studentisés, mêmes dates
    tirées pour toutes (Romano et Wolf, 2005, première étape). Unilatéral : la variante fait-elle mieux ?

    Taille mesurée le 26/12/2026 (9 variantes sans apport, 500 séances, 400 mondes, seuil de 5 %) : 4,5 % avec des blocs de 5 séances, 7,7 % avec des
    blocs de 20 ; 8 % sur 5 000 séances et 100 mondes (blocs de 20)."""
    X = np.column_stack([base.to_numpy(dtype=float), variants.to_numpy(dtype=float)])
    if not np.isfinite(X).all():
        raise ValueError("Séries incomplètes : alignez les dates avant la comparaison.")
    s = sharpe(X, axis=0)
    gap = s[1:] - s[0]
    idx = stationary_bootstrap(X[:, 0], n, mean_block, seed)
    draws = np.empty((n, X.shape[1]))
    for i in range(n):
        draws[i] = sharpe(X[idx[i]], axis=0)
    boot = draws[:, 1:] - draws[:, :1]
    se = np.maximum(boot.std(axis=0, ddof=1), 1e-12)
    top = ((boot - gap) / se).max(axis=1)
    p = [(1 + int((top >= g / e).sum())) / (n + 1) for g, e in zip(gap, se, strict=True)]
    single = [(1 + int((((boot[:, j] - gap[j]) / se[j]) >= gap[j] / se[j]).sum())) / (n + 1) for j in range(len(gap))]
    return pd.DataFrame({"sharpe": s[1:], "gap": gap, "p_single": single, "p_corrected": p}, index=variants.columns)
