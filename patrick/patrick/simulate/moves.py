"""Tailles de hausse et de baisse à l'horizon d'un modèle, mesurées sur l'historique AVANT une date (paquet 3 des 200 idées).

Une P(hausse) n'est pas une espérance de rendement : il faut savoir combien rapporte une hausse et combien coûte une baisse. Sur un
actif dont les hausses sont plus petites et plus fréquentes que les baisses (un indice actions), supposer les deux égales surestime
l'espérance des signaux haussiers. Ici : rendements à `horizon` jours de bourse, moyenne des positifs (`up`), moyenne des valeurs
absolues des négatifs (`down`), variance (`var`), sur les seules dates antérieures à `before` (rien du segment simulé).

Servent :
- au Kelly continu du simulateur (I10) : f* = μ/σ², μ = p·up − (1 − p)·down ;
- au seuil de décision par les coûts (I47) : un long rapporte en espérance p·up − (1 − p)·down − coût, positif dès que
  p ≥ (coût + down) / (up + down) ;
- aux vues de Black-Litterman (C45, `tracking/black_litterman.py`).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

MIN_MOVES = 20


def horizon_returns(prices: pd.Series, horizon: int) -> pd.Series:
    """Rendements à `horizon` barres, datés de leur DÉBUT ; ne garde que les fenêtres entièrement connues."""
    p = prices.astype(float).dropna()
    return (p.shift(-int(horizon)) / p - 1.0).dropna()


def move_sizes(prices: pd.Series, horizon: int, before=None, lookback: int | None = None) -> dict | None:
    """`{"up", "down", "var", "n"}` des rendements à `horizon` barres dont la fenêtre ENTIÈRE précède `before` (exclue), sur les
    `lookback` dernières fenêtres si donné. `None` sous `MIN_MOVES` fenêtres ou sans hausse ou sans baisse."""
    p = prices.astype(float).dropna()
    if before is not None:
        p = p[p.index < pd.Timestamp(before)]
    r = horizon_returns(p, horizon)
    if lookback is not None:
        r = r.iloc[-int(lookback):]
    ups, downs = r[r > 0], r[r < 0]
    if len(r) < MIN_MOVES or ups.empty or downs.empty:
        return None
    return {"up": float(ups.mean()), "down": float(-downs.mean()), "var": float(r.var(ddof=1)), "n": len(r)}


def expected_return(p_up, sizes: dict):
    """Espérance du rendement à l'horizon d'une position longue, sachant P(hausse) = `p_up`."""
    p = np.asarray(p_up, dtype=float)
    return p * sizes["up"] - (1.0 - p) * sizes["down"]


def cost_thresholds(sizes: dict, round_trip_cost: float) -> tuple[float, float]:
    """(seuil long, seuil court) en P(hausse) : long si p ≥ (c + down)/(up + down), court si p ≤ (down − c)/(up + down) — l'espérance
    nette du coût aller-retour `c` (en fraction du notionnel) est alors positive. Bornés à [0, 1]."""
    total = sizes["up"] + sizes["down"]
    long_thr = (round_trip_cost + sizes["down"]) / total
    short_thr = (sizes["down"] - round_trip_cost) / total
    return float(np.clip(long_thr, 0.0, 1.0)), float(np.clip(short_thr, 0.0, 1.0))
