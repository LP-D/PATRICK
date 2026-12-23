"""Positionnement des spéculateurs sur les contrats à terme américains : rapport « Commitments of Traders » de la CFTC (I31 des 200 idées).

Source publique (API Socrata de la CFTC, rapport « legacy », contrats à terme seuls), sans clé. Une ligne par mardi : intérêt ouvert,
positions longues et courtes des « non-commerciaux » (fonds, spéculateurs). Copie disque relue une semaine (le rapport est hebdomadaire),
secours hors ligne jusqu'à 60 jours.

Date de publication : le rapport du mardi sort le vendredi suivant à 15 h 30 (heure de New York), parfois le lundi après un jour férié.
`available_from` le rend utilisable sept jours après le mardi (le mardi suivant), au-delà de tout report ordinaire. Les fermetures de
l'administration américaine ont retardé la publication de plusieurs semaines (rapports rattrapés ensuite) : pour les mardis pris dans
ces fenêtres, la date de disponibilité est repoussée à la fin connue du rattrapage, prise large (`SHUTDOWN_CATCH_UP`, approximations
prudentes : plutôt trop tard que trop tôt).
"""
from __future__ import annotations

import logging

import pandas as pd
import requests

from patrick.data.sources import net

logger = logging.getLogger(__name__)

API_URL = "https://publicreporting.cftc.gov/resource/6dca-aqww.json"
FIELDS = ("report_date_as_yyyy_mm_dd", "open_interest_all", "noncomm_positions_long_all", "noncomm_positions_short_all")
PAGE = 50000
DISK_FRESH_DAYS = 7
DISK_KEEP_DAYS = 60
PUBLICATION_DELAY_DAYS = 7

# Symbole Yahoo -> (code de marché CFTC, signe) ; signe -1 quand le contrat est la devise étrangère contre dollar et le symbole son
# inverse (USDJPY=X monte quand le yen baisse). Codes vérifiés sur l'API le 2026-12-11.
COT_CODES: dict[str, tuple[str, int]] = {
    "GC=F": ("088691", 1), "SI=F": ("084691", 1), "HG=F": ("085692", 1), "CL=F": ("067651", 1), "NG=F": ("023651", 1),
    "ZC=F": ("002602", 1), "ZW=F": ("001602", 1), "ZS=F": ("005602", 1), "ES=F": ("13874A", 1), "^GSPC": ("13874A", 1),
    "EURUSD=X": ("099741", 1), "GBPUSD=X": ("096742", 1), "AUDUSD=X": ("232741", 1),
    "USDJPY=X": ("097741", -1), "USDCAD=X": ("090741", -1), "USDCHF=X": ("092741", -1),
}

# (premier mardi touché, dernier mardi touché, date à partir de laquelle ces rapports sont tenus pour publiés)
SHUTDOWN_CATCH_UP: tuple[tuple[str, str, str], ...] = (
    ("2013-09-24", "2013-10-15", "2013-11-15"),
    ("2018-12-18", "2019-01-22", "2019-03-15"),
    ("2025-09-23", "2025-11-11", "2026-01-31"),
)


def available_from(report_dates: pd.DatetimeIndex) -> pd.DatetimeIndex:
    """Première date où le rapport de chaque mardi est connu (voir le module)."""
    out = pd.DatetimeIndex(report_dates) + pd.Timedelta(days=PUBLICATION_DELAY_DAYS)
    for lo, hi, ready in SHUTDOWN_CATCH_UP:
        hit = (report_dates >= pd.Timestamp(lo)) & (report_dates <= pd.Timestamp(hi))
        out = out.where(~hit, pd.Timestamp(ready))
    return pd.DatetimeIndex(out)


def _download(code: str, session=requests) -> pd.DataFrame:
    rows: list[dict] = []
    offset = 0
    while True:
        params = {"$select": ",".join(FIELDS), "cftc_contract_market_code": code, "$order": "report_date_as_yyyy_mm_dd",
                  "$limit": PAGE, "$offset": offset}
        page = net.get_json(API_URL, params, session=session)
        rows.extend(page)
        if len(page) < PAGE:
            break
        offset += PAGE
    if not rows:
        return pd.DataFrame(columns=["open_interest", "nc_long", "nc_short"])
    df = pd.DataFrame(rows)
    out = pd.DataFrame({"open_interest": pd.to_numeric(df["open_interest_all"], errors="coerce"),
                        "nc_long": pd.to_numeric(df["noncomm_positions_long_all"], errors="coerce"),
                        "nc_short": pd.to_numeric(df["noncomm_positions_short_all"], errors="coerce")})
    out.index = pd.DatetimeIndex(pd.to_datetime(df["report_date_as_yyyy_mm_dd"]).dt.normalize(), name="report_date")
    return out[~out.index.duplicated(keep="last")].sort_index()


def cot_report(code: str, session=requests) -> pd.DataFrame | None:
    """Rapport hebdomadaire d'un marché (copie disque fraîche, sinon téléchargement, sinon copie de secours) ; None sans rien."""
    from patrick.storage.cache_manager import LocalCache

    disk, key = LocalCache(), f"cftc_cot_{code}"
    fresh = disk.load_dataframe(key, max_age_days=DISK_FRESH_DAYS)
    if fresh is not None and not fresh.empty:
        return fresh
    try:
        with net.single_flight(key):
            fresh = disk.load_dataframe(key, max_age_days=DISK_FRESH_DAYS)        # un autre programme vient peut-être de l'écrire
            if fresh is not None and not fresh.empty:
                return fresh
            df = _download(code, session=session)
            if not df.empty:
                disk.save_dataframe(key, df, max_age_days=DISK_KEEP_DAYS)
                return df
    except (requests.RequestException, ValueError, KeyError):    # réseau, JSON ou colonnes inattendues : on reprend la copie disque
        logger.warning("CFTC COT %s : téléchargement impossible", code, exc_info=True)
    old = disk.load_dataframe(key, max_age_days=DISK_KEEP_DAYS)
    return old if old is not None and not old.empty else None
