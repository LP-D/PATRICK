"""Variables qui lisent les barres quotidiennes de la cible (ouverture, clôture, volume), sur option.

- `overnight` (QT28) : rendement de la nuit (clôture de la veille à l'ouverture) et de la séance (ouverture à clôture), chacun avec sa
  mémoire. Leur dynamique diffère sur les actions (Lou, Polk et Skouras, 2019). Pour un marché ouvert en continu la « nuit » est vide de sens.
- `amihud` (QT29) : illiquidité d'Amihud (2002), |rendement| par unité de volume échangé en monnaie, rapportée à sa propre médiane d'un an :
  le niveau brut n'est pas comparable d'un actif à l'autre. Absente d'une cible sans volume (change, la plupart des indices de volatilité).

Tout est calculé sur les barres d'origine puis reporté sur le calendrier du run, cinq séances au plus : une barre qui manque depuis plus
longtemps reste manquante au lieu de figer la dernière valeur."""
from __future__ import annotations

import numpy as np
import pandas as pd

SPLIT_WINDOWS = (5, 21, 63)
AMIHUD_WINDOWS = (5, 21)
AMIHUD_REFERENCE = 252
MAX_WINDOW = AMIHUD_REFERENCE + max(AMIHUD_WINDOWS)
MAX_CARRY = 5


def _positive(s: pd.Series) -> pd.Series:
    s = pd.to_numeric(s, errors="coerce").astype(float)
    return s.where(s > 0)


def on_calendar(columns: dict[str, pd.Series], index: pd.DatetimeIndex) -> dict[str, pd.Series]:
    if not columns:
        return {}
    frame = pd.DataFrame(columns).sort_index()
    frame = frame[~frame.index.duplicated(keep="last")]
    merged = frame.reindex(frame.index.union(index)).ffill(limit=MAX_CARRY).reindex(index)
    return {c: merged[c] for c in merged.columns}


def overnight(ohlc: pd.DataFrame | None, index: pd.DatetimeIndex) -> dict[str, pd.Series]:
    if ohlc is None or not {"Open", "Close"} <= set(ohlc.columns):
        return {}
    opening, close = np.log(_positive(ohlc["Open"])), np.log(_positive(ohlc["Close"]))
    night, day = opening - close.shift(1), close - opening
    out = {"night_ret_1d": night, "session_ret_1d": day}
    for w in SPLIT_WINDOWS:
        out[f"night_ret_{w}d"] = night.rolling(w).sum()
        out[f"session_ret_{w}d"] = day.rolling(w).sum()
    w = SPLIT_WINDOWS[-1]
    night_var, day_var = night.rolling(w).var(), day.rolling(w).var()
    total = night_var + day_var
    out[f"night_share_{w}d"] = night_var / total.where(total > 1e-18)          # part de la variance prise la nuit
    out[f"tug_{w}d"] = night.rolling(w).corr(day).where((night_var > 1e-18) & (day_var > 1e-18))      # séance contre nuit : opposition ou suite
    return on_calendar(out, index)


def amihud(bars: pd.DataFrame | None, index: pd.DatetimeIndex) -> dict[str, pd.Series]:
    if bars is None or not {"Close", "Volume"} <= set(bars.columns):
        return {}
    close, volume = _positive(bars["Close"]), _positive(bars["Volume"])
    if volume.notna().sum() < AMIHUD_REFERENCE // 2:
        return {}
    illiquidity = np.log(close).diff().abs() / (close * volume)
    usual = illiquidity.rolling(AMIHUD_REFERENCE, min_periods=AMIHUD_REFERENCE // 2).median()
    out = {}
    for w in AMIHUD_WINDOWS:
        ratio = illiquidity.rolling(w, min_periods=max(2, w // 2)).mean() / usual.where(usual > 0)
        out[f"amihud_{w}d"] = np.log(ratio.where(ratio > 0))
    return on_calendar(out, index)
