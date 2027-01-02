"""Robust Yahoo Finance download -- reuses the pattern established in
VIX_FINAL_FEATURES/VIX_PURGED_CV: a single batch call for the main lot
(fast), then a ticker-by-ticker fallback for tickers with short history or
unstable in batch, so one broken ticker doesn't lose the whole lot.
"""
from __future__ import annotations

import time

import pandas as pd

from patrick.core.clock import parse_utc, utc_now
from patrick.core.lazy import lazy_module
from patrick.data.sources import net
from patrick.storage.cache_manager import LocalCache

yf = lazy_module("yfinance")                 # A48 (200 idées) : chargé au premier téléchargement, pas au démarrage


YAHOO_RETRIES = 1                            # reprise interne à yfinance, 1 s après une panne passagère ; le repli individuel vient ensuite


def _yahoo(tickers, start: str) -> pd.DataFrame:
    """`yf.download` avale ses erreurs et rend un tableau vide : la reprise ne peut se faire que dans yfinance, par son propre réglage."""
    yf.config.network.retries = YAHOO_RETRIES
    return yf.download(tickers, start=start, auto_adjust=True, progress=False)


def raw_bars(ticker: str, start: str) -> pd.DataFrame:
    """La réponse de Yahoo telle quelle, sans cache ni contrôle (titres témoins, `canary.py`)."""
    return _yahoo(ticker, start)


def _written_since(cache: LocalCache, key: str, asked) -> bool:
    """La copie en cache a-t-elle été écrite après `asked` ? Une demande « fraîche » qui a attendu un autre téléchargement peut la prendre."""
    stamp = cache.read_meta(key).get("updated_at")
    return bool(stamp) and parse_utc(stamp) >= asked


def _clean_col(ticker: str) -> str:
    return ticker.replace("^", "IDX_").replace("-", "_")


def clean_symbol(ticker: str) -> str:
    """Public version of `_clean_col`, so the pipeline can recover a
    symbol's column name without depending on an internal module detail."""
    return _clean_col(ticker)


OVERLAP_DAYS = 40                            # fenêtre redemandée à chaque lot (OP10)
COPY_MAX_AGE_DAYS = 7                        # un historique complet est retéléchargé au moins une fois par semaine
MIN_OVERLAP_BARS = 10
OVERLAP_RTOL = 5e-6                          # le bruit de Yahoo d'une requête à l'autre (`store.NOISE_RTOL`)


def _same_history(copy: pd.Series, recent: pd.Series, since: pd.Timestamp) -> bool:
    """Les barres redemandées sont-elles celles de la copie (dates et valeurs) ? La dernière barre de la copie, prise en séance, ne compte
    pas. Un dividende ou une division change tout ce qui le précède : le recouvrement le voit."""
    old = copy[copy.index >= since].iloc[:-1]
    if len(old) < MIN_OVERLAP_BARS or not len(recent) or recent.index[-1] < copy.index[-1]:
        return False
    new = recent[recent.index <= old.index[-1]]
    return old.index.equals(new.index) and bool(((new - old).abs() <= OVERLAP_RTOL * old.abs()).all())


def download_batch(tickers: list[str], start: str) -> pd.DataFrame:
    """Clôtures d'un lot. Une série dont l'historique complet a été téléchargé depuis moins de `COPY_MAX_AGE_DAYS` jours n'est redemandée que
    sur `OVERLAP_DAYS` jours ; si ces barres diffèrent de la copie, son historique entier est retéléchargé. Les demandes courtes
    (bandeau des variations) vont toujours directement au fournisseur."""
    since = pd.Timestamp(utc_now().date()) - pd.Timedelta(days=OVERLAP_DAYS)
    if pd.Timestamp(start) > since - pd.Timedelta(days=365):
        return _full_batch(tickers, start)
    asked = utc_now()
    with net.single_flight(f"batch_{start}"):                    # un seul lot à la fois, tous programmes confondus (CO18)
        return _batch_by_overlap(sorted(set(tickers)), start, since, asked)


