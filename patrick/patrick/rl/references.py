"""Références imposées à chaque run RL, en plus d'acheter-garder, du momentum et de la tendance (IM37) : volatilité cible et hasard.

- volatilité cible : investi à hauteur de (volatilité habituelle / volatilité des `VOL_WINDOW` dernières barres), plafonné au levier permis.
  La volatilité habituelle est la médiane de tout ce qui précède : ni l'une ni l'autre ne lit la suite. Même rythme de décision que l'agent ;
- hasard : les positions de la stratégie elle-même, décalées en bloc d'un nombre de jours tiré au sort (la fin revient au début). Même
  exposition, mêmes durées de détention, même rotation, mêmes frais : seul le MOMENT change. Une stratégie qui ne fait pas mieux que la
  plupart de ces décalages n'a pas montré qu'elle sait quand agir."""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.rl import metrics as rl_metrics
from patrick.rl.config import RLSettings

VOL_WINDOW = 20
VOL_HISTORY = 60
RANDOM_DRAWS = 500
MIN_ROWS = 60


def vol_target_positions(price: pd.Series, rows: np.ndarray, settings: RLSettings) -> np.ndarray:
    vol = price.pct_change().rolling(VOL_WINDOW, min_periods=VOL_WINDOW).std()
    usual = vol.expanding(min_periods=VOL_HISTORY).median()
    ratio = (usual / vol.where(vol > 0)).to_numpy()[rows]
    pos = np.clip(np.nan_to_num(ratio, nan=0.0) * settings.benchmark_position, 0.0, float(settings.max_leverage))
    every = max(1, int(settings.rebalance_every))
    return pos[np.arange(len(pos)) // every * every]


def random_timing(positions: np.ndarray, asset_returns: np.ndarray, fee: np.ndarray, sharpe: float, n_draws: int = RANDOM_DRAWS,
                  seed: int = 0) -> dict | None:
    """Sharpe des mêmes positions décalées au hasard : quantiles 5 / 50 / 95 % et part des tirages au moins aussi bons (`p_one_sided`).
    None si la position ne bouge jamais (décaler ne change rien) ou si la période est trop courte."""
    pos, ret = np.asarray(positions, dtype=float), np.asarray(asset_returns, dtype=float)
    n = len(pos)
    if n < MIN_ROWS or np.ptp(pos) == 0 or not np.isfinite(sharpe):
        return None
    shifts = np.random.default_rng(seed).integers(1, n, n_draws)
    draws = pos[(np.arange(n)[None, :] - shifts[:, None]) % n]
    net = draws * ret - np.abs(np.diff(draws, axis=1, prepend=0.0)) * fee
    sd = net.std(axis=1, ddof=1)
    out = np.where(sd > 0, net.mean(axis=1) / np.where(sd > 0, sd, 1.0), 0.0) * np.sqrt(rl_metrics.PERIODS)
    lo, mid, hi = np.quantile(out, [0.05, 0.5, 0.95])
    return {"n": int(n_draws), "sharpe": float(sharpe), "q05": float(lo), "median": float(mid), "q95": float(hi),
            "p_one_sided": float((1 + np.sum(out >= sharpe)) / (n_draws + 1))}
