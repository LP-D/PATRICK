"""Cotations des stratégies : Yahoo Finance + persistance définitive dans
`fund_price` (spec §6). Yahoo retire les contrats expirés ; les cotations
utilisées restent donc stockées pour que la valeur d'une stratégie reste
calculable. Clôtures non ajustées des dividendes (le dividende est crédité
au cash par le moteur), ajustées des fractionnements.

`download_bars` est une fonction de module : les tests la remplacent."""
from __future__ import annotations

import contextlib
import contextvars
import datetime as dt
import itertools
import math
import os
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import pandas as pd

from patrick.fund.engine import DEFAULT_REF_RATES, MarketData

HISTORY_START = "2000-01-01"
MAX_AGE_HOURS = 6.0
REFRESH_THREADS = 4              # téléchargements Yahoo menés de front par `ensure_many`
BAR_COLUMNS = ["open", "high", "low", "close", "volume", "dividend", "split"]
NEGATIVE_CACHE_MINUTES = 15.0     # un téléchargement échoué n'est pas retenté avant ce délai
RATE_CACHE_SECONDS = 3600.0       # taux de référence FRED conservés (succès comme échec)
RATE_HISTORY_START = "2015-01-01"
_FAILED_UNTIL: dict[str, dt.datetime] = {}
_RATE_CACHE: dict[str, tuple[float, pd.Series | None]] = {}
# Sous-unités cotées par Yahoo : pence, cents sud-africains, agorot, et cents américains (futures agricoles : maïs, soja,
# coton, sucre, café, porc, jus d'orange... en devise « USX »).
PENCE = {"GBp": ("GBP", 0.01), "GBX": ("GBP", 0.01), "ZAc": ("ZAR", 0.01), "ILA": ("ILS", 0.01),
         "USX": ("USD", 0.01), "USc": ("USD", 0.01)}
# Série FRED du taux court de chaque devise (si FRED_API_KEY est défini).
FRED_RATE_SERIES = {"USD": "SOFR", "EUR": "ECBESTRVOLWGTTRMDMNRT", "GBP": "IUDSOIA"}


def iso_currency(raw: str | None) -> tuple[str | None, float]:
    """(devise ISO, facteur d'échelle) : les cours en pence ou en cents deviennent des livres ou des dollars."""
    if raw is None:
        return None, 1.0
    return PENCE.get(raw, (raw, 1.0))


def download_bars(symbol: str, start: str | None = None) -> tuple[pd.DataFrame | None, str | None]:
    """(barres, devise brute) depuis Yahoo, ou (None, None). Frontière fournisseur :
    un symbole en échec ne casse jamais une page."""
    try:
        import yfinance as yf
        ticker = yf.Ticker(symbol)
        raw = ticker.history(start=start or HISTORY_START, auto_adjust=False, actions=True)
        if raw is None or raw.empty:
            return None, None
        currency = (ticker.history_metadata or {}).get("currency")
    except Exception as exc:  # noqa: BLE001 -- frontière fournisseur
        print(f"  [WARN] yfinance {symbol}: {str(exc)[:100]}")
        return None, None
    df = raw.rename(columns={"Open": "open", "High": "high", "Low": "low", "Close": "close",
                             "Volume": "volume", "Dividends": "dividend", "Stock Splits": "split"})
    for col in BAR_COLUMNS:
        if col not in df.columns:
            df[col] = 0.0
    df = df[BAR_COLUMNS].dropna(subset=["close"])
    idx = pd.DatetimeIndex(df.index)
    df.index = (idx.tz_localize(None) if idx.tz is not None else idx).normalize()
    return df[~df.index.duplicated(keep="last")].sort_index(), currency


