"""Clôture et volume quotidiens d'un symbole Yahoo (variables d'illiquidité, `features/session_split.py`), dans leur propre copie en cache :
l'OHLC de `yfinance_source` n'a pas le volume et son format ne change pas."""
from __future__ import annotations

import pandas as pd

from patrick.data.sources import yfinance_source as source
from patrick.storage.cache_manager import LocalCache

MAX_AGE_DAYS = 7


def close_and_volume(symbol: str, start: str, until: pd.Timestamp) -> pd.DataFrame | None:
    """Colonnes `Close` et `Volume`. La copie en cache ne sert que si elle va jusqu'à `until`, la dernière séance du run : une copie en retard
    donnerait à la prédiction du jour l'illiquidité d'une autre semaine. Sans réponse de Yahoo, la copie en retard est rendue telle quelle :
    les séances qui lui manquent restent sans valeur au-delà de quelques jours."""
    cache, key = LocalCache(), f"bars_{source._clean_col(symbol)}_{start}"
    cached = cache.load_dataframe(key, max_age_days=MAX_AGE_DAYS)
    if cached is not None and len(cached) and cached.index[-1] >= until:
        return cached
    try:
        frame = source._yahoo(symbol, start)
        if isinstance(frame.columns, pd.MultiIndex):
            frame = frame.droplevel(1, axis=1)
        frame = frame[["Close", "Volume"]].dropna(how="all").copy()
    except Exception as exc:  # noqa: BLE001 -- frontière du fournisseur : le volume est facultatif
        print(f"  [WARN] yfinance volume {symbol}: {source.net.safe_error(exc)}")
        return cached
    if frame.empty or (cached is not None and len(frame) < len(cached) // 2):          # réponse vide ou tronquée : elle ne remplace rien
        return cached
    cache.save_dataframe(key, frame, max_age_days=MAX_AGE_DAYS)
    return frame
