"""Variables transversales (I29 des 200 idées, 2026-12-11) : la place de la cible parmi ses pairs de l'univers du run.

Le momentum et la volatilité de la cible entrent déjà dans le pool, mais en valeur absolue : « +8 % sur trois mois » ne dit pas si
tout le marché a monté de 15 % (la cible est à la traîne) ou baissé (elle résiste). Ici, pour chaque séance, le RANG centile de la
cible parmi les séries de l'univers de même classe d'actifs (`data/session_calendar.classify_asset_class`), sur :

- le momentum (log-rendement) sur 21, 63 et 252 séances, et le momentum 12-1 (252 séances moins la dernière, Jegadeesh et Titman) ;
- la volatilité réalisée sur 63 séances.

Rang centile dans [0, 1] (1 = plus haut du groupe) ; calculé s'il y a au moins `MIN_PEERS` pairs cotés ce jour-là, sinon manquant.
Causal (fenêtres glissantes, jours ouvrés puis reportés). Colonnes `<cible>_xsec_*` ; elles dépendent de tout le groupe de pairs
(`cross_section_dependencies`). Sur option (`features.enable_cross_sectional_features`), hors du hachage tant qu'elle est fausse.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.data.sources.yfinance_source import clean_symbol

MARK = "_xsec_"
MOM_WINDOWS = (21, 63, 252)
VOL_WINDOW = 63
MIN_PEERS = 5


def peer_columns(target_symbol: str, universe: list[str], raw_columns) -> list[str]:
    """Colonnes de `raw` des séries de l'univers de même classe d'actifs que la cible (cible comprise)."""
    from patrick.data.session_calendar import classify_asset_class

    cols = set(raw_columns)
    klass = classify_asset_class(target_symbol)
    peers = [clean_symbol(s) for s in universe if classify_asset_class(s) == klass]
    target_col = clean_symbol(target_symbol)
    return sorted({c for c in [*peers, target_col] if c in cols})


def _rank_of(target: pd.Series, panel: pd.DataFrame) -> pd.Series:
    ranks = panel.rank(axis=1, pct=True)
    valid = panel.notna().sum(axis=1) >= MIN_PEERS + 1
    return ranks[target.name].where(valid & target.notna())


def build_cross_section_features(raw: pd.DataFrame, target_symbol: str, universe: list[str]) -> pd.DataFrame:
    target_col = clean_symbol(target_symbol)
    peers = peer_columns(target_symbol, universe, raw.columns)
    if target_col not in raw.columns or len(peers) < MIN_PEERS + 1:
        return pd.DataFrame(index=raw.index)
    days = raw.loc[raw.index.dayofweek < 5, peers]
    log_p = np.log(days.where(days > 0))
    prefix = f"{target_col}{MARK}"
    cols: dict[str, pd.Series] = {}
    for w in MOM_WINDOWS:
        mom = log_p.diff(w)
        cols[f"{prefix}mom_{w}d_rank"] = _rank_of(mom[target_col], mom)
    mom_12_1 = log_p.shift(21) - log_p.shift(252)
    cols[f"{prefix}mom_12_1_rank"] = _rank_of(mom_12_1[target_col], mom_12_1)
    vol = log_p.diff().rolling(VOL_WINDOW).std()
    cols[f"{prefix}vol_{VOL_WINDOW}d_rank"] = _rank_of(vol[target_col], vol)
    return pd.DataFrame({k: v.reindex(raw.index).ffill() for k, v in cols.items()}, index=raw.index)


def cross_section_dependencies(feature: str, raw_columns) -> frozenset[str] | None:
    """Une colonne `<cible>_xsec_*` dépend de la cible et de tous ses pairs : par prudence, de toutes les séries brutes de cours."""
    if MARK not in feature:
        return None
    owner = feature.split(MARK, 1)[0]
    cols = set(raw_columns)
    return frozenset(cols) if owner in cols else None
