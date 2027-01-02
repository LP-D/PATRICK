"""Price provider for the patrimoine pages: yfinance first, through a
short-lived cache of its own, the local data lake (a series ingested by a
run) as the offline fallback. Memoised per provider instance -- one page
render asks each symbol once. Term deposits (`DAT:...`) have no quotes by
definition.

Why not `yfinance_source.download_one` (the pipeline's helper) nor the lake
first, as before: the P&L must follow the last close.
- `download_one` keeps a series 7 days on disk: `patrick serve` showed a
  price up to a week old, and an empty answer (a ticker not listed yet,
  ALDAT.PA before 2026-09-25) stayed cached for a week;
- the lake holds whatever snapshot the last run of that target ingested,
  possibly weeks old.
Here: at most `PRICE_MAX_AGE_DAYS` old, an empty answer is never cached.

Closes are NOT dividend-adjusted (`auto_adjust=False`, split-adjusted
only): the ledger records dividends as income movements, so an adjusted
series would count every dividend twice (once in the price appreciation,
once as cash) and overstate the performance by the dividend yield.
`total_return=True` asks for the adjusted closes instead: only to measure
RETURNS, dividends included (/risque, RP9), never to value a position.

Currency: a quote in another currency than the account's is converted at
Yahoo's daily rate (`EURUSD=X`: USD per EUR, so close / rate), else a USD
close would be read as euros (Anthropic, quoted on Yahoo in USD only, was
bought in EUR). The quote currency comes from the venue suffix
(`quote_currency`): a bare ticker is a US listing; an index (`^`), a rate
(`=X`) or an unknown venue are left as they are. Without the rate the
series is dropped (the position falls back on its EUR trade price) rather
than shown in the wrong currency. A missing rate of the day is replaced by
the last known one, and the series says so (`attrs["fx"]`: pair, date of the
rate, of the quote, days between them; negative = a later rate). Quotes older
than the FIRST known rate (EURUSD=X starts in December 2003) are left out:
converted at a later rate they would show a value nobody ever had
(`attrs["fx"]`: `dropped`, `first_rate`). When no quote at all has a rate, the
last one alone is kept, converted at the first later rate and flagged. A bare
ISIN (a bond Yahoo does not quote) is never asked to Yahoo.
"""
from __future__ import annotations

import pandas as pd

from patrick.core.lazy import lazy_module
from patrick.data.sources.yfinance_source import clean_symbol
from patrick.data.store import DataStore
from patrick.storage.cache_manager import LocalCache
from patrick.wealth import symbols

yf = lazy_module("yfinance")                 # A48 (200 idées) : chargé au premier téléchargement, pas au démarrage

HISTORY_START = "2000-01-01"
PRICE_MAX_AGE_DAYS = 0.25  # 6 h
ANY_AGE_DAYS = 36_500
# Quote currency of the non-EUR venues whose unit is certain (London is not:
# pence for most lines, USD or GBP for some ETFs -- left as is).
_SUFFIX_CURRENCY = {".SW": "CHF", ".TO": "CAD", ".V": "CAD", ".NE": "CAD", ".ST": "SEK", ".CO": "DKK",
                    ".OL": "NOK", ".T": "JPY", ".HK": "HKD", ".AX": "AUD", ".SA": "BRL", ".WA": "PLN"}


def quote_currency(symbol: str) -> str | None:
    """Currency of a Yahoo quote from its symbol alone; None = unknown or
    not a price (index, exchange rate, future): never converted."""
    s = (symbol or "").upper()
    if not s or s.startswith("^") or "=" in s or symbols.ISIN_RE.fullmatch(s):
        return None
    head, _, tail = s.rpartition("-")
    if head and len(tail) == 3 and tail.isalpha():          # crypto: AXS-EUR, BTC-USD
        return tail
    dot = s.rfind(".")
    if dot > 0:
        suffix = s[dot:]
        return "EUR" if suffix in symbols.EUR_SUFFIXES else _SUFFIX_CURRENCY.get(suffix)
    return "USD"


def _download(symbol: str, adjusted: bool = False) -> pd.Series | None:
    try:
        close = yf.download(symbol, start=HISTORY_START, auto_adjust=adjusted, progress=False)["Close"]
    except Exception as exc:  # noqa: BLE001 -- provider boundary: a failing symbol never breaks a page
        print(f"  [WARN] yfinance {symbol}: {str(exc)[:100]}")
        return None
    if isinstance(close, pd.DataFrame):
        close = close.iloc[:, 0]
    close = close.dropna()
    return close if len(close) else None


