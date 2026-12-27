"""Barres sans signal d'une cible dont l'historique vient d'être recollé (`ingest.TARGET_REPAIRED_ATTR`, 23/12/2026).

Ses clôtures viennent des instantanés du magasin. Son OHLC (ouverture, plus haut, plus bas, clôture) n'y est pas : la copie en cache, suivie
des barres captées depuis, peut avoir des trous. `engine` les comble par report, et une volatilité pk/gk/rs/yz y devient un nombre plausible
et faux. Un modèle qui en lit une n'écrit rien tant que sa fenêtre a un trou ; il reprend seul, 10 ou 20 séances après le dernier."""
from __future__ import annotations

import logging

import pandas as pd

from patrick.config.schema import RunConfig
from patrick.data.history_repair import missing_ohlc_sessions
from patrick.data.ingest import TARGET_REPAIRED_ATTR
from patrick.data.session_calendar import ohlc_lag_bars
from patrick.data.sources.yfinance_source import download_ohlc

logger = logging.getLogger(__name__)


def bars_without_signal(raw: pd.DataFrame, config: RunConfig, horizon: int, model, feature_names: list[str], target_col: str,
                        since: pd.Timestamp | None) -> set[str]:
    """Les barres de `raw` après `since` (la dernière seulement sans date) dont une volatilité OHLC lue par `model` a une séance manquante, au
    format de `prediction.ts`. Vide, sans rien lire, pour une cible servie en entier."""
    if not raw.attrs.get(TARGET_REPAIRED_ATTR):
        return set()
    objective, closes = config.objective, raw[target_col]
    extra = model.window - 1 if getattr(model, "needs_history", False) else 0
    ohlc = download_ohlc(objective.target_symbol, config.universe.start_date)          # le cache disque, que le pool vient de remplir
    lag = ohlc_lag_bars(objective.target_symbol, objective.target_source, objective.session_rule)
    bars = raw.index[raw.index > since] if since is not None else raw.index[-1:]
    holes = {t: missing for t in bars
             if len(missing := missing_ohlc_sessions(ohlc, closes.loc[:t], feature_names, target_col, extra_rows=extra, lag=lag))}
    if holes:
        absent = sorted(set().union(*holes.values()))
        logger.warning("NO SIGNAL target=%s horizon=%s : %d barre(s) du %s au %s, le modèle lit une volatilité OHLC de la cible et il manque "
                       "l'OHLC de %d séance(s), la dernière le %s", objective.target_symbol, horizon, len(holes), min(holes).date(),
                       max(holes).date(), len(absent), absent[-1].date())
    return {str(t) for t in holes}
