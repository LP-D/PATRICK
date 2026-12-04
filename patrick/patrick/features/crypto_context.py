"""Variables de contexte d'une cible crypto (`FeaturesConfig.enable_crypto_context_features`, ADR 0035).

Le pipeline standard décrit chaque série pour elle-même ; il ne dit pas où se situe une crypto face au marché crypto. Ces colonnes-ci la
comparent au Bitcoin, à l'Ether et au Nasdaq (`config/crypto_context.py`), avec les mêmes mesures que le contexte des actions
(`features/equity_context._versus`) : rendement relatif, bêta, corrélation, volatilité propre et force relative. Pour une crypto autre que
le Bitcoin et l'Ether, le rapport Ether/Bitcoin (appétit pour le risque à l'intérieur du marché crypto) s'y ajoute.

Toutes causales (fenêtres glissantes se terminant à la date courante, séries déjà décalées par la garde anti-fuite). Le Nasdaq est comparé
sur les jours ouvrés seulement, puis la valeur du vendredi est reportée sur le week-end. Une référence absente de l'univers est sautée :
jamais de colonne inventée.

Les colonnes s'appellent `<cible>_cctx_*` : un marqueur distinct de `_ctx_` (contexte des actions), pour que chaque famille retrouve ses
propres dépendances (`crypto_context_dependencies`).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.config import crypto_context as CC
from patrick.data.sources.yfinance_source import clean_symbol
from patrick.features.equity_context import _versus

MARK = "_cctx_"
RATIO_RET_WINDOWS: tuple[int, ...] = (22, 66)
RATIO_Z_WINDOWS: tuple[int, ...] = (66, 252)


def _versus_weekdays(target: pd.Series, bench: pd.Series, name: str, prefix: str) -> dict[str, pd.Series]:
    weekdays = target.index.dayofweek < 5
    if weekdays.all():
        return _versus(target, bench, name, prefix)
    cols = _versus(target[weekdays], bench[weekdays], name, prefix)
    return {k: v.reindex(target.index).ffill() for k, v in cols.items()}


def _ether_bitcoin(raw: pd.DataFrame, prefix: str) -> dict[str, pd.Series]:
    btc, eth = clean_symbol(CC.BITCOIN), clean_symbol(CC.ETHER)
    if btc not in raw.columns or eth not in raw.columns:
        return {}
    ratio = np.log(raw[eth].where(raw[eth] > 0) / raw[btc].where(raw[btc] > 0))
    out = {f"{prefix}_ethbtc_ret_{w}d": ratio.diff(w) for w in RATIO_RET_WINDOWS}
    for w in RATIO_Z_WINDOWS:
        sd = ratio.rolling(w).std().replace(0, np.nan)
        out[f"{prefix}_ethbtc_z_{w}d"] = (ratio - ratio.rolling(w).mean()) / sd
    return out


def build_crypto_context_features(raw: pd.DataFrame, target_symbol: str) -> pd.DataFrame:
    """Colonnes `<cible>_cctx_*` ; DataFrame vide (jamais d'exception) si la cible n'est pas de la classe crypto ou si aucune référence n'est
    dans `raw`."""
    target_col = clean_symbol(target_symbol)
    refs = CC.references_for(target_symbol)
    if not refs or target_col not in raw.columns:
        return pd.DataFrame(index=raw.index)
    prefix = f"{target_col}{MARK.rstrip('_')}"
    target = raw[target_col]
    cols: dict[str, pd.Series] = {}
    for ticker in refs:
        name = clean_symbol(ticker)
        if name not in raw.columns:
            continue
        compare = _versus_weekdays if ticker in CC.WEEKDAY_REFERENCES else _versus
        cols.update(compare(target, raw[name], name, prefix))
    if target_symbol not in (CC.BITCOIN, CC.ETHER):
        cols.update(_ether_bitcoin(raw, prefix))
    return pd.DataFrame(cols, index=raw.index) if cols else pd.DataFrame(index=raw.index)


def crypto_context_dependencies(feature: str, raw_columns) -> frozenset[str] | None:
    """Séries brutes dont dépend une colonne `<cible>_cctx_*` (None pour toute autre colonne) : la cible et les trois références, limitées
    à ce que `raw_columns` contient. Sans cela la prédiction quotidienne reconstruirait le pool sans le Bitcoin (« Training pool columns
    missing », comme le contexte des actions le 07/11/2026)."""
    if MARK not in feature:
        return None
    owner = feature.split(MARK, 1)[0]
    cols = set(raw_columns)
    if owner not in cols:
        return None
    return frozenset({owner} | ({clean_symbol(t) for t in CC.REFERENCES} & cols))
