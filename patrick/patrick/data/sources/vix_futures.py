"""Contrats à terme sur le VIX, un fichier par échéance mensuelle publié par le CBOE (sans clé, depuis 2013).

Échéance : le mercredi 30 jours avant le troisième vendredi du mois suivant ; la veille quand ce mercredi ou ce vendredi est férié. Un contrat
échu ne change plus : son fichier est gardé sans limite. Les contrats vivants sont relus au plus toutes les 12 heures. Le cours retenu est le
règlement du jour (`Settle`), ou la clôture quand le règlement vaut zéro (début 2013)."""
from __future__ import annotations

import datetime as dt
import io
import logging
from concurrent.futures import ThreadPoolExecutor

import pandas as pd
import requests

from patrick.data.sources import net

logger = logging.getLogger(__name__)

URL = "https://cdn.cboe.com/data/us/futures/market_statistics/historical_data/VX/VX_{day}.csv"
FIRST_YEAR = 2013
LISTED_MONTHS = 8                   # au-delà, les échéances n'ont presque pas d'échanges
LIVE_FRESH_DAYS = 0.5
FOREVER_DAYS = 36_500
COLUMNS = ("settle", "volume", "open_interest")


def expiry_candidates(year: int, month: int) -> tuple[dt.date, dt.date]:
    """(mercredi d'échéance, la veille s'il y a un férié) du contrat `month`/`year`."""
    following = dt.date(year + month // 12, month % 12 + 1, 1)
    third_friday = following + dt.timedelta(days=(4 - following.weekday()) % 7 + 14)
    wednesday = third_friday - dt.timedelta(days=30)
    return wednesday, wednesday - dt.timedelta(days=1)


def parse(text: str) -> pd.DataFrame:
    df = pd.read_csv(io.StringIO(text))
    settle, close = pd.to_numeric(df["Settle"], errors="coerce"), pd.to_numeric(df["Close"], errors="coerce")
    out = pd.DataFrame({"settle": settle.where(settle > 0, close), "volume": pd.to_numeric(df["Total Volume"], errors="coerce"),
                        "open_interest": pd.to_numeric(df["Open Interest"], errors="coerce")})
    out.index = pd.DatetimeIndex(pd.to_datetime(df["Trade Date"]), name="date")
    out = out[out["settle"] > 0]                                    # jours cotés sans échange : ligne à zéro
    return out[~out.index.duplicated(keep="last")].sort_index()


def _get(day: dt.date) -> str | None:
    """Le fichier d'une échéance, ou None si le CBOE n'en a pas à cette date (il répond 403 ou 404)."""
    resp = requests.get(URL.format(day=day.isoformat()), timeout=30)
    if resp.status_code in (403, 404):
        return None
    resp.raise_for_status()
    return resp.text


def contract(year: int, month: int, today: dt.date) -> tuple[dt.date, pd.DataFrame] | None:
    """(échéance, cours) d'un contrat ; None s'il n'est pas coté. En panne : la dernière copie, sinon None."""
    from patrick.storage.cache_manager import LocalCache

    disk, days = LocalCache(), expiry_candidates(year, month)
    for day in days:
        kept = disk.load_dataframe(f"cboe_vx_{day}", max_age_days=FOREVER_DAYS if day < today else LIVE_FRESH_DAYS)
        if kept is not None and len(kept) and (day >= today or kept.index[-1].date() >= day - dt.timedelta(days=5)):
            return day, kept
    try:
        for day in days:
            text = _get(day)
            if text is not None and len(df := parse(text)):
                disk.save_dataframe(f"cboe_vx_{day}", df)
                return day, df
    except (requests.RequestException, ValueError, KeyError) as exc:
        logger.warning("contrat VIX %s-%02d : %s", year, month, net.safe_error(exc))
        for day in days:
            kept = disk.load_dataframe(f"cboe_vx_{day}", max_age_days=FOREVER_DAYS)
            if kept is not None and len(kept):
                return day, kept
    return None


def panel(today: dt.date, months_back: int) -> pd.DataFrame:
    """Tous les contrats échus depuis `months_back` mois et ceux cotés aujourd'hui : colonnes `date`, `expiry`, `settle`, `volume`,
    `open_interest`. Vide si le CBOE ne répond pas et que rien n'est en cache."""
    base = today.year * 12 + today.month - 1
    months = [(m // 12, m % 12 + 1) for m in range(max(base - months_back, FIRST_YEAR * 12), base + LISTED_MONTHS + 1)]
    with ThreadPoolExecutor(max_workers=6) as pool:
        found = [c for c in pool.map(lambda ym: contract(*ym, today), months) if c is not None]
    if not found:
        return pd.DataFrame(columns=["date", "expiry", *COLUMNS])
    return pd.concat([df.reset_index().assign(expiry=pd.Timestamp(day)) for day, df in found], ignore_index=True)
