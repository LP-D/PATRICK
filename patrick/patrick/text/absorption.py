"""Vitesse d'absorption d'une nouvelle : combien de minutes avant que la moitié de l'agitation du cours soit passée (QT47).

Mesurer la demi-vie sur le sens final du mouvement est un piège : même pour un cours tiré au hasard, « la moitié du chemin » tombe alors
au milieu de la fenêtre. On mesure donc l'agitation en trop : |rendement| de chaque barre de 5 minutes après l'heure de PUBLICATION, rapporté
à la moyenne du même titre autour de la même heure locale (± `NEAR` barres) sur les `BASE_DAYS` séances PRÉCÉDENTES, moins 1. Les heures qui
suivent une autre dépêche n'entrent pas dans cette normale. Sans effet, le cumul reste autour de 0.
- la même mesure sur l'heure qui PRÉCÈDE la publication sert de témoin : si elle est aussi agitée, la dépêche raconte un mouvement déjà fait ;
- la demi-vie n'est donnée que si l'agitation d'après est nettement positive ET dépasse celle d'avant (intervalles à 95 %, tirage par jour
  entier) ; sinon « insuffisant » ;
- une dépêche ne compte que si toutes les barres de sa fenêtre existent (marché ouvert) et si aucune autre du même titre ne la chevauche ;
- argent : suivre le mouvement déjà fait à l'heure où PATRICK voit la dépêche (`first_seen_at`), jusqu'à la fin de la fenêtre, moins les coûts.
Précision : une barre (5 minutes), et l'heure imprimée par la source, parfois arrondie à l'heure pleine.

    python -m patrick.text.absorption            (télécharge les barres de 5 minutes de Yahoo, gratuites sur 60 jours ; n'écrit rien)
"""
from __future__ import annotations

import logging

import numpy as np
import pandas as pd

log = logging.getLogger(__name__)
BAR = pd.Timedelta(minutes=5)
WINDOW = 24                 # barres après la publication : 2 heures
BEFORE = 12                 # barres témoins avant : 1 heure
BASE_DAYS = 20
MIN_BASE = 28               # lectures calmes exigées pour une normale
NEAR = 3                    # la normale d'une heure lit aussi ses voisines : une moyenne de peu de points gonflerait le rapport
MIN_EVENTS = 40
COST_BPS = 7.0              # par côté : commission 5 + écart 2


def _bars(close: pd.Series, news=()) -> pd.DataFrame:
    """Rendement absolu de chaque barre contiguë rapporté à sa normale : même heure locale, séances précédentes, hors suites de dépêches."""
    close = close.dropna()
    close = close[~close.index.duplicated(keep="last")].sort_index()
    r = np.log(close).diff()
    r[close.index.to_series().diff() != BAR] = np.nan
    a = r.abs()
    calm = a.copy()
    for t in news:
        calm[(calm.index >= t.floor(BAR)) & (calm.index < t.floor(BAR) + WINDOW * BAR)] = np.nan
    grid = calm.groupby([close.index.date, close.index.hour * 60 + close.index.minute]).first().unstack()     # une ligne par jour, une colonne par heure
    seen = grid.notna().rolling(BASE_DAYS, min_periods=1).sum().shift(1)
    total = grid.fillna(0.0).rolling(BASE_DAYS, min_periods=1).sum().shift(1)
    near = {"window": 2 * NEAR + 1, "center": True, "min_periods": 1}
    readings = seen.T.rolling(**near).sum()
    level = (total.T.rolling(**near).sum() / readings).where(readings >= MIN_BASE).T
    row, col = grid.index.get_indexer(close.index.date), grid.columns.get_indexer(close.index.hour * 60 + close.index.minute)
    base = pd.Series(level.to_numpy()[row, col], index=close.index)
    out = pd.DataFrame({"close": close, "excess": a / base.where(base > 0) - 1})
    out.index = out.index.tz_convert("UTC")
    return out


def event_paths(events: pd.DataFrame, closes: dict[str, pd.Series]) -> tuple[pd.DataFrame, np.ndarray, dict]:
    """(une ligne par dépêche retenue, excès par barre de -BEFORE à WINDOW-1, comptes des écartées). `events` : symbol, published_at, known_at."""
    kept, paths = [], []
    left_out = {"no_price": 0, "market_closed": 0, "overlap": 0}
    for symbol, g in events.sort_values("published_at").groupby("symbol"):
        if symbol not in closes or closes[symbol].dropna().empty:
            left_out["no_price"] += len(g)
            continue
        bars = _bars(closes[symbol], g["published_at"])
        busy_until = pd.Timestamp.min.tz_localize("UTC")
        for e in g.itertuples():
            start = e.published_at.floor(BAR)
            want = pd.date_range(start - BEFORE * BAR, periods=BEFORE + WINDOW, freq=BAR)
            x = bars["excess"].reindex(want).to_numpy()
            if start < busy_until:
                left_out["overlap"] += 1
                continue
            busy_until = start + WINDOW * BAR
            if not np.isfinite(x).all():
                left_out["market_closed"] += 1
                continue
            net = np.nan
            seen = e.known_at.ceil(BAR)                        # première barre qui commence après que PATRICK a vu la dépêche
            if start < seen < busy_until - BAR:
                p0, p1, p2 = (float(bars["close"].at[t]) for t in (start - BAR, seen - BAR, busy_until - BAR))
                net = float(np.sign(p1 / p0 - 1) * (p2 / p1 - 1) - 2 * COST_BPS / 1e4) if p1 != p0 else np.nan
            kept.append({"symbol": symbol, "published_at": e.published_at, "day": start.date(),
                         "seen_after_min": (e.known_at - e.published_at).total_seconds() / 60, "net_after_seen": net})
            paths.append(x)
    cols = ["symbol", "published_at", "day", "seen_after_min", "net_after_seen"]
    return pd.DataFrame(kept, columns=cols), np.array(paths).reshape(len(paths), BEFORE + WINDOW), left_out


