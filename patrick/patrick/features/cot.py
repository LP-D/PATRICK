"""Positionnement des spéculateurs (CFTC COT) comme variable de contexte d'une cible de matière première, de change ou du S&P 500
(I31 des 200 idées, 2026-12-11). [S] : signal faible dans la littérature récente ; sur option (`features.enable_cot_features`).

Pour une cible qui a un contrat suivi (`data/sources/cftc_source.COT_CODES`) :
- `cot_net` : (longues − courtes des non-commerciaux) / intérêt ouvert, signé dans le sens de la cible ;
- `cot_net_z156w` : son écart à la moyenne des trois dernières années, en écarts-types ;
- `cot_net_chg4w` : sa variation sur quatre rapports.

Chaque valeur n'entre qu'à sa date de disponibilité (`cftc_source.available_from`), puis est reportée jusqu'au rapport suivant.
Colonnes `<cible>_cot_*` (dépendance : la cible seule)."""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.data.sources.yfinance_source import clean_symbol

MARK = "_cot_"
Z_WEEKS = 156
CHG_WEEKS = 4


def weekly_features(report: pd.DataFrame, sign: int = 1) -> pd.DataFrame:
    oi = report["open_interest"].where(report["open_interest"] > 0)
    net = sign * (report["nc_long"] - report["nc_short"]) / oi
    sd = net.rolling(Z_WEEKS, min_periods=Z_WEEKS // 2).std().replace(0, np.nan)
    return pd.DataFrame({"net": net, "net_z156w": (net - net.rolling(Z_WEEKS, min_periods=Z_WEEKS // 2).mean()) / sd,
                         "net_chg4w": net.diff(CHG_WEEKS)})


def build_cot_features(index: pd.DatetimeIndex, target_symbol: str, report: pd.DataFrame | None = None) -> pd.DataFrame:
    from patrick.data.sources import cftc_source

    spec = cftc_source.COT_CODES.get(target_symbol)
    if spec is None:
        return pd.DataFrame(index=index)
    code, sign = spec
    report = cftc_source.cot_report(code) if report is None else report
    if report is None or report.empty:
        return pd.DataFrame(index=index)
    weekly = weekly_features(report, sign)
    weekly.index = cftc_source.available_from(pd.DatetimeIndex(weekly.index))
    weekly = weekly[~weekly.index.duplicated(keep="last")].sort_index()          # rattrapages : le dernier rapport publié l'emporte
    prefix = f"{clean_symbol(target_symbol)}{MARK}"
    daily = weekly.reindex(weekly.index.union(index)).ffill().reindex(index)
    return daily.add_prefix(prefix)


def cot_dependencies(feature: str, raw_columns) -> frozenset[str] | None:
    if MARK not in feature:
        return None
    owner = feature.split(MARK, 1)[0]
    return frozenset({owner}) if owner in set(raw_columns) else None
