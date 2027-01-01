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
UNKNOWN_DAYS = 7                    # une société absente de la SEC peut y entrer demain (introduction en Bourse)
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
IFRS_TAGS = ("Revenue", "ProfitLoss", "Assets", "Equity")          # normes des sociétés étrangères : reconnues, pas lues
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
    """Numéro SEC d'un symbole (correspondance exacte), gardé sur le disque ; None si la SEC ne le connaît pas, redemandé après `UNKNOWN_DAYS`."""
    key = f"sec_cik_{symbol}"
    kept = _disk().load_json(key, max_age_days=KEEP_DAYS)
    if kept is not None and (kept["cik"] is not None or _disk().load_json(key, max_age_days=UNKNOWN_DAYS) is not None):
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


def known_absent(symbol: str) -> bool:
    """La SEC a-t-elle déjà répondu qu'elle ne connaît pas ce symbole ? Lecture du disque."""
    kept = _disk().load_json(f"sec_cik_{symbol}", max_age_days=KEEP_DAYS)
    return kept is not None and kept["cik"] is None


def unread_currencies(payload: dict) -> list[str]:
    """Monnaies de comptes que `parse` ne lit pas, quand il n'a RIEN lu en dollars américains (normes américaines) : sans cela, la société
    paraissait ne rien publier. Les normes internationales sont signalées même en dollars : leurs rubriques ne sont pas reprises."""
    facts = payload.get("facts", {})
    gaap, ifrs = facts.get("us-gaap", {}), facts.get("ifrs-full", {})
    tags = [t for names in TAGS.values() for t in names]
    if any("USD" in gaap.get(t, {}).get("units", {}) for t in tags):
        return []

    def units(table: dict, names) -> set[str]:
        return {u for t in names for u in table.get(t, {}).get("units", {}) if len(u) == 3 and u.isalpha()}       # ni « shares » ni « EUR/shares »
    return sorted(units(gaap, tags) | {"USD (IFRS)" if u == "USD" else u for u in units(ifrs, IFRS_TAGS)})


def company_facts(symbol: str, refresh: bool = True, session=_Session) -> pd.DataFrame | None:
    """Comptes datés d'une société : copie de moins de 7 jours, sinon téléchargement, sinon dernière copie. `refresh=False` : le disque seul.
    `attrs["unread"]` : monnaies des comptes laissés de côté (`unread_currencies`)."""
    disk, key = _disk(), f"sec_facts_{symbol}"
    fresh = disk.load_dataframe(key, max_age_days=FRESH_DAYS if refresh else KEEP_DAYS)
    if fresh is not None or not refresh:
        return fresh
    try:
        cik = cik_of(symbol, session)
        if cik is None:
            return None
        payload = net.get_json(FACTS_URL.format(cik=cik), {}, session=session)
        df = parse(payload)
        df.attrs["unread"] = unread_currencies(payload)
        disk.save_dataframe(key, df, max_age_days=FRESH_DAYS)
        return df
    except (requests.RequestException, ValueError, KeyError) as exc:
        logger.warning("SEC %s : %s", symbol, net.safe_error(exc))
        return disk.load_dataframe(key, max_age_days=KEEP_DAYS)