RECENT_KEY = "batch_recent"                  # dernières barres redemandées, relues par le programme qui attendait


def _recent_bars(cache: LocalCache, names: list[str], since: pd.Timestamp, asked) -> pd.DataFrame:
    """Barres récentes de `names`. Celles qu'un autre programme a téléchargées pendant qu'on attendait (après `asked`) ne sont pas redemandées."""
    key, day = f"{RECENT_KEY}_{since.date()}", str(since.date())
    done = cache.load_dataframe(key, max_age_days=1) if _written_since(cache, key, asked) else None
    missing = [t for t in names if done is None or _clean_col(t) not in done.columns]
    fresh = _full_batch(missing, day)
    if done is None:
        table = fresh
    elif fresh.empty:
        return done
    else:
        table = pd.concat([done, fresh], axis=1).sort_index()
    if len(table):
        cache.save_dataframe(key, table, max_age_days=1)
    return table


def _batch_by_overlap(names: list[str], start: str, since: pd.Timestamp, asked) -> pd.DataFrame:
    cache = LocalCache()
    copies, out = {}, {}
    for t in names:
        key = f"batch_{_clean_col(t)}_{start}"
        kept = cache.load_dataframe(key, max_age_days=COPY_MAX_AGE_DAYS)
        if kept is not None and _written_since(cache, key, asked):
            out[_clean_col(t)] = kept.iloc[:, 0]                 # historique entier que l'autre programme vient d'écrire
        elif kept is not None:
            copies[t] = kept.iloc[:, 0]
    known = list(copies)
    recent = _recent_bars(cache, known, since, asked)
    for t in known:
        col = _clean_col(t)
        bars = recent[col].dropna() if col in recent.columns else pd.Series(dtype=float)
        if _same_history(copies[t], bars, since):
            out[col] = pd.concat([copies[t][copies[t].index < since], bars[bars.index >= since]])
    full = _full_batch([t for t in names if _clean_col(t) not in out], start)
    for col in full.columns:
        out[col] = full[col].dropna()
        if len(out[col]) > MIN_OVERLAP_BARS:
            cache.save_dataframe(f"batch_{col}_{start}", out[col].to_frame(), max_age_days=COPY_MAX_AGE_DAYS)
    columns = [c for c in dict.fromkeys(_clean_col(t) for t in names) if c in out]       # l'ordre du fournisseur : alphabétique
    if not any(len(out[c]) for c in columns):
        return full
    frame = pd.concat([out[c].rename(c) for c in columns], axis=1).sort_index()
    frame.index.name = "Date"
    return frame


def _full_batch(tickers: list[str], start: str) -> pd.DataFrame:
    if not tickers:
        return pd.DataFrame()
    raw = _yahoo(tickers, start)
    if isinstance(raw.columns, pd.MultiIndex):
        raw = raw["Close"]
    elif "Close" in raw.columns:
        raw = raw[["Close"]]
        raw.columns = tickers
    raw.columns = [_clean_col(c) for c in raw.columns]
    return raw


def _fetch_one(ticker: str, start: str) -> pd.Series | None:
    try:
        s = _yahoo(ticker, start)["Close"]
        if isinstance(s, pd.DataFrame):
            s = s.iloc[:, 0]
        s = s.copy()
        s.name = _clean_col(ticker)
        return s
    except Exception as e:  # noqa: BLE001 -- provider boundary: one failing ticker never loses the others
        print(f"  [WARN] yfinance {ticker}: {net.safe_error(e)}")
        return None


_FRESH_REQUESTS: set[tuple[str, str]] = set()
_FRESH_OHLC_REQUESTS: set[tuple[str, str]] = set()       # à part : `ingest` télécharge la cible aussitôt, bien avant que le pool lise l'OHLC