def save_bars(conn: sqlite3.Connection, symbol: str, df: pd.DataFrame, raw_currency: str | None,
              now: dt.datetime | None = None, replace: bool = False) -> None:
    currency, scale = iso_currency(raw_currency)
    # Par colonne, pas par ligne : `iterrows` fabriquait une Series par séance (plus de 10 fois plus lent sur un historique complet).
    ohlc = [[None if math.isnan(v) else v * scale for v in df[c].astype(float).tolist()] for c in ("open", "high", "low", "close")]
    volume = df["volume"].astype(float).fillna(0.0).tolist()
    dividend = [v * scale for v in df["dividend"].astype(float).fillna(0.0).tolist()]
    split = df["split"].astype(float).fillna(0.0).tolist() if "split" in df else [0.0] * len(df)
    days = [day.date().isoformat() for day in df.index]
    rows = list(zip([symbol] * len(df), days, *ohlc, volume, dividend, split, strict=True))
    stamp = (now or dt.datetime.now(dt.UTC)).strftime("%Y-%m-%d %H:%M:%S")
    with conn:
        if replace:       # historique entier re-téléchargé (nouveau fractionnement) : on remplace tout
            conn.execute("DELETE FROM fund_price WHERE symbol = ?", (symbol,))
        conn.executemany(
            "INSERT INTO fund_price (symbol, day, open, high, low, close, volume, dividend, split) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(symbol, day) DO UPDATE SET open = excluded.open, "
            "high = excluded.high, low = excluded.low, close = excluded.close, volume = excluded.volume, "
            "dividend = excluded.dividend, split = excluded.split", rows)
        conn.execute(
            "INSERT INTO fund_price_meta (symbol, currency, refreshed_at) VALUES (?, ?, ?) "
            "ON CONFLICT(symbol) DO UPDATE SET currency = COALESCE(excluded.currency, fund_price_meta.currency), "
            "refreshed_at = excluded.refreshed_at", (symbol, currency, stamp))


def load_bars(conn: sqlite3.Connection, symbol: str, since: str | None = None) -> pd.DataFrame | None:
    """Barres stockées de `symbol` (depuis `since` inclus, AAAA-MM-JJ, si donné : un fonds n'a pas besoin de l'historique depuis 2000)."""
    rows = conn.execute("SELECT day, open, high, low, close, volume, dividend, split FROM fund_price "
                        "WHERE symbol = ? AND day >= ? ORDER BY day", (symbol, since or "")).fetchall()
    if not rows:
        return None
    df = pd.DataFrame(rows, columns=["day", *BAR_COLUMNS])
    days = df.pop("day")
    try:                                    # B20 : format explicite, plusieurs fois plus rapide que l'inférence (dates AAAA-MM-JJ en base)
        index = pd.to_datetime(days, format="%Y-%m-%d")
    except ValueError:
        index = pd.to_datetime(days)
    df.index = pd.DatetimeIndex(index)
    return df


def load_many(conn: sqlite3.Connection, symbols: list[str], since: str | None = None) -> dict[str, pd.DataFrame]:
    """OP3 : `load_bars` de plusieurs symboles en une seule lecture ; un symbole sans barre est absent du résultat."""
    if not symbols:
        return {}
    rows = conn.execute("SELECT symbol, day, open, high, low, close, volume, dividend, split FROM fund_price "
                        f"WHERE symbol IN ({','.join('?' * len(symbols))}) AND day >= ? ORDER BY symbol, day", (*symbols, since or "")).fetchall()
    if not rows:
        return {}
    df = pd.DataFrame(rows, columns=["symbol", "day", *BAR_COLUMNS])
    names, days = df.pop("symbol").tolist(), df.pop("day")
    try:
        index = pd.to_datetime(days, format="%Y-%m-%d")
    except ValueError:
        index = pd.to_datetime(days)
    df.index = pd.DatetimeIndex(index)
    cuts = [0, *(i for i in range(1, len(names)) if names[i] != names[i - 1]), len(names)]
    return {names[a]: df.iloc[a:b] for a, b in itertools.pairwise(cuts)}


