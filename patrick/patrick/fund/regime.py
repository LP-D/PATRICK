"""Régime de marché du jour (A11) : la classification de `research/phase9.py` branchée sur la page des fonds.

Entrées (Yahoo, cinq ans d'historique) : niveau du VIX et son centile sur 252 séances, rendement du S&P 500 sur 20 séances, volatilité
réalisée annualisée du S&P 500 sur 20 séances. Seuils par défaut de phase9 (`RegimeThresholds` : VIX 15 / 25 / 35 / 50, centiles 25 / 50 /
75 / 90, rendement 0 / -2 % / -8 %, volatilité 12 / 20 / 35 %). Un régime OBSERVÉ, jamais prédit.

Europe (QT6, ADR 0054), pour les fonds PEA : mêmes seuils sur l'EURO STOXX 50. Yahoo ne sert aucun indice de volatilité européen (`^V2TX`,
`^VSTOXX`, `^VDAX`, `^V1X.DE`, `^VCAC` : « not found » le 26/12/2026) ; la volatilité RÉALISÉE de l'indice sur 20 séances, en points, prend la
place du VIX, et son centile sur 252 séances celle du centile du VIX. Une volatilité réalisée réagit après coup, une implicite anticipe : les
deux régimes ne se comparent pas point par point.

Affiché à titre de contexte : par défaut, le pilote ne module PAS l'exposition selon le régime. L'option `stress_exposure` du pilote (QT7,
éteinte) le fait ; sa mesure est dans `docs/research/options-des-fonds-2026-12-26.md`.
"""
from __future__ import annotations

import datetime as dt
import math
import sqlite3

import numpy as np
import pandas as pd

from patrick.core.perf import TRADING_DAYS
from patrick.research import phase9

VIX, MARKET, EUROPE = "^VIX", "^GSPC", "^STOXX50E"
PCT_WINDOW, RET_WINDOW = TRADING_DAYS, 20
STRESSED = ("STRESS", "CRASH")                    # régimes où `stress_exposure` réduit l'exposition
ORDER = phase9.REGIME_LABELS                      # du plus calme au plus agité


def _series(payload: dict) -> pd.Series:
    dates, closes = payload.get("dates") or [], payload.get("closes") or []
    s = pd.Series(closes, index=pd.to_datetime(dates), dtype=float).dropna()
    return s[~s.index.duplicated(keep="last")].sort_index()


def daily(vix: pd.Series | None, market: pd.Series) -> pd.DataFrame | None:
    """Une ligne par jour classé : `vix`, `pct`, `ret`, `vol`, `label`, `confidence` ; chaque jour ne lit que son passé. `vix` None (Europe) :
    volatilité réalisée de l'indice, en points. None si l'historique est trop court."""
    if vix is None:
        vix = (np.log(market).diff().rolling(RET_WINDOW).std() * math.sqrt(TRADING_DAYS) * 100.0).dropna()
    df = pd.concat({"vix": vix, "px": market}, axis=1).dropna()
    if len(df) < PCT_WINDOW + 1:
        return None
    rets = np.log(df["px"]).diff()
    vix_pct = df["vix"].rolling(PCT_WINDOW).apply(lambda w: 100.0 * (w <= w[-1]).mean(), raw=True)
    ret20 = df["px"].pct_change(RET_WINDOW)
    vol20 = rets.rolling(RET_WINDOW).std() * math.sqrt(TRADING_DAYS)
    last = pd.concat({"vix": df["vix"], "pct": vix_pct, "ret": ret20, "vol": vol20}, axis=1).dropna()
    if last.empty:
        return None
    labels, confidence = phase9.classify_regime_daily(last["vix"], last["pct"], last["ret"], last["vol"])
    return last.assign(label=labels, confidence=confidence)


def classify(vix: pd.Series | None, market: pd.Series) -> dict | None:
    """Régime du dernier jour commun aux deux séries (`vix` None : Europe, voir `daily`), ou None si l'historique est trop court."""
    last = daily(vix, market)
    if last is None:
        return None
    labels, confidence = last["label"].tolist(), last["confidence"].tolist()
    row = last.iloc[-1]
    recent = labels[-RET_WINDOW:]
    label = str(labels[-1])
    # Europe : le niveau est la volatilité réalisée elle-même, déjà jugée par `vol20` ; le citer deux fois n'apprend rien.
    triggers = [name for name in _triggers(label, row) if vix is not None or name != "vix"]
    return {"day": last.index[-1].strftime("%Y-%m-%d"), "label": label, "confidence": float(confidence[-1]),
            "vix": float(row["vix"]), "vix_pct": float(row["pct"]), "ret20": float(row["ret"]), "vol20": float(row["vol"]),
            "triggers": triggers, "days_in_regime": _run_length(labels),
            "recent": {lab: recent.count(lab) for lab in ORDER}}


def _triggers(label: str, row: pd.Series, th: phase9.RegimeThresholds = phase9.DEFAULT_REGIME_THRESHOLDS) -> list[str]:
    """Critères qui placent le jour dans son régime (`vix`, `vix_pct`, `ret20`, `vol20`) ; vide pour CALM."""
    level = {"CRASH": "crash", "STRESS": "stress", "NORMAL": "normal"}.get(label)
    if level is None:
        return []
    ret_cut = {"crash": th.market_return_crash, "stress": th.market_return_stress, "normal": th.market_return_calm}[level]
    vol_cut = {"crash": th.realized_vol_crash, "stress": th.realized_vol_stress, "normal": th.realized_vol_calm}[level]
    hits = [("vix", row["vix"] >= getattr(th, f"{level}_vix")), ("vix_pct", row["pct"] >= getattr(th, f"{level}_vix_percentile")),
            ("ret20", row["ret"] <= ret_cut), ("vol20", row["vol"] >= vol_cut)]
    return [name for name, hit in hits if hit]


def _run_length(labels: list[str]) -> int:
    n = 0
    for lab in reversed(labels):
        if lab != labels[-1]:
            break
        n += 1
    return n


def _app_loader(symbol: str) -> dict:
    from patrick.webapp import market_data
    return market_data.price_history(symbol, "yfinance", "5y")


def current_europe(loader=None) -> dict | None:
    """Régime européen du jour (EURO STOXX 50, volatilité réalisée) ; None si la série manque."""
    market = _series((loader or _app_loader)(EUROPE))
    return None if market.empty else classify(None, market)


def for_wrapper(conn: sqlite3.Connection, wrapper: str, today: dt.date) -> dict | None:
    """Régime connu à `today` pour un fonds : européen pour un PEA, VIX et S&P 500 pour un CTO ; cotations des fonds, jamais après `today`.
    Lu seulement quand l'option `stress_exposure` du pilote est allumée."""
    from patrick.fund import prices

    def closes(symbol: str) -> pd.Series:
        df = prices.ensure_bars(conn, symbol).df
        return pd.Series(dtype=float) if df is None else df["close"].dropna().loc[:pd.Timestamp(today)]

    vix, market = (None, closes(EUROPE)) if wrapper == "PEA" else (closes(VIX), closes(MARKET))
    if market.empty or (vix is not None and vix.empty):
        return None
    found = classify(vix, market)
    stale = found is None or (pd.Timestamp(today) - pd.Timestamp(found["day"])).days > 7
    return None if stale else found


def current(loader=None) -> dict | None:
    """Régime du jour à partir des cours Yahoo (cache de l'application) ; None si une série manque."""
    loader = loader or _app_loader
    vix, market = _series(loader(VIX)), _series(loader(MARKET))
    if vix.empty or market.empty:
        return None
    return classify(vix, market)
