"""Comptes publiés par les sociétés cotées aux États-Unis, avec la DATE DE DÉPÔT de chaque chiffre (SEC, `data.sec.gov`, sans clé).

Contrairement aux fondamentaux de Yahoo (`fundamentals_source.py`), un chiffre corrigé plus tard garde sa première valeur, datée : on peut relire
ce qui était connu un jour donné. Un dépôt peut arriver après la clôture : il ne compte qu'à partir du lendemain (`analysis/fundamentals_asof.py`).

Le site principal `www.sec.gov` (détail des opérations de dirigeants, formulaire 4) refuse les programmes qui ne déclarent pas d'adresse de contact :
il n'est pas utilisé. `data.sec.gov` et la recherche d'entités répondent sans cela ; au plus quelques demandes à la fois (limite : 10 par seconde)."""
from __future__ import annotations

import logging
import threading
import time

import pandas as pd
import requests

from patrick.data.sources import net

logger = logging.getLogger(__name__)

FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
SEARCH_URL = "https://efts.sec.gov/LATEST/search-index"
HEADERS = {"User-Agent": "research-client/1.0"}
FRESH_DAYS = 7
KEEP_DAYS = 3650
MIN_GAP_S = 0.15                    # au plus sept demandes par seconde, tous fils confondus

# Grandeur -> rubriques comptables qui la portent, la plus précise d'abord. Les sociétés changent de rubrique au fil des normes.
TAGS: dict[str, tuple[str, ...]] = {
    "revenue": ("RevenuesNetOfInterestExpense", "Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax",
                "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueNet", "SalesRevenueGoodsNet"),
    "net_income": ("NetIncomeLoss", "ProfitLoss"),
    "operating_income": ("OperatingIncomeLoss",),
    "operating_cash": ("NetCashProvidedByUsedInOperatingActivities", "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"),
    "capex": ("PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"),
    "assets": ("Assets",),
    "equity": ("StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"),
}
COLUMNS = ["metric", "tag", "start", "end", "value", "filed", "form"]

_pace = threading.Lock()
_last = 0.0


class _Session:
    """`requests` avec l'en-tête générique et l'espacement des demandes."""

    @staticmethod
    def get(url: str, params=None, timeout: float = 60):
        global _last
        with _pace:
            time.sleep(max(0.0, _last + MIN_GAP_S - time.monotonic()))
            _last = time.monotonic()
        return requests.get(url, params=params, timeout=timeout, headers=HEADERS)


def _disk():
    from patrick.storage.cache_manager import LocalCache
    return LocalCache()


def cik_of(symbol: str, session=_Session) -> int | None:
    """Numéro SEC d'un symbole (correspondance exacte), gardé sur le disque ; None si la SEC ne le connaît pas."""
    key = f"sec_cik_{symbol}"
    kept = _disk().load_json(key, max_age_days=KEEP_DAYS)
    if kept is not None:
        return kept["cik"]
    hits = net.get_json(SEARCH_URL, {"keysTyped": symbol}, session=session)["hits"]["hits"]
    cik = next((int(h["_id"]) for h in hits if symbol in str(h["_source"].get("tickers") or "").split(", ")), None)
    _disk().save_json(key, {"cik": cik})
    return cik


def parse(payload: dict) -> pd.DataFrame:
    """Une ligne par valeur nouvelle d'une rubrique et d'une période : une valeur seulement répétée par un dépôt suivant est retirée."""
    gaap = payload.get("facts", {}).get("us-gaap", {})
    rows = [(metric, tag, r.get("start"), r["end"], float(r["val"]), r["filed"], r.get("form"))
            for metric, tags in TAGS.items() for tag in tags for r in gaap.get(tag, {}).get("units", {}).get("USD", ())]
    df = pd.DataFrame(rows, columns=COLUMNS).sort_values(["metric", "tag", "end", "start", "filed"], kind="stable")
    same = df.groupby(["tag", "start", "end"], dropna=False)["value"].shift() == df["value"]
    return df[~same].reset_index(drop=True)


def company_facts(symbol: str, refresh: bool = True, session=_Session) -> pd.DataFrame | None:
    """Comptes datés d'une société : copie de moins de 7 jours, sinon téléchargement, sinon dernière copie. `refresh=False` : le disque seul."""
    disk, key = _disk(), f"sec_facts_{symbol}"
    fresh = disk.load_dataframe(key, max_age_days=FRESH_DAYS if refresh else KEEP_DAYS)
    if fresh is not None or not refresh:
        return fresh
    try:
        cik = cik_of(symbol, session)
        if cik is None:
            return None
        df = parse(net.get_json(FACTS_URL.format(cik=cik), {}, session=session))
        disk.save_dataframe(key, df, max_age_days=FRESH_DAYS)
        return df
    except (requests.RequestException, ValueError, KeyError) as exc:
        logger.warning("SEC %s : %s", symbol, net.safe_error(exc))
        return disk.load_dataframe(key, max_age_days=KEEP_DAYS)
