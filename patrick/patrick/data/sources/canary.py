"""Cinq titres témoins demandés à Yahoo avant la passe de nuit (DN24) : si le fournisseur change de format, c'est dit tout de suite et non par des milliers
de prédictions manquantes. Un titre par famille : indice, action américaine, action européenne, devise, matière première.

Yahoo est interrogé comme le fait le reste du programme (`yfinance_source`). Le résultat du jour est gardé dans le cache, `/sante` le lit ; aucun cours
n'est écrit dans le magasin."""
from __future__ import annotations

import datetime as dt
import json
import logging

import numpy as np
import pandas as pd

from patrick.core import atomic, paths
from patrick.data.sources import net, yfinance_source

logger = logging.getLogger(__name__)

SYMBOLS = ("^GSPC", "AAPL", "MC.PA", "EURUSD=X", "GC=F")
COLUMNS = ("Open", "High", "Low", "Close", "Volume")
WINDOW_DAYS, MIN_BARS, MAX_AGE_DAYS = 30, 10, 7                      # 7 jours : le plus long pont des places témoins
RANGE_TOL = 0.01                                                     # Yahoo arrondit ses extrêmes ; 1 % ne rate pas une colonne échangée
FILE = "canary.json"


def problem(frame: pd.DataFrame | None, today: dt.date) -> str | None:
    """Ce qui cloche dans une réponse : `empty`, `columns`, `dates`, `values`, `late_title`, ou None."""
    if frame is None or not len(frame):
        return "empty"
    try:
        bars = pd.DataFrame({c: col.iloc[:, 0] if isinstance(col := frame[c], pd.DataFrame) else col for c in COLUMNS})
    except KeyError:
        return "columns"
    if not isinstance(bars.index, pd.DatetimeIndex) or not bars.index.is_monotonic_increasing:
        return "dates"
    prices = bars[list(COLUMNS[:4])]
    if not all(pd.api.types.is_numeric_dtype(t) for t in prices.dtypes):
        return "values"
    prices = prices.dropna()
    if len(prices) < MIN_BARS or not np.isfinite(prices.to_numpy()).all() or (prices <= 0).any(axis=None) \
            or (prices["Close"] > prices["High"] * (1 + RANGE_TOL)).any() or (prices["Close"] < prices["Low"] * (1 - RANGE_TOL)).any():
        return "values"
    return "late_title" if (today - prices.index[-1].date()).days > MAX_AGE_DAYS else None


def run(now: dt.datetime | None = None, fetch=None) -> dict:
    """Interroge les témoins, garde et rend `{at, titles: [{symbol, problem}]}`."""
    now, fetch = now or dt.datetime.now(dt.UTC), fetch or yfinance_source.raw_bars
    start, titles = (now.date() - dt.timedelta(days=WINDOW_DAYS)).isoformat(), []
    for symbol in SYMBOLS:
        try:
            found = problem(fetch(symbol, start), now.date())
        except Exception as exc:  # noqa: BLE001 -- frontière fournisseur : une réponse illisible est justement ce qu'on cherche
            logger.warning("témoin %s : %s", symbol, net.safe_error(exc))
            found = "empty"
        titles.append({"symbol": symbol, "problem": found})
    out = {"at": now.isoformat(), "titles": titles}
    atomic.write_json(paths.cache_dir() / FILE, out)
    return out


def last() -> dict | None:
    """Le dernier essai gardé sur ce PC."""
    try:
        return json.loads((paths.cache_dir() / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
