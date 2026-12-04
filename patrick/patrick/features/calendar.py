"""Variables calendaires (`FeaturesConfig.enable_calendar_features`, ADR 0035).

Effets documentés et connus d'avance (aucune donnée de marché, aucune fuite possible) :

- `dow` : jour de la semaine, 0 = lundi ... 6 = dimanche (une crypto cote le week-end) ;
- `month` : mois de l'année (effets de janvier, de fin d'année fiscale) ;
- `bd_since_month_start` et `bd_to_month_end` : jours ouvrés écoulés depuis le début du mois et restant jusqu'à sa fin ;
- `turn_of_month` : dernier jour ouvré du mois et trois premiers du suivant, où les flux d'investissement (salaires, rééquilibrages) se
  concentrent (Ariel, 1987 ; Lakonishok et Smidt, 1988) ;
- `opex_week` : semaine de l'échéance mensuelle des options (troisième vendredi), où la couverture des teneurs de marché pèse sur les cours.

Les jours ouvrés sont ceux du calendrier (lundi à vendredi), pas ceux de la série : la valeur d'un jour ne dépend jamais de l'existence de
la ligne suivante, donc reste la même à l'entraînement et en prédiction du jour.

Les colonnes s'appellent `<cible>_cal_*` : elles appartiennent à la cible et n'exigent aucune autre série à la prédiction.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

MARK = "_cal_"
TURN_OF_MONTH_FIRST_DAYS = 3


def _third_friday(month_start: np.ndarray) -> np.ndarray:
    # premier vendredi ouvré à partir du 1er du mois, plus deux semaines
    first_friday = np.busday_offset(month_start, 0, roll="forward", weekmask="Fri")
    return first_friday + np.timedelta64(14, "D")


def build_calendar_features(index: pd.DatetimeIndex, target_col: str) -> pd.DataFrame:
    idx = pd.DatetimeIndex(index)
    if len(idx) == 0:
        return pd.DataFrame(index=idx)
    days = idx.values.astype("datetime64[D]")
    period = idx.to_period("M")
    month_start = period.start_time.values.astype("datetime64[D]")
    next_month = (period + 1).start_time.values.astype("datetime64[D]")
    since = np.busday_count(month_start, days)                 # jours ouvrés du mois avant aujourd'hui
    to_end = np.busday_count(days + np.timedelta64(1, "D"), next_month)
    business = np.is_busday(days)
    third_friday = _third_friday(month_start)
    opex = (days <= third_friday) & (days > third_friday - np.timedelta64(7, "D")) & business
    p = f"{target_col}{MARK}"
    return pd.DataFrame({
        f"{p}dow": idx.dayofweek.astype(float),
        f"{p}month": idx.month.astype(float),
        f"{p}bd_since_month_start": since.astype(float),
        f"{p}bd_to_month_end": to_end.astype(float),
        f"{p}turn_of_month": (business & ((to_end == 0) | (since < TURN_OF_MONTH_FIRST_DAYS))).astype(float),
        f"{p}opex_week": opex.astype(float),
    }, index=idx)