def request_fresh(ticker: str, start: str) -> None:
    """Le prochain `download_one` et le prochain `download_ohlc` de cette série la retéléchargeront au lieu de la lire en cache (une fois
    chacun). Une demande plutôt qu'un argument : la signature de `download_target` reste celle que ses appelants (et leurs doublures
    d'essai) connaissent."""
    _FRESH_REQUESTS.add((ticker, start))
    _FRESH_OHLC_REQUESTS.add((ticker, start))


def download_one(ticker: str, start: str, fresh: bool = False) -> pd.Series | None:
    """Une série, par le cache disque de 7 jours. `fresh=True` : retéléchargée quoi qu'il arrive (le cache disque est réécrit) ; si le
    fournisseur ne répond pas, la copie en cache sert de secours. Pas de second cache dans le processus : sans expiration, il rendait
    l'ancienne série à l'expiration de la copie sur disque, réenregistrée avec une date neuve (`serve` et le worker vivent des jours)."""
    if (ticker, start) in _FRESH_REQUESTS:
        _FRESH_REQUESTS.discard((ticker, start))
        fresh = True
    key = f"series_{_clean_col(ticker)}_{start}"
    asked = utc_now()
    cache = LocalCache()
    cached = cache.load_dataframe(key, max_age_days=7)
    if cached is not None and not fresh:
        return cached.iloc[:, 0].copy()
    with net.single_flight(key):
        again = cache.load_dataframe(key, max_age_days=7)
        if again is not None and (not fresh or _written_since(cache, key, asked)):       # un autre programme vient de la télécharger
            return again.iloc[:, 0].copy()
        s = _fetch_one(ticker, start)
        if s is not None and (not fresh or not s.dropna().empty):
            cache.save_dataframe(key, s.to_frame(), max_age_days=7)
            return s.copy()
    return cached.iloc[:, 0].copy() if cached is not None else s


def _business_day_coverage(frame, window_start=None):
    """Part des jours ouvrés renseignés (`DataFrame` : par colonne ; `Series` : un nombre), depuis `window_start` si donné (fenêtre
    récente des portes de qualité, `DataQualityConfig.window_years`), sinon sur tout l'index. Une fenêtre vide compte pour 0."""
    rows = frame.index.dayofweek < 5
    if window_start is not None:
        rows &= frame.index >= window_start
    if isinstance(frame, pd.DataFrame):
        return frame.loc[rows].notna().mean().fillna(0.0)
    return float(frame.loc[rows].notna().mean()) if rows.any() else 0.0