# B20 : le temps d'un calcul d'ensemble (aperçu de /fonds), chaque symbole n'est lu (et rafraîchi) qu'une fois, même s'il sert à
# plusieurs stratégies (change, ETF communs). Propre au fil d'exécution (variable de contexte) ; les barres ne sont jamais modifiées sur
# place par le moteur, elles se partagent sans copie.
_BARS_MEMO: contextvars.ContextVar[dict | None] = contextvars.ContextVar("fund_bars_memo", default=None)


@contextlib.contextmanager
def bars_memo():
    token = _BARS_MEMO.set({})
    try:
        yield
    finally:
        _BARS_MEMO.reset(token)


def get_meta(conn: sqlite3.Connection, symbol: str) -> dict | None:
    row = conn.execute("SELECT currency, refreshed_at FROM fund_price_meta WHERE symbol = ?", (symbol,)).fetchone()
    return {"currency": row[0], "refreshed_at": row[1]} if row else None


@dataclass
class BarsResult:
    df: pd.DataFrame | None
    currency: str | None
    status: str          # fresh | stored | missing


def ensure_bars(conn: sqlite3.Connection, symbol: str, *, max_age_hours: float = MAX_AGE_HOURS,
                now: dt.datetime | None = None, since: str | None = None) -> BarsResult:
    """Rafraîchit `symbol` si la dernière actualisation a plus de `max_age_hours`.
    Hors ligne ou symbole retiré : on sert ce qui est stocké. Dans un `bars_memo()`, une seule lecture par symbole."""
    memo = _BARS_MEMO.get()
    if memo is None:
        return _ensure_bars(conn, symbol, max_age_hours=max_age_hours, now=now, since=since)
    key = (symbol, max_age_hours, since)
    if key not in memo:
        memo[key] = _ensure_bars(conn, symbol, max_age_hours=max_age_hours, now=now, since=since)
    return memo[key]


def ensure_many(conn: sqlite3.Connection, symbols: list[str], since: str | None = None) -> dict[str, BarsResult]:
    """`ensure_bars` de plusieurs symboles, mêmes résultats : une seule lecture de la base (OP3), et les symboles à rafraîchir téléchargés
    `REFRESH_THREADS` à la fois (OP20). Seule l'attente du réseau est partagée entre fils ; toutes les écritures restent dans celui-ci."""
    memo = _BARS_MEMO.get()
    known = {} if memo is None else memo
    todo = [s for s in dict.fromkeys(symbols) if (s, MAX_AGE_HOURS, since) not in known]
    if todo:
        now = dt.datetime.now(dt.UTC)
        stored = load_many(conn, todo, since)
        metas = {s: get_meta(conn, s) for s in todo}
        late = [s for s in todo if not _is_fresh(stored.get(s), metas[s], MAX_AGE_HOURS, now) and not _failed_recently(s, now)]
        ahead: dict[str, tuple] = {}
        if len(late) > 1:
            with ThreadPoolExecutor(max_workers=min(REFRESH_THREADS, len(late))) as pool:
                ahead = dict(zip(late, pool.map(lambda s: download_bars(s, _refresh_start(stored.get(s))), late), strict=True))
        for s in todo:
            known[(s, MAX_AGE_HOURS, since)] = _refreshed(conn, s, stored.get(s), metas[s], MAX_AGE_HOURS, now, since, ahead.get(s))
    return {s: known[(s, MAX_AGE_HOURS, since)] for s in symbols}


