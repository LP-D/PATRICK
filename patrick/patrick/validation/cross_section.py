"""Note « entre actifs » : un score classe-t-il, le même jour, les actifs qui vont monter devant ceux qui vont baisser ? (ADR 0060)

Une AUC par jour, sur tous les actifs notés ce jour-là, puis la moyenne des jours. Comme elle ne compare jamais deux dates, elle n'a pas le biais des
fenêtres courtes (`validation/pooled_signal.py`) et une hausse générale du marché n'y compte pas. Deux scores se comparent sur les mêmes
jours et les mêmes actifs, par blocs de jours consécutifs : les étiquettes sur h jours se recouvrent, les jours ne sont pas indépendants."""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.core.lazy import lazy_module

_scipy_stats = lazy_module("scipy.stats")

MIN_ASSETS = 100            # actifs notés le même jour en dessous desquels le jour ne compte pas
MIN_SIDE = 10               # hausses, et baisses, nécessaires ce jour-là
MIN_BLOCK = 5               # séances par bloc, au moins (une semaine)
MIN_BLOCKS = 6              # blocs en dessous desquels aucun intervalle n'est donné


def daily_auc(day, score, up, min_assets: int = MIN_ASSETS, min_side: int = MIN_SIDE) -> pd.Series:
    """AUC de chaque jour (index = jour, trié) ; les égalités comptent pour moitié. Les jours trop peu fournis sont absents."""
    d = pd.DataFrame({"day": np.asarray(day), "s": np.asarray(score, dtype=float), "up": np.asarray(up, dtype=float)}).dropna()
    d["r"] = d.groupby("day")["s"].rank() * d["up"]
    g = d.groupby("day").agg(n=("up", "size"), n1=("up", "sum"), r=("r", "sum"))
    g = g[(g.n >= min_assets) & (g.n1 >= min_side) & (g.n - g.n1 >= min_side)]
    return (g.r - g.n1 * (g.n1 + 1) / 2) / (g.n1 * (g.n - g.n1))


def block_interval(daily: pd.Series, horizon: int) -> tuple[float, float] | None:
    """Intervalle à 95 % de la moyenne d'une série quotidienne, par blocs d'au moins `horizon` séances ; None sous `MIN_BLOCKS` blocs."""
    size = max(MIN_BLOCK, int(horizon))
    k = len(daily) // size
    if k < MIN_BLOCKS:
        return None
    means = np.array([block.mean() for block in np.array_split(daily.sort_index().to_numpy(), k)])
    half = float(_scipy_stats.t.ppf(0.975, k - 1) * means.std(ddof=1) / np.sqrt(k))
    return float(daily.mean()) - half, float(daily.mean()) + half


def compare(frame: pd.DataFrame, horizon: int, columns: list[str], reference: str, min_assets: int = MIN_ASSETS, min_side: int = MIN_SIDE) -> dict | None:
    """`frame` : `day`, `up` (0/1) et une colonne par score. Toutes les notes portent sur les mêmes lignes (celles où chaque score existe).
    `{n_days, n_assets, auc: {colonne: AUC moyenne}, gain: {colonne: {diff, interval}}}`, le gain étant l'écart à `reference`."""
    d = frame.dropna(subset=["up", *columns])
    daily = pd.DataFrame({c: daily_auc(d["day"], d[c], d["up"], min_assets, min_side) for c in columns})
    if daily.empty:
        return None
    out = {"n_days": len(daily), "n_assets": float(d[d["day"].isin(daily.index)].groupby("day").size().mean()),
           "auc": {c: float(daily[c].mean()) for c in columns}, "gain": {}}
    for c in columns:
        if c != reference:
            diff = daily[c] - daily[reference]
            out["gain"][c] = {"diff": float(diff.mean()), "interval": block_interval(diff, horizon)}
    return out
