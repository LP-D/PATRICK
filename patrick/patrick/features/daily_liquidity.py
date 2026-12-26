"""Liquidité et volume lus sur des barres quotidiennes : lot 3 des 200 idées quant (26/12/2026). NON BRANCHÉ.

- `effective_spread` (FE9) : écarts achat-vente de Roll (1984) et d'Abdi et Ranaldo (2017), sans carnet d'ordres.
- `kyle_lambda` (FE10) : réaction du cours au volume signé. Le signe est la place de la clôture entre le plus bas et le plus haut ; le signe
  du rendement rendrait la pente positive par construction.
- `abnormal_volume` (FE11) : volume du jour moins ce que prédisent sa tendance, le jour de la semaine, l'échéance d'options et la fin de mois.
- `volume_agreement` (FE12) : part de la hausse (et de la baisse) faite les jours de fort volume.

`bars` : colonnes `High`, `Low`, `Close`, `Volume`. Pour une paire Yahoo `=X`, l'appelant retarde les barres d'un jour : la barre datée d porte
le cours du DÉBUT de la journée d, ses extrêmes ne sont pas encore connus à cette ligne (`session_calendar.CURRENT_SESSION_RULE`)."""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.features.calendar import build_calendar_features

SPREAD_WINDOWS = (21, 63)
KYLE_WINDOW, REFERENCE = 63, 252
TREND_WINDOW, SEASON_WINDOW = 63, 252
AGREEMENT_WINDOWS = (21, 63)
MIN_VOLUME_DAYS = 0.9         # part des barres qui doivent porter un volume, sinon la famille est absente

WINDOWS = {"effective_spread": max(SPREAD_WINDOWS) + 2, "kyle_lambda": REFERENCE + KYLE_WINDOW,
           "abnormal_volume": TREND_WINDOW + 2 * SEASON_WINDOW + REFERENCE + 8, "volume_agreement": 2 * max(AGREEMENT_WINDOWS)}


def _log(s: pd.Series) -> pd.Series:
    s = pd.to_numeric(s, errors="coerce").astype(float)
    return np.log(s.where(s > 0))


def has_volume(bars: pd.DataFrame) -> bool:
    return "Volume" in bars.columns and float((pd.to_numeric(bars["Volume"], errors="coerce") > 0).mean()) >= MIN_VOLUME_DAYS


def effective_spread(bars: pd.DataFrame) -> dict[str, pd.Series]:
    """Écarts en part du cours. Une estimation négative (possible quand le vrai écart est petit) vaut 0, comme dans les deux articles."""
    c = _log(bars["Close"])
    mid = (_log(bars["High"]) + _log(bars["Low"])) / 2
    d = c.diff()
    pair = 4 * (c.shift(1) - mid.shift(1)) * (c.shift(1) - mid)             # le couple (t-1, t) est connu en t
    out = {}
    for w in SPREAD_WINDOWS:
        out[f"roll_{w}d"] = 2 * np.sqrt((-d.rolling(w).cov(d.shift(1))).clip(lower=0))
        out[f"abdi_ranaldo_{w}d"] = np.sqrt(pair.rolling(w).mean().clip(lower=0))
    return out


def kyle_lambda(bars: pd.DataFrame) -> dict[str, pd.Series]:
    """Pente du rendement sur √(volume en monnaie / médiane d'un an) signé, en écarts-types du rendement par unité de volume usuel."""
    c, h, lo = (_log(bars[k]) for k in ("Close", "High", "Low"))
    span = h - lo
    place = ((2 * c - h - lo) / span.where(span > 1e-12)).where(span.notna() & (span > 1e-12), 0.0).where(span.notna())
    money = np.exp(_log(bars["Volume"]) + c)
    flow = place * np.sqrt(money / money.rolling(REFERENCE).median())
    r, w = c.diff(), KYLE_WINDOW
    var, sd = flow.rolling(w).var(), r.rolling(w).std()
    slope = r.rolling(w).cov(flow) / var.where(var > 1e-14)
    return {"kyle_63d": slope / sd.where(sd > 1e-12), "flow_5d": flow.rolling(5).mean(), "flow_21d": flow.rolling(21).mean()}


def abnormal_volume(bars: pd.DataFrame) -> dict[str, pd.Series]:
    """Chaque effet est la moyenne des écarts PASSÉS des jours du même genre ; le jour jugé n'entre pas dans son propre modèle."""
    v = _log(bars["Volume"])
    e = v - v.shift(1).rolling(TREND_WINDOW).mean()
    cal = build_calendar_features(pd.DatetimeIndex(bars.index), "x")
    weekday = [(cal["x_cal_dow"] == k).astype(float) for k in range(7)]
    for flags in (weekday, [cal["x_cal_opex_week"], cal["x_cal_turn_of_month"]]):
        effect = pd.Series(0.0, index=v.index)
        for flag in flags:
            n = flag.where(e.notna()).shift(1).rolling(SEASON_WINDOW).sum()
            effect = effect + flag * ((e * flag).shift(1).rolling(SEASON_WINDOW).sum() / n.where(n > 0.5)).where(flag > 0, 0.0)
        e = e - effect
    sd = e.shift(1).rolling(REFERENCE).std()
    z = e / sd.where(sd > 1e-12)
    return {"abvol_1d": z, "abvol_5d": z.rolling(5).mean(), "abvol_signed": z * np.sign(_log(bars["Close"]).diff())}


def volume_agreement(bars: pd.DataFrame) -> dict[str, pd.Series]:
    r, v = _log(bars["Close"]).diff(), _log(bars["Volume"])
    out = {}
    for w in AGREEMENT_WINDOWS:
        heavy = (v > v.rolling(w).median()).astype(float).where(v.notna())
        share = {}
        for name, part in (("up", r.clip(lower=0)), ("down", -r.clip(upper=0))):
            total = part.rolling(w).sum()
            share[name] = (part * heavy).rolling(w).sum() / total.where(total > 1e-12)
        out[f"upvol_{w}d"] = share["up"]
        out[f"volagree_{w}d"] = share["up"] - share["down"]
    return out