def half_life(mean_excess: np.ndarray) -> float:
    """Minutes avant que le cumul atteigne la moitié de son total, interpolées dans la barre."""
    cum = np.r_[0.0, np.cumsum(mean_excess)]
    half = cum[-1] / 2
    k = int(np.argmax(cum >= half))
    return float((k - 1 + (half - cum[k - 1]) / (cum[k] - cum[k - 1])) * BAR.total_seconds() / 60)


def _by_day(values: np.ndarray, days, n_boot: int, seed: int) -> np.ndarray:
    """Moyennes de `values` sur des jours entiers retirés au hasard : deux dépêches du même jour partagent le même marché."""
    codes, uniq = pd.factorize(pd.Series(days))
    sums = np.zeros((len(uniq), values.shape[1]))
    np.add.at(sums, codes, values)
    sizes = np.bincount(codes)
    draw = np.random.default_rng(seed).integers(0, len(uniq), (n_boot, len(uniq)))
    return sums[draw].sum(axis=1) / sizes[draw].sum(axis=1)[:, None]


def measure(events: pd.DataFrame, closes: dict[str, pd.Series], n_boot: int = 2000, seed: int = 0) -> dict:
    kept, paths, left_out = event_paths(events, closes)
    out = {"n": len(kept), "n_symbols": int(kept["symbol"].nunique()), "n_days": int(kept["day"].nunique()), "left_out": left_out,
           "half_life_min": None, "half_life_ci": None}
    if len(kept) < MIN_EVENTS:
        return {**out, "status": "insufficient"}
    boot = _by_day(paths, kept["day"], n_boot, seed)
    after, before = paths[:, BEFORE:], paths[:, :BEFORE]
    total, total_before = boot[:, BEFORE:].mean(axis=1), boot[:, :BEFORE].mean(axis=1)
    out.update(excess_after=float(after.mean()), excess_after_ci=_ci(total), excess_before=float(before.mean()), excess_before_ci=_ci(total_before),
               profile=[float(v) for v in paths.mean(axis=0)], seen_after_min=float(kept["seen_after_min"].median()))
    net = kept.dropna(subset=["net_after_seen"])
    out["n_tradable"] = len(net)
    if len(net) >= 20:
        out["net_after_seen"] = float(net["net_after_seen"].mean())
        out["net_after_seen_ci"] = _ci(_by_day(net[["net_after_seen"]].to_numpy(), net["day"], n_boot, seed)[:, 0])
    out["after_minus_before_ci"] = _ci(total - total_before)
    if min(out["excess_after_ci"][0], out["after_minus_before_ci"][0]) <= 0:
        return {**out, "status": "insufficient"}
    lives = [half_life(b) for b in boot[:, BEFORE:] if b.sum() > 0]
    return {**out, "status": "ok", "half_life_min": half_life(after.mean(axis=0)), "half_life_ci": _ci(np.array(lives))}


def _ci(x: np.ndarray) -> list[float]:
    return [float(v) for v in np.quantile(x, [0.025, 0.975])]


def load_events(conn, since) -> pd.DataFrame:
    """Première dépêche de chaque événement et de chaque titre, heure exacte exigée."""
    from patrick.text import clusters, store

    items = store.load_items(conn, start=since)
    if items.empty:
        return pd.DataFrame(columns=["symbol", "published_at", "known_at"])
    items = clusters.with_events(items[~items["date_only"].astype(bool) & ~items["item_id"].isin(store.set_aside_ids(conn))])
    seen = pd.to_datetime(items["first_seen_at"], utc=True, format="ISO8601")
    items = items.assign(published_at=pd.to_datetime(items["published_at"], utc=True, format="ISO8601"))
    items["known_at"] = seen.where(seen > items["published_at"], items["published_at"])
    ev = items.merge(store.load_links(conn)[["item_id", "symbol"]].drop_duplicates(), on="item_id")
    ev = ev.sort_values("published_at").drop_duplicates(["event_id", "symbol"])
    return ev[["symbol", "published_at", "known_at"]].reset_index(drop=True)


def download(symbols) -> dict[str, pd.Series]:
    """Barres de 5 minutes de Yahoo, index à l'heure de la place ; rien n'est écrit dans le cache."""
    import yfinance as yf

    out = {}
    for symbol in symbols:
        try:
            df = yf.Ticker(symbol).history(period="60d", interval="5m", prepost=False)
        except Exception as exc:  # noqa: BLE001 -- yfinance lève des erreurs de toute nature ; le titre est compté « sans cours »
            log.warning("barres de 5 minutes de %s : %s", symbol, type(exc).__name__)
            df = None
        if df is not None and len(df):
            out[symbol] = df["Close"]
    return out


def main(top: int = 40) -> dict:
    import json

    from patrick.tracking import db

    conn = db.connect()
    try:
        ev = load_events(conn, pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=59))
    finally:
        conn.close()
    ev = ev[ev["symbol"].isin(ev["symbol"].value_counts().head(top).index)]
    res = measure(ev, download(sorted(ev["symbol"].unique())))
    print(json.dumps({"dépêches": len(ev), **res}, ensure_ascii=False, indent=1))
    return res


if __name__ == "__main__":
    main()
