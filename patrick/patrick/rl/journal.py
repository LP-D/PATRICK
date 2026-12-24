"""Journal d'un run RL (IM36) : une ligne par barre évaluée, pour la stratégie, l'agent sans repli et chaque graine : position visée,
position tenue, récompense, coût, rendement. `rl_oos.csv` ne garde que la stratégie, sans les décisions ni les récompenses.

Chaque ligne porte tout ce qu'il faut pour être rejouée sans le modèle ni les variables (rendement de l'actif, frais, échelle de la
récompense, position héritée du pli précédent) : `replay` repasse les positions visées dans le même environnement et doit retrouver le reste."""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.rl.config import RLSettings
from patrick.rl.core import TradingCore

OUTCOMES = ["position", "reward", "cost", "net_return"]
COLUMNS = ["fold", "actor", "date", "decision", "target", *OUTCOMES, "asset_return", "fee_bps", "reward_scale", "prev_position"]


def episode(fold: int, actor: str, dates, played: dict, asset_returns, fee, reward_scale: float, prev_position: float) -> pd.DataFrame:
    """Lignes d'une trajectoire rendue par `rl.core.rollout` sur un bloc de test."""
    return pd.DataFrame({
        "fold": fold, "actor": actor, "date": pd.DatetimeIndex(dates), "decision": played["decisions"].astype(int), "target": played["targets"],
        "position": played["positions"], "reward": played["rewards"], "cost": played["costs"], "net_return": played["net_returns"],
        "asset_return": np.asarray(asset_returns, dtype=float), "fee_bps": np.asarray(fee, dtype=float) * 1e4,
        "reward_scale": float(reward_scale), "prev_position": float(prev_position)})[COLUMNS]


def replay(journal: pd.DataFrame, settings: RLSettings) -> pd.DataFrame:
    """Positions, récompenses, coûts et rendements recalculés depuis les seules positions visées, dans l'ordre du journal."""
    parts = []
    for _, g in journal.groupby(["fold", "actor"], sort=False):
        core = TradingCore(np.zeros((len(g), 1)), g["asset_return"].to_numpy(), settings, float(g["reward_scale"].iloc[0]),
                           fee_bps_rows=g["fee_bps"].to_numpy())
        core.reset(0, len(g), float(g["prev_position"].iloc[0]))
        out = np.zeros((len(g), 4))
        for i, target in enumerate(g["target"].to_numpy()):
            reward, cost, net, done = core.step(target)
            out[i] = core.pos, reward, cost, net
            if done:
                break                                # ruine : compte vide jusqu'à la fin du bloc, comme `rollout`
        parts.append(pd.DataFrame(out, columns=OUTCOMES, index=g.index))
    return pd.concat(parts).reindex(journal.index) if parts else pd.DataFrame(columns=OUTCOMES)
