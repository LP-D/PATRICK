"""Bandes de composition (AL6) : ce que l'historique permet vraiment de dire des poids d'une allocation.

L'allocation est recalculée sur des historiques retirés par blocs de mois consécutifs. Pour chaque ligne : bande de poids, fréquence de présence
et part stable, c'est-à-dire le poids dépassé dans 90 % des tirages. Une ligne à 30 % dont la part stable est nulle doit ses 30 % au hasard
de l'échantillon. `optimize.resampled_frontier` fait ce tirage pour la frontière entière ; ici, n'importe quelle méthode du juge convient.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.placements.oos_judge import WeightFn, block_draws

PRESENT = 0.005


def composition_bands(R: pd.DataFrame, cash: str, fn: WeightFn, draws: int = 200, block: int = 6, seed: int = 0) -> pd.DataFrame:
    """Une ligne par support : `weight` (historique entier), `mean`, `low` et `high` (centiles 5 et 95), `stable` (centile 10), `present`."""
    cols = list(R.columns)
    base = fn(R, cash, None).reindex(cols).fillna(0.0)
    cloud = np.array([fn(R.iloc[ix].set_axis(R.index), cash, None).reindex(cols).fillna(0.0).to_numpy() for ix in block_draws(len(R), block, draws, seed)])
    low, stable, high = np.percentile(cloud, [5, 10, 95], axis=0)
    return pd.DataFrame({"weight": base, "mean": cloud.mean(axis=0), "low": low, "high": high, "stable": stable,
                         "present": (cloud > PRESENT).mean(axis=0)}, index=cols)


def bagged(fn: WeightFn, draws: int = 30, block: int = 6) -> WeightFn:
    """La même méthode, poids moyennés sur les tirages (pour la juger hors échantillon)."""
    def out(train: pd.DataFrame, cash: str, held: pd.Series | None = None) -> pd.Series:
        return composition_bands(train, cash, fn, draws, block)["mean"]
    return out
