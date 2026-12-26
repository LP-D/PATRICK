"""Saisonnalité et calendrier : SX10 (nuit contre séance), SX11 (réunions de la Fed et de la BCE), SX12 (même mois calendaire)."""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.strategylab.trend_factors import sorted_portfolio

# Jours des conférences de presse de politique monétaire de la BCE. Source : page « webcasts » du site de la BCE
# (https://www.ecb.europa.eu/press/tvservices/webcast/html/index.en.html), lue le 26/12/2026.
ECB_DECISIONS = tuple(f"{y}-{d}" for y, days in {
    2011: "01-13 02-03 03-03 04-07 05-05 06-09 07-07 08-04 09-08 10-06 11-03 12-08",
    2012: "01-12 02-09 03-08 04-04 05-03 06-06 07-05 08-02 09-06 10-04 11-08 12-06",
    2013: "01-10 02-07 03-07 04-04 05-02 06-06 07-04 08-01 09-05 10-02 11-07 12-05",
    2014: "01-09 02-06 03-06 04-03 05-08 06-05 07-03 08-07 09-04 10-02 11-06 12-04",
    2015: "01-22 03-05 04-15 06-03 07-16 09-03 10-22 12-03", 2016: "01-21 03-10 04-21 06-02 07-21 09-08 10-20 12-08",
    2017: "01-19 03-09 04-27 06-08 07-20 09-07 10-26 12-14", 2018: "01-25 03-08 04-26 06-14 07-26 09-13 10-25 12-13",
    2019: "01-24 03-07 04-10 06-06 07-25 09-12 10-24 12-12", 2020: "01-23 03-12 04-30 06-04 07-16 09-10 10-29 12-10",
    2021: "01-21 03-11 04-22 06-10 07-22 09-09 10-28 12-16", 2022: "02-03 03-10 04-14 06-09 07-21 09-08 10-27 12-15",
    2023: "02-02 03-16 05-04 06-15 07-27 09-14 10-26 12-14", 2024: "01-25 03-07 04-11 06-06 07-18 09-12 10-17 12-12",
    2025: "01-30 03-06 04-17 06-05 07-24 09-11 10-30 12-18", 2026: "02-05 03-19 04-30 06-11 07-23 09-10 10-29 12-17",
}.items() for d in days.split())

UNSCHEDULED_FED = ("2020-03-03", "2020-03-15")                 # décisions d'urgence : personne ne pouvait se placer la veille


def fed_decisions() -> tuple[str, ...]:
    from patrick.earnings.schedule import FOMC_DECISIONS
    return tuple(d for d in FOMC_DECISIONS if d not in UNSCHEDULED_FED)


def night_and_day(open_: pd.DataFrame, close: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """SX10 : `(clôture de la veille -> ouverture, ouverture -> clôture)`. Les deux composés redonnent la séance entière."""
    return open_ / close.shift(1) - 1, close / open_ - 1


def half_day_strategy(part: pd.DataFrame, fee: float) -> pd.Series:
    """Part égale de chaque instrument, tenue la nuit seulement (ou la séance seulement) : deux ordres par jour et par instrument."""
    return part.mean(axis=1).fillna(0.0) - 2 * fee


def breakeven_fee(part: pd.DataFrame) -> float:
    """Frais par ordre qui annulent la moyenne."""
    return float(part.mean(axis=1).mean() / 2)


def event_offsets(index: pd.DatetimeIndex, days, width: int = 1) -> pd.Series:
    """Écart en séances (-width..+width) à la réunion la plus proche, NaN ailleurs. Une réunion un jour sans séance est ignorée."""
    out = pd.Series(np.nan, index=index)
    for d in days:
        ts = pd.Timestamp(d)
        if ts in index:
            i = index.get_loc(ts)
            for k in range(-width, width + 1):
                if 0 <= i + k < len(index):
                    out.iloc[i + k] = k
    return out


def announcement_table(ret: pd.Series, days, width: int = 1) -> pd.DataFrame:
    """Rendement moyen de chaque séance autour des réunions contre toutes les autres séances de la période (Welch)."""
    from scipy import stats
    off = event_offsets(pd.DatetimeIndex(ret.index), days, width)
    span = off.dropna().index
    ret, off = ret.loc[span[0]:span[-1]], off.loc[span[0]:span[-1]]
    rest = ret[off.isna()]
    rows = []
    for k in range(-width, width + 1):
        x = ret[off == k]
        t = stats.ttest_ind(x, rest, equal_var=False)
        rows.append({"offset": k, "n": len(x), "mean_bp": float(x.mean() * 1e4), "other_bp": float(rest.mean() * 1e4), "t": float(t.statistic), "p": float(t.pvalue)})
    return pd.DataFrame(rows)


def announcement_weights(index: pd.DatetimeIndex, columns: list[str], days, lag: int = 1) -> pd.DataFrame:
    """SX11 : tenir l'instrument pendant la séance de la réunion : achat à la clôture de la veille, vente à celle du jour. Le calendrier est
    publié des mois à l'avance : la décision est datée `lag` séances avant l'exécution."""
    held = pd.Series(0.0, index=index)
    pos = [int(index.searchsorted(pd.Timestamp(d))) for d in days if pd.Timestamp(d) in index]
    for i in pos:
        if i - 1 - lag >= 0:
            held.iloc[i - 1 - lag] = 1.0
    return pd.DataFrame({c: held / len(columns) for c in columns})


def same_month_score(close: pd.DataFrame, min_years: int = 5, max_years: int = 20) -> pd.DataFrame:
    """SX12 : à chaque séance, rendement moyen du mois calendaire SUIVANT dans les années passées, écart au mois moyen de l'instrument (Keloharju,
    Linnainmaa et Nyberg, 2016). Seuls les mois finis avant la séance comptent."""
    month = close.index.to_period("M")
    ends = close.groupby(month).last()
    monthly = ends.pct_change(fill_method=None)
    scores = {}
    for m in monthly.index:
        past = monthly.loc[:m - 1]                                # le mois en cours n'est pas fini
        same = past[past.index.month == (m + 1).month].tail(max_years)
        scores[m] = (same.mean() - past.mean()).where(same.count() >= min_years)
    table = pd.DataFrame(scores).T.reindex(columns=close.columns)
    out = table.reindex(month)
    out.index = close.index
    return out


def same_month_weights(close: pd.DataFrame, share: float = 0.3) -> pd.DataFrame:
    return sorted_portfolio(same_month_score(close), share)
