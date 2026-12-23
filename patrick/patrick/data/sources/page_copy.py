"""Copie de moins de 7 jours servie tout de suite, actualisée en arrière-plan (RA9 des 300 idées). POUR LES PAGES SEULEMENT.

Un entraînement ou la passe live appelle `yfinance_source` directement et garde ses règles : une cible forcée est toujours retéléchargée.
Une page, elle, préfère un cours d'hier affiché tout de suite (ses dates le disent) à dix secondes d'attente ; la visite suivante lit la
copie neuve.

Un téléchargement d'arrière-plan ne remplace jamais une série longue par une réponse tronquée (`CT=F` : la barre du jour seulement)."""
from __future__ import annotations

import logging
import os
import threading
from collections.abc import Callable
from datetime import timedelta

import pandas as pd

from patrick.core.clock import parse_utc, utc_now
from patrick.data.sources import net
from patrick.storage.cache_manager import LocalCache

logger = logging.getLogger(__name__)

KEEP_DAYS = 7
REFRESH_AFTER = timedelta(hours=12)
MIN_KEPT_SHARE = 0.9                    # une réponse qui a perdu plus de 10 % des lignes de la copie est tronquée
ENV_SWITCH = "PATRICK_PAGE_REFRESH"     # "0" : la copie est servie sans être actualisée (tests)

_running: set[str] = set()
_guard = threading.Lock()
_slots = threading.Semaphore(2)         # deux actualisations à la fois : une page de 100 séries n'ouvre pas 100 connexions


def _truncated(old: pd.DataFrame, new: pd.DataFrame) -> bool:
    return len(new) < MIN_KEPT_SHARE * len(old)


def _refresh(cache: LocalCache, key: str, fetch: Callable[[], pd.DataFrame | None], old: pd.DataFrame) -> None:
    try:
        with _slots, net.single_flight(key, folder=cache.root / "locks"):
            new = fetch()
            if new is None or new.empty or _truncated(old, new):
                return
            cache.save_dataframe(key, new, max_age_days=KEEP_DAYS)
    except Exception as exc:  # noqa: BLE001 -- fil d'arrière-plan : la copie déjà servie reste
        logger.info("actualisation de %s impossible : %s", key, net.safe_error(exc))
    finally:
        with _guard:
            _running.discard(key)


def _start(cache: LocalCache, key: str, fetch, old: pd.DataFrame) -> None:
    if os.environ.get(ENV_SWITCH) == "0":
        return
    with _guard:
        if key in _running:
            return
        _running.add(key)
    # `cache` est résolu ici, dans la requête : un fil qui survit à un changement de réglage écrit là où la copie a été lue.
    threading.Thread(target=_refresh, args=(cache, key, fetch, old), name=f"page-refresh-{key}", daemon=True).start()


def serve(key: str, fetch: Callable[[], pd.DataFrame | None], *, refresh_after: timedelta = REFRESH_AFTER) -> tuple[pd.DataFrame | None, bool]:
    """`(tableau, à jour ?)`. Sans copie de moins de 7 jours : téléchargé tout de suite. Une erreur de `fetch` remonte alors à l'appelant."""
    cache = LocalCache()
    copy = cache.load_dataframe(key, max_age_days=KEEP_DAYS)
    if copy is not None and len(copy.columns):
        fresh = utc_now() - parse_utc(cache.read_meta(key)["updated_at"]) < refresh_after
        if not fresh:
            _start(cache, key, fetch, copy)
        return copy, fresh
    new = fetch()
    if new is not None and not new.empty:
        cache.save_dataframe(key, new, max_age_days=KEEP_DAYS)
    return new, True


# Séries Yahoo partagées avec l'ingestion : même fichier de cache que `download_one` / `download_ohlc`, jamais plus vieux qu'avant.
def yahoo_series(symbol: str, start: str) -> pd.Series | None:
    from patrick.data.sources import yfinance_source as y

    def fetch() -> pd.DataFrame | None:
        s = y._fetch_one(symbol, start)
        return None if s is None else s.to_frame()

    _refresh_shared(f"series_{y.clean_symbol(symbol)}_{start}", fetch)
    return y.download_one(symbol, start)


def yahoo_ohlc(symbol: str, start: str) -> pd.DataFrame | None:
    from patrick.data.sources import yfinance_source as y

    _refresh_shared(f"ohlc_{y.clean_symbol(symbol)}_{start}", lambda: y._fetch_ohlc(symbol, start))
    return y.download_ohlc(symbol, start)


def _refresh_shared(key: str, fetch) -> None:
    cache = LocalCache()
    copy = cache.load_dataframe(key, max_age_days=KEEP_DAYS)
    if copy is not None and utc_now() - parse_utc(cache.read_meta(key)["updated_at"]) >= REFRESH_AFTER:
        _start(cache, key, fetch, copy)
