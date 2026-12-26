"""Exécution : SX20 (ordre étalé), SX21 (zone sans transaction), SX22 (rotation partielle vers la cible), SX24 (écart d'exécution)."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd


# ---------------------------------------------------------------------------------------------------------------- SX20
def almgren_chriss(shares: float, periods: int, sigma: float, eta: float, gamma: float, risk_aversion: float) -> dict:
    """Trajectoire optimale en `periods` tranches (Almgren et Chriss, 2000) : `sigma` et impacts en devise par titre et par tranche, impact temporaire
    `eta` x vitesse, permanent `gamma` x quantité. Rend quantités restantes, coût attendu et variance."""
    eta_ = eta - gamma / 2
    if eta_ <= 0:
        raise ValueError("L'impact temporaire doit dépasser la moitié de l'impact permanent.")
    kappa = math.acosh(1 + risk_aversion * sigma ** 2 / eta_ / 2)
    j = np.arange(periods + 1)
    left = shares * (np.sinh(kappa * (periods - j)) / math.sinh(kappa * periods) if kappa > 1e-9 else 1 - j / periods)
    n = -np.diff(left)
    return {"left": left, "trades": n, "cost": float(gamma * shares ** 2 / 2 + eta_ * (n ** 2).sum()), "variance": float(sigma ** 2 * (left[1:] ** 2).sum()),
            "half_life": math.log(2) / kappa if kappa > 1e-9 else math.inf}


def optimal_days(order_value: float, daily_value: float, sigma_daily: float, aversion: float = 1.0, impact: float = 1.0) -> dict:
    """Durée (séances) d'une exécution à vitesse constante qui minimise impact + `aversion` x écart type du prix obtenu. Impact en racine :
    `impact` x sigma x sqrt(part du volume). Forme fermée : T* = impact x sqrt(3 x part) / aversion. Dans ce modèle la volatilité multiplie les deux
    termes : elle change le COÛT, pas la durée ; seule la taille relative au volume change la durée."""
    share = order_value / daily_value
    days = impact * math.sqrt(3 * share) / aversion
    impact_cost = impact * sigma_daily * math.sqrt(share / days)
    risk = sigma_daily * math.sqrt(days / 3)
    return {"share": share, "days": days, "impact_bp": impact_cost * 1e4, "risk_bp": risk * 1e4}


# ---------------------------------------------------------------------------------------------------------------- SX21
def no_trade_half_width(target: pd.DataFrame | float, fee: float, risk_aversion: float):
    """Demi-largeur de la zone sans transaction, développement pour de petits frais (Janeček et Shreve, 2004) :
    (3 / (2 g) x p² (1 - p)² x frais)^(1/3), actif par actif (les corrélations sont ignorées)."""
    return (1.5 / risk_aversion * (target * (1 - target)) ** 2 * fee) ** (1 / 3)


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
    aim = sum((t.fillna(0.0) * aim_shrinkage(d, cost_to_risk) for t, d in zip(targets, decays, strict=True)), 0 * targets[0].fillna(0.0)) / len(targets)
    rate = trading_rate(cost_to_risk)
    return aim.ewm(alpha=rate, adjust=False).mean()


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
