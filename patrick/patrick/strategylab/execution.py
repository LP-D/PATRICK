"""Exécution (lot 8, `docs/research/quant-8-strategies-2026-12-26.md`) : rotation partielle vers la cible (SX22) et écart d'exécution (SX24)."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd


# ---------------------------------------------------------------------------------------------------------------- SX22
def trading_rate(cost_to_risk: float, discount: float = 0.0) -> float:
    """Part de l'écart à la cible négociée chaque séance (Gârleanu et Pedersen, 2013, coût quadratique lambda x Sigma) ; `cost_to_risk` = lambda / gamma,
    `discount` : actualisation par séance."""
    g, lam, k = 1.0, cost_to_risk, 1 - discount
    b = g * k + lam * discount
    a = (-b + math.sqrt(b ** 2 + 4 * g * lam * k ** 2)) / (2 * k)
    return a / lam


def aim_shrinkage(decay: float, cost_to_risk: float, discount: float = 0.0) -> float:
    """Poids d'un signal qui s'oublie à la vitesse `decay` par séance dans le portefeuille visé : 1 / (1 + decay x a / gamma)."""
    return 1 / (1 + decay * trading_rate(cost_to_risk, discount) * cost_to_risk)


def signal_decay(signal: pd.DataFrame, until=None) -> float:
    """Vitesse d'oubli par séance : 1 - autocorrélation d'ordre 1, tous instruments confondus, sur les seules dates avant `until`."""
    s = signal if until is None else signal[signal.index < pd.Timestamp(until)]
    x, y = s.shift(1).to_numpy().ravel(), s.to_numpy().ravel()
    ok = np.isfinite(x) & np.isfinite(y)
    return float(1 - (x[ok] @ y[ok]) / (x[ok] @ x[ok]))


def partial_trading(targets: list[pd.DataFrame], decays: list[float], cost_to_risk: float) -> pd.DataFrame:
    """Portefeuille visé (chaque signal réduit selon son oubli), rejoint à vitesse constante. `targets` : un portefeuille de même échelle par signal."""
    aim = pd.DataFrame(0.0, index=targets[0].index, columns=targets[0].columns)
    for t, d in zip(targets, decays, strict=True):
        aim += t.fillna(0.0) * aim_shrinkage(d, cost_to_risk) / len(targets)
    rate = trading_rate(cost_to_risk)
    return pd.DataFrame(aim.ewm(alpha=rate, adjust=False).mean())


# ---------------------------------------------------------------------------------------------------------------- SX24
def shortfall(weights: pd.DataFrame, open_: pd.DataFrame, close: pd.DataFrame, min_order: float = 1e-4) -> pd.DataFrame:
    """Écart d'exécution en points de base, pondéré par la taille des ordres, une ligne par date de décision : du cours du signal (clôture t) à
    l'ouverture de t + 1 (`to_open`) puis à la clôture de t + 1 (`to_close`). Positif : le cours a bougé CONTRE l'ordre. Hors frais."""
    decided = weights.dropna(how="all").fillna(0.0)
    order = decided.diff().iloc[1:]
    order = order.where(order.abs() > min_order, 0.0)
    cols = list(weights.columns)
    rows = {}
    for name, px in (("to_open", open_[cols]), ("to_close", close[cols])):
        move = (px.shift(-1) / close[cols] - 1).reindex(order.index)
        size = order.abs().where(move.notna(), 0.0).sum(axis=1)
        rows[name] = (order * move).sum(axis=1).div(size.where(size > 0)) * 1e4
    return pd.DataFrame(rows).dropna()
