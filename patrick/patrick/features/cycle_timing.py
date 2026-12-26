"""Position dans un cycle ou depuis un événement : lot 3 des 200 idées quant (26/12/2026). NON BRANCHÉ.

- `same_month` (FE13) : rendement moyen des 30 jours qui ont suivi la même date, les années passées (Heston et Sadka, 2008).
- `expiry_cycle` (FE14) : `calendar.py` a déjà la semaine d'échéance, la fin de mois et les jours restants. S'ajoutent ici la distance signée à
  l'échéance, les échéances trimestrielles, la fin de trimestre et la pression de rebalancement (rendement du mois, dans ses cinq derniers jours).
- `since_event` (FE24) : séances écoulées depuis le dernier choc, le dernier croisement de la moyenne à 200 séances et le dernier record.

`x` est le logarithme du cours de la cible."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from patrick.features.calendar import _third_friday

YEARS, SEASON_DAYS, MIN_YEARS = 10, 30, 3
REBALANCING_DAYS = 5
SHOCK_SIGMAS, SHOCK_WINDOW = 3.0, 63
TREND_WINDOW, RECORD_WINDOW, MAX_AGE = 200, 756, 252

# `same_month` compte en jours calendaires : 3 660 barres pour une série cotée tous les jours, environ 2 530 pour une action.
WINDOWS = {"same_month": 3660, "expiry_cycle": 24, "since_event": RECORD_WINDOW + MAX_AGE}


def same_month(x: pd.Series) -> dict[str, pd.Series]:
    known = x.dropna()
    past = []
    for k in range(1, YEARS + 1):
        start = pd.DatetimeIndex(x.index) - pd.DateOffset(years=k)
        moves = known.asof(start + pd.Timedelta(days=SEASON_DAYS)).to_numpy() - known.asof(start).to_numpy()
        past.append(moves)
    table = pd.DataFrame(past, columns=x.index).T
    n = table.notna().sum(axis=1)
    mean = table.mean(axis=1).where(n >= MIN_YEARS)
    sd = table.std(axis=1).where(n >= MIN_YEARS)
    return {"samemonth_mean": mean, "samemonth_t": mean / (sd.where(sd > 1e-12) / np.sqrt(n))}


def expiry_cycle(x: pd.Series) -> dict[str, pd.Series]:
    idx = pd.DatetimeIndex(x.index)
    days = idx.values.astype("datetime64[D]")
    month = idx.to_period("M")
    expiry = _third_friday(month.start_time.values.astype("datetime64[D]"))
    signed = np.busday_count(expiry, days).astype(float)                    # négatif avant l'échéance, positif après
    quarter_end = (idx.to_period("Q") + 1).start_time.values.astype("datetime64[D]")
    to_quarter = np.busday_count(days + np.timedelta64(1, "D"), quarter_end).astype(float)
    to_month = np.busday_count(days + np.timedelta64(1, "D"), (month + 1).start_time.values.astype("datetime64[D]"))
    before = x.shift(1).groupby(month).transform("first")                   # dernier cours du mois précédent
    late = to_month < REBALANCING_DAYS
    return {"opex_dist": pd.Series(signed, index=x.index),
            "opex_quarterly": pd.Series(((idx.month % 3 == 0) & (np.abs(signed) <= 4)).astype(float), index=x.index),
            "bd_to_quarter_end": pd.Series(to_quarter, index=x.index),
            "rebalance_push": (x - before).where(late, 0.0).where(before.notna())}


def _age(event: pd.Series) -> pd.Series:
    """Séances depuis le dernier événement, plafonnées à `MAX_AGE`, en log et ramenées à [0, 1]. Manquant tant que la fenêtre n'est pas pleine."""
    pos = pd.Series(np.arange(1.0, len(event) + 1), index=event.index)
    last = (event * pos).rolling(MAX_AGE).max()
    return np.log1p((pos - last).clip(upper=MAX_AGE)) / math.log1p(MAX_AGE)


def since_event(x: pd.Series) -> dict[str, pd.Series]:
    r = x.diff()
    sd = r.shift(1).rolling(SHOCK_WINDOW).std()
    shock = (r.abs() > SHOCK_SIGMAS * sd).astype(float).where(sd.notna() & r.notna())
    side = pd.Series(np.sign(x - x.rolling(TREND_WINDOW).mean()), index=x.index)
    cross = (side != side.shift(1)).astype(float).where(side.notna() & side.shift(1).notna())
    top = x.rolling(RECORD_WINDOW).max()
    record = (x >= top).astype(float).where(top.notna())
    direction = np.sign(r).where(shock > 0).ffill(limit=MAX_AGE - 1).fillna(0.0)
    age = _age(shock)
    return {"since_shock": age, "last_shock_side": direction.where(age.notna()) * (1 - age), "since_cross": _age(cross) * side,
            "since_record": _age(record)}