def download_universe(tickers: list[str], start: str, coverage_min: float = 0.85,
                       t0: float | None = None, issues: list | None = None,
                       return_unfilled: bool = False, rejected: dict | None = None,
                       window_start: pd.Timestamp | None = None):
    """Downloads a universe of tickers with an individual fallback for
    failures/low coverage. Returns a DataFrame indexed by date, one column
    per retained ticker.

    `issues` (Phase 6.5, P6.5): if provided, every ticker excluded by THIS
    coverage filter (the only one already in place here) adds a
    `QualityIssue` to it -- the real reason observed at the decision point,
    not reconstructed after the fact. The other quality checks (frozen
    prices, gaps, outlier returns, early series end) run separately in
    `data/ingest.py` on the surviving series, via `data/quality.py`.

    `return_unfilled=True`: returns `(filled, unfilled)` -- `unfilled` holds
    the closes as REPORTED (no forward fill), on the same columns. The
    quality gates must run on it: forward-filling a holiday bridge turns it
    into "identical closes" (measured on real data, 2000-2026: max run of
    identical reported closes 2-3 on every liquid future/index, 4-12 once
    forward-filled -- GC=F, ^VIX, EURUSD=X excluded as "frozen" for that
    reason alone).

    `rejected`: if provided, receives `{column: reported closes}` of every
    ticker dropped for low coverage -- what the provider still serves of a
    series whose history it truncated (`data/history_repair.py`). A ticker
    the fallback then keeps from the 7-day disk cache stays in it: that copy
    is older than the bars just served (`ingest._follow_served_bars`).

    `window_start` (ADR 0035) : la couverture se mesure sur les jours ouvrés depuis cette date seulement (fenêtre récente), pas
    depuis `start` -- une série qui commence en 2014 (BTC) n'est plus écartée pour ses années d'avant. `None` : tout l'index.
    """
    from patrick.data.quality import QualityIssue

    t0 = t0 or time.time()
    raw = download_batch(tickers, start)
    if len(raw):
        # Coverage "of business days populated" -- measured on business days
        # only: a weekend-trading ticker in the batch (BTC-USD) adds Saturday/
        # Sunday rows to the union index and used to drag every exchange-
        # traded ticker to ~5/7 coverage (^VIX excluded at 81.9%).
        coverage = _business_day_coverage(raw, window_start)
        low_coverage = coverage[coverage < coverage_min]
        if issues is not None:
            for col, cov in low_coverage.items():
                issues.append(QualityIssue(col, "couverture_insuffisante",
                                            f"{cov:.1%} of business days populated (threshold {coverage_min:.0%})"))
        if rejected is not None:
            for col in low_coverage.index:
                rejected[col] = raw[col].dropna()
        unfilled = raw.loc[:, coverage >= coverage_min].dropna(how="all")
        raw = unfilled.ffill()
    else:
        unfilled = raw.copy()
    kept = set(raw.columns) if len(raw) else set()
    missing = [t for t in tickers if _clean_col(t) not in kept]
    for t in missing:
        s = download_one(t, start)
        if s is None:
            if issues is not None:
                issues.append(QualityIssue(_clean_col(t), "echec_telechargement",
                                            "no data returned by yfinance (individual fallback)"))
            continue
        s_reported = s.reindex(raw.index) if len(raw) else s
        if len(raw):
            s = s.reindex(raw.index).ffill()
        cov = _business_day_coverage(s_reported, window_start)
        if cov >= coverage_min:
            raw[s.name] = s
            unfilled[s.name] = s_reported
        else:
            if rejected is not None:
                # jamais par-dessus les barres du lot : `download_one` relit un cache disque de 7 jours, le lot vient d'être téléchargé
                rejected.setdefault(s.name, s_reported.dropna())
            if issues is not None:
                issues.append(QualityIssue(s.name, "couverture_insuffisante",
                                            f"{cov:.1%} of business days populated (threshold {coverage_min:.0%})"))
    since = f" since {pd.Timestamp(window_start).date()}" if window_start is not None else ""
    print(f"  [yfinance] {raw.shape[1] if len(raw) else 0}/{len(tickers)} tickers kept "
          f"(coverage>={coverage_min:.0%}{since}) in {time.time()-t0:.1f}s")
    if return_unfilled:
        return raw, unfilled.reindex(columns=raw.columns) if len(raw) else unfilled
    return raw


def download_target(symbol: str, start: str, fresh: bool = False) -> pd.Series:
    """`fresh=True`, ou `request_fresh` juste avant (ingestion forcée : prédiction du jour, relance) : la cible est retéléchargée. Sans cela elle sortait du cache de
    7 jours de `download_one`, et un modèle pouvait rester jusqu'à une semaine sans voir la barre du jour : aucun nouveau signal, alors que
    tout son univers, lui, était à jour (série `000001.SS` en cache depuis 7 jours le 2026-11-13)."""
    s = download_one(symbol, start, fresh=fresh)
    if s is None or s.dropna().empty:
        raise RuntimeError(f"Could not fetch target '{symbol}' via yfinance.")
    return s.rename(_clean_col(symbol))