def _is_fresh(stored: pd.DataFrame | None, meta: dict | None, max_age_hours: float, now: dt.datetime) -> bool:
    if stored is None or not meta or not meta["refreshed_at"]:
        return False
    age = now - dt.datetime.strptime(meta["refreshed_at"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=dt.UTC)
    return age < dt.timedelta(hours=max_age_hours)


def _failed_recently(symbol: str, now: dt.datetime) -> bool:
    until = _FAILED_UNTIL.get(symbol)
    return until is not None and now < until


def _refresh_start(stored: pd.DataFrame | None) -> str | None:
    return (stored.index[-1] - pd.Timedelta(days=7)).date().isoformat() if stored is not None else None


def _ensure_bars(conn: sqlite3.Connection, symbol: str, *, max_age_hours: float, now: dt.datetime | None,
                 since: str | None = None) -> BarsResult:
    return _refreshed(conn, symbol, load_bars(conn, symbol, since), get_meta(conn, symbol), max_age_hours, now or dt.datetime.now(dt.UTC), since)


def _refreshed(conn: sqlite3.Connection, symbol: str, stored: pd.DataFrame | None, meta: dict | None, max_age_hours: float, now: dt.datetime,
               since: str | None, ahead: tuple | None = None) -> BarsResult:
    """Barres à jour de `symbol`. `ahead` : téléchargement déjà fait par `ensure_many`."""
    if _is_fresh(stored, meta, max_age_hours, now):
        return BarsResult(stored, meta["currency"], "fresh")
    if _failed_recently(symbol, now):
        fetched, raw_ccy = None, None           # échec récent : on ne harcèle pas Yahoo à chaque page
    else:
        fetched, raw_ccy = ahead if ahead is not None else download_bars(symbol, _refresh_start(stored))
        if fetched is None or fetched.empty:
            _FAILED_UNTIL[symbol] = now + dt.timedelta(minutes=NEGATIVE_CACHE_MINUTES)
        else:
            _FAILED_UNTIL.pop(symbol, None)
    if fetched is not None and not fetched.empty:
        replace = False
        if stored is not None and _has_new_split(stored, fetched):
            # Yahoo ré-ajuste tout l'historique à chaque fractionnement : on le re-télécharge en entier
            full, full_ccy = download_bars(symbol, None)
            if full is not None and not full.empty:
                fetched, raw_ccy, replace = full, full_ccy or raw_ccy, True
        save_bars(conn, symbol, fetched, raw_ccy, now, replace=replace)
        return BarsResult(load_bars(conn, symbol, since), get_meta(conn, symbol)["currency"], "fresh")
    if stored is not None:
        return BarsResult(stored, meta["currency"] if meta else None, "stored")
    return BarsResult(None, None, "missing")


def _has_new_split(stored: pd.DataFrame, fetched: pd.DataFrame) -> bool:
    """Le téléchargement incrémental contient-il un fractionnement que la base ne connaît pas encore ?"""
    if "split" not in fetched.columns:
        return False
    known = set(stored.index[stored["split"] > 0]) if "split" in stored.columns else set()
    return any(day not in known for day in fetched.index[fetched["split"] > 0])


def fx_symbol(base: str, currency: str) -> str:
    return f"{base}{currency}=X"


def fx_series(conn: sqlite3.Connection, base: str, currency: str, since: str | None = None, res: BarsResult | None = None) -> pd.Series | None:
    """Unités de `base` par unité de `currency` (inverse du cours Yahoo EURUSD=X)."""
    res = res or ensure_bars(conn, fx_symbol(base, currency), since=since)
    if res.df is None or res.df.empty:
        return None
    return (1.0 / res.df["close"]).rename(currency)


def _fred_history(ccy: str) -> pd.Series | None:
    """Taux court quotidien de `ccy` en décimal (FRED, depuis RATE_HISTORY_START), ou None. Conservé
    RATE_CACHE_SECONDS, succès comme échec : une page n'interroge pas FRED à chaque affichage."""
    cached = _RATE_CACHE.get(ccy)
    if cached is not None and time.monotonic() - cached[0] < RATE_CACHE_SECONDS:
        return cached[1]
    from patrick.data.sources import fred_source
    raw = fred_source.download_series(ccy, FRED_RATE_SERIES[ccy], RATE_HISTORY_START)
    series = None
    if raw is not None and len(raw.dropna()):
        series = raw.dropna().astype(float) / 100.0
        if isinstance(series.index, pd.DatetimeIndex):
            series = series.sort_index()
    _RATE_CACHE[ccy] = (time.monotonic(), series)
    return series


def _fred_enabled(ccy: str) -> bool:
    return bool(os.environ.get("FRED_API_KEY")) and ccy in FRED_RATE_SERIES


def reference_rate_history(currencies: set[str]) -> dict[str, pd.Series]:
    """Taux court quotidien de chaque devise connue de FRED (clé FRED_API_KEY définie) : le financement d'un CFD
    à une date passée utilise le taux de CE jour-là, pas le taux actuel."""
    out: dict[str, pd.Series] = {}
    for ccy in sorted(currencies):
        series = _fred_history(ccy) if _fred_enabled(ccy) else None
        if series is not None and isinstance(series.index, pd.DatetimeIndex):
            out[ccy] = series
    return out


def reference_rates(currencies: set[str]) -> tuple[dict[str, float], list[str]]:
    """Taux court annuel par devise (FRED si FRED_API_KEY est défini, sinon constantes
    de `engine.DEFAULT_REF_RATES`) et avertissements à afficher."""
    rates: dict[str, float] = {}
    notes: list[str] = []
    for ccy in sorted(currencies):
        value = None
        if _fred_enabled(ccy):
            series = _fred_history(ccy)
            if series is not None:
                value = float(series.iloc[-1])
        if value is None:
            value = DEFAULT_REF_RATES.get(ccy, 0.03)
            notes.append(f"taux de référence {ccy} : constante {value:.2%} (FRED indisponible ou non configuré)")
        rates[ccy] = value
    return rates, notes


SINCE_MARGIN_DAYS = 60


def history_start(orders: list[dict], opened_on=None) -> str | None:
    """Première date de cotation utile pour rejouer `orders` (B20) : la plus ancienne de l'ouverture et du premier ordre, moins
    `SINCE_MARGIN_DAYS` (jours fériés, dernière clôture avant l'ouverture), ramenée au 1er du mois pour que les stratégies proches
    partagent la même lecture. None : tout l'historique."""
    dates = [pd.Timestamp(o["ts"]) for o in orders if o.get("ts")]
    if opened_on:
        dates.append(pd.Timestamp(opened_on))
    if not dates:
        return None
    return (min(dates) - pd.Timedelta(days=SINCE_MARGIN_DAYS)).replace(day=1).date().isoformat()


def build_market(conn: sqlite3.Connection, orders: list[dict], base: str = "EUR",
                 with_rates: bool = True, opened_on=None) -> tuple[MarketData, list[str]]:
    """Données de marché pour rejouer `orders` : barres de chaque symbole (depuis `history_start`), change de
    chaque devise étrangère, taux de référence des devises des CFD."""
    market = MarketData(base_currency=base)
    since = history_start(orders, opened_on)
    notes: list[str] = []
    currencies: set[str] = set()
    cfd_currencies: set[str] = set()
    bars = ensure_many(conn, [o["symbol"] for o in orders], since)
    for o in orders:
        sym = o["symbol"]
        if sym not in market.bars:
            res = bars[sym]
            if res.df is None:
                notes.append(f"{sym} : aucune cotation disponible")
                continue
            market.bars[sym] = res.df
            if res.status == "stored":
                notes.append(f"{sym} : cotations hors ligne (dernière donnée stockée {res.df.index[-1].date()})")
        currencies.add(o["currency"])
        if o["instrument_kind"] == "cfd":
            cfd_currencies.add(o["currency"])
    foreign = sorted(currencies - {base})
    rates = ensure_many(conn, [fx_symbol(base, ccy) for ccy in foreign], since)
    for ccy in foreign:
        s = fx_series(conn, base, ccy, since=since, res=rates[fx_symbol(base, ccy)])
        if s is None:
            notes.append(f"change {base}/{ccy} indisponible")
        else:
            market.fx[ccy] = s
    if with_rates and cfd_currencies:
        market.ref_rates, rate_notes = reference_rates(cfd_currencies)
        market.ref_rate_history = reference_rate_history(cfd_currencies)
        notes.extend(rate_notes)
    return market, notes
