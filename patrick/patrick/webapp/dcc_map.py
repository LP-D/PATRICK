"""Carte des corrélations dynamiques entre cibles (D35 des 200 idées, 2026-12-08), pour la page Portefeuille.

Les corrélations conditionnelles du DCC-GARCH (`tracking/dcc.correlation_path`) sur les rendements journaliers des cibles choisies, une
date par semaine sur trois ans, lues dans le lac local (première colonne de chaque instantané `raw_<symbole>`, jamais de requête au
fournisseur). ~5 s pour huit actifs (un GARCH par actif, puis le DCC) : le bloc ne se calcule qu'à son ouverture, et le résultat est gardé
une heure par jeu de cibles. Chaque case porte une classe de couleur par tranche de 0,1 (`dcc-b-10` à `dcc-b10`) : le curseur de date
(`static/dcc_map.js`) ne fait que changer ces classes.
"""
from __future__ import annotations

import threading
import time

import numpy as np
import pandas as pd

DEFAULT_SYMBOLS = ("^GSPC", "^STOXX50E", "^N225", "GC=F", "CL=F", "EURUSD=X", "BTC-USD", "^TNX")
MAX_SYMBOLS = 10
YEARS = 3
EVERY = 5
TTL_S = 3600

_cache: dict[tuple, tuple[float, dict]] = {}
_lock = threading.Lock()


def corr_class(v: float) -> str:
    """Classe de couleur d'une corrélation : tranche de 0,1 arrondie vers zéro, de `dcc-b-10` à `dcc-b10`."""
    k = int(np.trunc(max(-1.0, min(1.0, float(v))) * 10))
    return f"dcc-b{k}"


def parse_symbols(raw: str | None) -> list[str]:
    syms = [s.strip() for s in (raw or "").split(",") if s.strip()] or list(DEFAULT_SYMBOLS)
    return list(dict.fromkeys(syms))[:MAX_SYMBOLS]


def returns_frame(symbols: list[str], store) -> tuple[pd.DataFrame, list[str]]:
    """Rendements simples journaliers (jours ouvrés, trous de 3 jours au plus comblés) des cibles trouvées dans le lac ; les absentes
    sont rendues à part."""
    cols, missing = {}, []
    for s in symbols:
        try:
            df = store.load(f"raw_{s}")
        except (FileNotFoundError, KeyError, ValueError, OSError):
            df = None
        if df is None or df.empty:
            missing.append(s)
            continue
        cols[s] = df.iloc[:, 0]
    if len(cols) < 2:
        return pd.DataFrame(), missing
    px = pd.DataFrame(cols)
    px = px[px.index.dayofweek < 5].ffill(limit=3)
    ret = px.pct_change(fill_method=None).replace([np.inf, -np.inf], np.nan).dropna()
    return ret.tail(252 * YEARS), missing


def build(symbols: list[str], store=None) -> dict:
    """`{symbols, dates, matrices, classes, a, b, persistence, missing, error}` ; `classes[d][i][j]` : classe de couleur de la case."""
    key = tuple(symbols)
    with _lock:
        hit = _cache.get(key)
        if hit and time.monotonic() - hit[0] < TTL_S:
            return hit[1]
    from patrick.data.store import DataStore
    from patrick.tracking import dcc
    store = store or DataStore()
    ret, missing = returns_frame(symbols, store)
    if ret.shape[1] < 2 or len(ret) < 250:
        return {"symbols": list(ret.columns), "dates": [], "matrices": [], "classes": [], "missing": missing, "error": "too_short"}
    out = dcc.correlation_path(ret, every=EVERY)
    out["classes"] = [[[corr_class(v) for v in row] for row in m] for m in out["matrices"]]
    out.update(missing=missing, error=None)
    with _lock:
        if len(_cache) > 8:
            _cache.clear()
        _cache[key] = (time.monotonic(), out)
    return out
