"""Historique et nouvelles d'UN symbole, vite, avec copie locale : le graphique et le panneau de nouvelles des pages, le régime de marché, le taux
sans risque et la collecte de nouvelles. L'ingestion (`data/ingest.py`) télécharge, aligne et fige, elle, tout l'univers d'un run.

Rangé dans `webapp/market_data.py` jusqu'au 26/12/2026 ; l'ancien nom reste un relais.
"""
from __future__ import annotations

import datetime as dt
import logging
import os
import time

import pandas as pd
import pandas_datareader.data as web

from patrick.core.clock import utc_today
from patrick.core.lazy import lazy_module
from patrick.data.sources import fred_source, net, page_copy
from patrick.data.sources.fred_source import FRED_API_KEY_ENV

yf = lazy_module("yfinance")                 # A48 (200 idées) : chargé au premier téléchargement, pas au démarrage

logger = logging.getLogger(__name__)

PERIOD_DAYS = {"1mo": 30, "3mo": 90, "6mo": 182, "1y": 365, "5y": 365 * 5, "max": None}


# /macro shows ~100 FRED series, each fetched on its own: a short-lived cache
# keeps a page reload from re-requesting them all (the FRED API is limited to
# 120 requests/minute). Successful answers only.
_FRED_CACHE_TTL_S = 1800
# Copie disque de chaque série (`data/sources/page_copy.py`, RA9) : plus jeune que ces durées, relue telle quelle ; jusqu'à 7 jours, servie
# tout de suite et actualisée en arrière-plan ; au-delà, retéléchargée avant l'affichage. Sert aussi hors ligne (A31).
FRED_DISK_FRESH_DAYS = 1
YAHOO_DISK_FRESH = dt.timedelta(minutes=15)


def _disk_name(symbol: str) -> str:
    return "".join(c if c.isalnum() else "_" for c in symbol)


def yahoo_copy_key(symbol: str, period: str) -> str:
    return f"yahoo_hist_{symbol.replace('^', 'IDX_').replace('/', '_')}_{period}"


_fred_cache: dict[tuple[str, str], tuple[float, dict]] = {}


def price_history(symbol: str, source: str, period: str = "1y") -> dict:
    period = period if period in PERIOD_DAYS else "1y"

    if source == "fred":
        cached = _fred_cache.get((symbol, period))
        if cached is not None and time.monotonic() - cached[0] < _FRED_CACHE_TTL_S:
            return cached[1]
        end = utc_today()
        days = PERIOD_DAYS[period]
        start = end - dt.timedelta(days=days) if days else dt.date(1970, 1, 1)
        disk_key = f"fred_hist_{_disk_name(symbol)}_{period}"

        def fetch_fred() -> pd.DataFrame:
            if os.environ.get(FRED_API_KEY_ENV):
                # Official API when a key is set: the public CSV scrape is
                # the fragile path (see data/sources/fred_source.py).
                got = fred_source.download_series(symbol, symbol, start.isoformat())
                if got is None:
                    raise RuntimeError(f"FRED {symbol}: fetch failed")
            else:
                got = web.DataReader(symbol, "fred", start, end).squeeze()
            return got.dropna().rename(symbol).to_frame()

        try:
            frame, up_to_date = page_copy.serve(disk_key, fetch_fred, refresh_after=dt.timedelta(days=FRED_DISK_FRESH_DAYS))
        except Exception as e:  # noqa: BLE001 -- provider boundary: the panel shows the error, the page stays up
            return {"dates": [], "closes": [], "error": net.safe_error(e)}
        s = frame.iloc[:, 0].dropna()
    else:
        try:
            hist, up_to_date = page_copy.serve(yahoo_copy_key(symbol, period), lambda: yf.Ticker(symbol).history(period=period, interval="1d"),
                                               refresh_after=YAHOO_DISK_FRESH)
        except Exception as e:  # noqa: BLE001 -- provider boundary: the panel shows the error, the page stays up
            return {"dates": [], "closes": [], "error": net.safe_error(e)}
        if hist is None or hist.empty:
            return {"dates": [], "closes": []}
        s = hist["Close"].dropna()
        hist = hist.loc[s.index]

    out = {
        "dates": [d.strftime("%Y-%m-%d") for d in s.index],
        "closes": [round(float(v), 4) for v in s.values],
    }
    if source != "fred":
        # Bougies et volumes (graphique de type « cotation ») : mêmes dates que les clôtures ; `None` si la case est vide.
        def _col(name: str, digits: int | None) -> list:
            if name not in hist.columns:
                return [None] * len(s)
            vals = hist[name].tolist()
            return [None if pd.isna(v) else (round(float(v), digits) if digits is not None else int(v)) for v in vals]

        out["opens"], out["highs"], out["lows"] = _col("Open", 4), _col("High", 4), _col("Low", 4)
        out["volumes"] = _col("Volume", None)
    if source == "fred" and len(s) and up_to_date:          # une copie en cours d'actualisation n'est pas retenue en mémoire
        _fred_cache[(symbol, period)] = (time.monotonic(), out)
    return out


def _url_from(candidate):
    if isinstance(candidate, str):
        return candidate
    if isinstance(candidate, dict):
        value = candidate.get("url") or ""
        return value if isinstance(value, str) else ""
    return ""


def _publisher_name(candidate):
    if isinstance(candidate, str):
        return candidate
    if isinstance(candidate, dict):
        value = candidate.get("displayName") or ""
        return value if isinstance(value, str) else ""
    return ""


def latest_news(symbol: str, limit: int = 6) -> list[dict]:
    try:
        items = yf.Ticker(symbol).news or []
    except Exception as exc:  # noqa: BLE001 -- provider boundary: no news is a valid answer
        logger.info("provider boundary: no news is a valid answer : %s: %s", type(exc).__name__, exc)
        return []

    out = []
    for item in items[:limit]:
        if not isinstance(item, dict):
            continue
        # Current payloads nest the article under `content`, legacy ones are
        # flat; `content` can also be null (seen live) -- never crash on it.
        c = item.get("content", item)
        if not isinstance(c, dict):
            continue
        title = c.get("title")
        if not title:
            continue
        link = (
            _url_from(c.get("canonicalUrl"))
            or _url_from(c.get("clickThroughUrl"))
            or ""
        )
        publisher = _publisher_name(c.get("provider"))
        out.append({
            "title": title,
            "link": link,
            "publisher": publisher,
            "published": c.get("pubDate", ""),
        })
    return out