def _fetch_ohlc(symbol: str, start: str) -> pd.DataFrame | None:
    try:
        df = _yahoo(symbol, start)
        if isinstance(df.columns, pd.MultiIndex):
            df = df.droplevel(1, axis=1)
        cols = [c for c in ("Open", "High", "Low", "Close") if c in df.columns]
        if len(cols) < 4:
            return None
        return df[list(cols)].dropna(how="all").copy()
    except Exception as e:  # noqa: BLE001 -- provider boundary, OHLC is optional
        print(f"  [WARN] yfinance OHLC {symbol}: {net.safe_error(e)}")
        return None


def _keep_cached_history(cache: LocalCache, key: str, df: pd.DataFrame) -> pd.DataFrame:
    """`df` complété par la copie en cache, quel que soit son âge, quand le fournisseur n'en sert plus qu'un bout. L'OHLC n'est dans aucun
    instantané du magasin : cette copie est son seul historique. Celle de `CT=F` a été remplacée par une barre le 18/12/2026."""
    from patrick.data.history_repair import KEEP_BARS

    if not 0 < len(df) <= KEEP_BARS:
        return df
    stored = cache.load_dataframe(key, max_age_days=36_500)
    if stored is None or stored.empty or stored.index[0] >= df.index[0]:
        return df
    return pd.concat([stored[~stored.index.isin(df.index)], df]).sort_index()


def download_ohlc(symbol: str, start: str, fresh: bool = False) -> pd.DataFrame | None:
    """OHLC for a single symbol -- used by realized-vol estimators
    (Parkinson/GK/RS/Yang-Zhang), which only need the target, not the whole
    universe (see VIX_OHLC_VOL scope).

    The result is cached on disk by `(symbol, start)` for 7 days to avoid
    repeated downloads during a grid scan or a multi-fold run: the same
    OHLC dataset is read multiple times over the same history, with no
    added value in re-downloading it from Yahoo.

    `fresh=True`, ou `request_fresh` juste avant (ingestion forcée : prédiction du jour) : retéléchargé quoi qu'il arrive, la copie en cache
    sert de secours si le fournisseur ne répond pas (exception ou cadre vide), sans être réécrite. Sans cela, l'OHLC restait arrêté jusqu'à
    7 jours en arrière alors que le cours de la cible était à jour, et les vols OHLC du jour, prolongées par report, étaient fausses (au moins 42 % des
    signaux des modèles qui en lisent une, du 08 au 22/12/2026).

    Une réponse tronquée (`CT=F`, `CC=F` : la barre du jour seulement) s'ajoute à la copie en cache au lieu de la remplacer.

    Pas de second cache dans le processus : sans expiration, il rendait l'ancien cadre à l'expiration de la copie sur disque, qui était
    alors réenregistré avec une date neuve (`serve` et le worker vivent des jours).
    """
    if (symbol, start) in _FRESH_OHLC_REQUESTS:
        _FRESH_OHLC_REQUESTS.discard((symbol, start))
        fresh = True
    cache_key = f"ohlc_{_clean_col(symbol)}_{start}"
    asked = utc_now()
    cache = LocalCache()
    cached = cache.load_dataframe(cache_key, max_age_days=7)
    if cached is not None and not fresh:
        return cached
    with net.single_flight(cache_key):
        again = cache.load_dataframe(cache_key, max_age_days=7)
        if again is not None and (not fresh or _written_since(cache, cache_key, asked)):  # un autre programme vient de le télécharger
            return again
        df = _fetch_ohlc(symbol, start)
        if df is not None and not (fresh and df.empty):
            df = _keep_cached_history(cache, cache_key, df)
            if len(df):                                      # une réponse vide n'efface pas la copie d'avant
                cache.save_dataframe(cache_key, df, max_age_days=7)
            return df
    if cached is None:
        return df
    last_bar = f"arrêtée au {cached.index[-1].date()}" if len(cached) else "vide"
    print(f"  [WARN] yfinance OHLC {symbol}: pas de réponse, copie en cache {last_bar}")
    return cached