def fetch_latest(symbol: str, max_age_days: float = PRICE_MAX_AGE_DAYS, adjusted: bool = False) -> pd.Series | None:
    key = f"wealth_close_{'adj_' if adjusted else ''}{clean_symbol(symbol)}_{HISTORY_START}"
    cache = LocalCache()
    cached = cache.load_dataframe(key, max_age_days=max_age_days)
    if cached is not None and len(cached):
        return cached.iloc[:, 0]
    series = _download(symbol, adjusted=True) if adjusted else _download(symbol)
    if series is not None:
        cache.save_dataframe(key, series.rename(clean_symbol(symbol)).to_frame())
    return series


def _from_lake(store: DataStore, symbol: str) -> pd.Series | None:
    key = f"raw_{symbol}"
    if not store.exists(key):
        return None
    df = store.load(key)
    col = clean_symbol(symbol)
    if col not in df.columns:
        col = "Close" if "Close" in df.columns else df.columns[0]
    return df[col].dropna()


def _cached_any_age(symbol: str) -> tuple[pd.Series | None, bool]:
    """(last downloaded closes whatever their age, still recent?), without network."""
    key = f"wealth_close_{clean_symbol(symbol)}_{HISTORY_START}"
    cache = LocalCache()
    for max_age_days, recent in ((PRICE_MAX_AGE_DAYS, True), (ANY_AGE_DAYS, False)):
        cached = cache.load_dataframe(key, max_age_days=max_age_days)
        if cached is not None and len(cached):
            return cached.iloc[:, 0], recent
    return None, False


def make_provider(store: DataStore | None = None, allow_network: bool = True, currency: str = "EUR", last_known: bool = False,
                  total_return: bool = False):
    """`last_known`: the closes already on disk, whatever their age, never
    the network (RA30: the page shows its totals at once). The provider's
    `state` then says whether something is worth refreshing (`stale`) and
    the date of the oldest last close. Every provider carries
    `last_known()`, its own variant of that kind.

    `total_return`: dividend-adjusted closes. `state["unadjusted"]` lists the
    symbols for which Yahoo gave none and the plain closes were used."""
    store = store or DataStore()
    currency = (currency or "EUR").upper()
    memo: dict[str, pd.Series | None] = {}
    state: dict = {"stale": False, "failed": False, "oldest": None, **({"unadjusted": []} if total_return else {})}

    def raw(symbol: str) -> pd.Series | None:
        network = allow_network and not symbols.ISIN_RE.fullmatch(symbol.upper())
        if last_known and network:
            series, recent = _cached_any_age(symbol)
            state["stale"] = state["stale"] or not recent
        else:
            pays = total_return and "=" not in symbol and not symbol.startswith("^")      # a rate, an index, a future pays no dividend
            series = fetch_latest(symbol, adjusted=True) if network and pays else None
            if pays and series is None:
                state["unadjusted"].append(symbol)
            if series is None and network:
                series = fetch_latest(symbol)
        if series is None:
            series = _from_lake(store, symbol)
            if network and not last_known:                    # offline: the last download beats an older lake snapshot
                state["failed"] = True
                kept, _ = _cached_any_age(symbol)
                if kept is not None and (series is None or not len(series) or kept.index[-1] > series.index[-1]):
                    series = kept
        if series is not None:
            series = series.dropna()
            series.index = pd.DatetimeIndex(series.index).tz_localize(None) \
                if getattr(series.index, "tz", None) is not None else pd.DatetimeIndex(series.index)
            series = series[~series.index.duplicated(keep="last")].sort_index()
            if series.empty:
                series = None
            elif "=" not in symbol:
                day = series.index[-1].date().isoformat()
                state["oldest"] = min(state["oldest"] or day, day)
        return series

    def get(symbol: str) -> pd.Series | None:
        if not symbol or symbol.startswith("DAT:"):
            return None
        if symbol in memo:
            return memo[symbol]
        series = raw(symbol)
        ccy = quote_currency(symbol)
        if series is not None and ccy and ccy != currency:
            rate = get(f"{currency}{ccy}=X")
            if rate is None:
                print(f"  [WARN] {symbol} : cours {currency}{ccy} indisponible, cotation en {ccy} écartée")
                series = None
            else:
                quote_date, n_quotes = series.index[-1], len(series)
                known = rate.index[rate.index <= quote_date]
                rate_date = known[-1] if len(known) else rate.index[0]      # no rate yet that day: the first later one is used
                if len(known):
                    aligned = rate.reindex(rate.index.union(series.index)).ffill().reindex(series.index)
                    series = (series / aligned).dropna()
                else:
                    series = series.iloc[-1:] / float(rate.iloc[0])
                if len(series):
                    series.attrs["fx"] = {"pair": f"{currency}{ccy}=X", "rate_date": rate_date.date().isoformat(),
                                          "quote_date": quote_date.date().isoformat(), "age_days": (quote_date - rate_date).days,
                                          "dropped": n_quotes - len(series), "first_rate": rate.index[0].date().isoformat()}
                else:
                    series = None
        memo[symbol] = series
        return series

    get.state = state
    get.last_known = lambda: make_provider(store, currency=currency, last_known=True)
    return get
