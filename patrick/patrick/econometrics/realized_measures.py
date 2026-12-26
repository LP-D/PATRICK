"""Mesures de variance tirées de barres quotidiennes (ouverture, haut, bas, clôture) et prévision hors échantillon par moindres carrés sur le log.

Aucune donnée intrajournalière gratuite n'est branchée : la variance réalisée est remplacée par
- `session` : variance de séance de Garman-Klass (ouverture à clôture) ;
- `overnight` : carré du log-rendement entre la clôture de la veille et l'ouverture ;
- `total` = `session` + `overnight` : même échelle que la variance clôture à clôture, donc comparable à un GARCH comme à un HAR ;
- `down`, `up` : partage baisse / hausse de la variance, par les deux termes de Rogers et Satchell (1991), chacun d'espérance sigma²/2 sans dérive ;
- `noise` : écart-type des logs de trois estimateurs (Parkinson, Garman-Klass, Rogers-Satchell), indice de l'erreur de mesure du jour.

Une barre sans amplitude (haut = bas) est une séance sans cotation réelle : elle est écartée, pas mise à zéro (un log et un QLIKE n'y ont pas de sens).
Une amplitude plus de `SPIKE` fois supérieure à la médiane des 250 séances précédentes est une cotation fausse (EURUSD à 0,76 le 27/01/2012) :
écartée aussi, comme un écart d'ouverture de cette taille (division du titre mal ajustée : TTE.PA en 2005, qui faussait à elle seule tout
l'apprentissage). Le krach éclair de mai 2010 reste loin sous ce seuil.
Toutes les valeurs d'une date sont connues à la clôture de cette date ; les régresseurs sont décalés d'un jour.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.econometrics.forecast_eval import TINY
from patrick.econometrics.sample_size import require
from patrick.econometrics.transforms import garman_klass_variance, parkinson_variance

WINDOWS = (1, 5, 22)
MIN_FIT = 120
SPIKE = 30.0
_COLUMNS = ("Open", "High", "Low", "Close")


def daily_measures(ohlc: pd.DataFrame) -> pd.DataFrame:
    """Table quotidienne : `ret` (log-rendement clôture à clôture), `overnight`, `session`, `total`, `down`, `up`, `noise`."""
    missing = [c for c in _COLUMNS if c not in ohlc.columns]
    if missing:
        raise ValueError(f"Colonnes absentes : {', '.join(missing)} (ouverture, haut, bas et clôture attendus).")
    px = ohlc[list(_COLUMNS)].astype(float).replace([np.inf, -np.inf], np.nan).dropna()
    px = px[(px > 0).all(axis=1)]
    high, low = px[list(_COLUMNS)].max(axis=1), px[list(_COLUMNS)].min(axis=1)      # une clôture hors de l'amplitude est une erreur de fournisseur
    o, c = px["Open"], px["Close"]
    gap = np.log(o / c.shift(1))
    up_leg, down_leg, body = np.log(high / o), np.log(low / o), np.log(c / o)
    rs_up, rs_down = up_leg * (up_leg - body), down_leg * (down_leg - body)
    gk, pk, rs = garman_klass_variance(o, high, low, c), parkinson_variance(high, low), rs_up + rs_down
    out = pd.DataFrame({"ret": np.log(c / c.shift(1)), "overnight": gap ** 2, "session": gk, "total": gk + gap ** 2,
                        "down": rs_down + gap.clip(upper=0) ** 2, "up": rs_up + gap.clip(lower=0) ** 2})
    logs = np.log(pd.concat([gk, pk, rs], axis=1).clip(lower=TINY))
    out["noise"] = logs.std(axis=1, ddof=0)
    span = np.log(high / low)
    usual = span.shift(1).rolling(250, min_periods=20).median()
    out = out[(high > low) & (gk > TINY) & ~(span > SPIKE * usual) & ~(gap.abs() > SPIKE * usual)].dropna()
    require(len(out), MIN_FIT, "des mesures de variance quotidiennes")
    return out


def har_columns(series: pd.Series, windows: tuple[int, ...] = WINDOWS, prefix: str = "har") -> pd.DataFrame:
    """Moyennes de `series` sur les `windows` derniers jours, décalées d'un jour (la date t ne se voit pas elle-même)."""
    lag = series.shift(1)
    return pd.DataFrame({f"{prefix}_{w}": lag.rolling(w).mean() for w in windows})


def ols_log_forecasts(y: pd.Series, X: pd.DataFrame, min_train: int, refit_every: int) -> pd.Series:
    """Variance prévue par MCO de log(y) sur X, réestimé tous les `refit_every` jours sur les dates antérieures au bloc (fenêtre expansive).
    Retour au niveau par la moyenne de exp(résidu) de l'apprentissage (Duan 1983) : la prévision vise la moyenne, pas la médiane."""
    data = pd.concat([np.log(y.clip(lower=TINY)).rename("__y__"), X], axis=1).replace([np.inf, -np.inf], np.nan).dropna()
    n = len(data)
    if n <= min_train + 10 or min_train < MIN_FIT:
        raise ValueError(f"Série trop courte pour une prévision hors échantillon ({n} lignes, apprentissage {min_train}, minimum {MIN_FIT}).")
    target = data.pop("__y__").to_numpy()
    if float(np.ptp(target)) == 0.0:
        raise ValueError("Variance constante : rien à prévoir.")
    A = np.column_stack([np.ones(n), data.to_numpy(dtype=float)])
    out = np.empty(n - min_train)
    for start in range(min_train, n, refit_every):
        stop = min(start + refit_every, n)
        beta, *_ = np.linalg.lstsq(A[:start], target[:start], rcond=None)
        smear = float(np.mean(np.exp(target[:start] - A[:start] @ beta)))
        out[start - min_train:stop - min_train] = np.exp(A[start:stop] @ beta) * smear
    return pd.Series(np.maximum(out, TINY), index=data.index[min_train:], name="var")


def rescale_to_target(forecast: pd.Series, returns_var: pd.Series, target: pd.Series, refit_every: int) -> pd.Series:
    """Met une prévision fondée sur les rendements (GARCH, GAS...) à l'échelle de `target` : rapport des moyennes sur le passé seul, revu tous les
    `refit_every` jours. Sans cela, un écart d'échelle entre r² et la mesure par l'amplitude passerait pour une erreur de prévision."""
    both = pd.concat([returns_var.rename("r"), target.rename("t")], axis=1).dropna()
    ratio = (both["t"].cumsum() / both["r"].cumsum()).shift(1).reindex(forecast.index).ffill()
    held = ratio.iloc[::refit_every].reindex(forecast.index).ffill()
    return (forecast * held).rename(forecast.name)
