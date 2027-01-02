"""Cours du patrimoine déjà sur ce disque (`wealth/prices.fetch_latest`), lus sans jamais toucher au réseau : une page s'affiche avec eux, une tâche
de fond les renouvelle."""
from __future__ import annotations

from datetime import datetime, timedelta

import pandas as pd

from patrick.core.clock import parse_utc, utc_now
from patrick.data.sources.yfinance_source import clean_symbol
from patrick.storage.cache_manager import LocalCache
from patrick.wealth import prices as wealth_prices


def key(symbol: str) -> str:
    """Nom de la copie dans le cache local."""
    return f"wealth_close_{clean_symbol(symbol)}_{wealth_prices.HISTORY_START}"


def closes(symbol: str) -> tuple[pd.Series | None, datetime | None]:
    """`(clôtures, moment du téléchargement)`, ou `(None, None)`. Le moment compte : la dernière barre d'une copie prise en séance porte un cours
    provisoire, même relue le lendemain."""
    name, cache = key(symbol), LocalCache()
    kept = cache.load_dataframe(name, max_age_days=wealth_prices.ANY_AGE_DAYS)
    return (None, None) if kept is None or kept.empty else (kept.iloc[:, 0], parse_utc(cache.read_meta(name)["updated_at"]))


def is_recent(taken_at: datetime | None) -> bool:
    """La copie a-t-elle moins que l'âge au-delà duquel `fetch_latest` retélécharge ?"""
    return taken_at is not None and utc_now() - taken_at < timedelta(days=wealth_prices.PRICE_MAX_AGE_DAYS)
