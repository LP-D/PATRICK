"""Extensions du HAR-RV sur le log de la variance quotidienne, prévues hors échantillon par `realized_measures.ols_log_forecasts`.

- `har` : la référence, log-variance sur 1, 5 et 22 jours (Corsi 2009) ;
- `lhar` : ajoute les rendements négatifs moyens sur 1, 5 et 22 jours, à l'échelle de la volatilité (levier, Corsi et Renò 2012) ;
- `night_har_forecasts` : retards de la nuit et de la séance séparés, pour les marchés à séance ;
- `event_effect` : effet mesuré des jours d'annonce sur la variance.

`lhar` et la nuit ne battent pas nettement le HAR seuls ; ils restent comme ingrédients de la combinaison, qui le bat. Mesures :
`docs/research/quant-5-volatilite-2026-12-26.md`.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.econometrics.forecast_eval import TINY
from patrick.econometrics.realized_measures import (
    WINDOWS,
    har_columns,
    ols_log_forecasts,
)

VARIANTS = ("har", "lhar")
_FLOOR_SHARE = 1e-3


def design(m: pd.DataFrame, variant: str = "har") -> pd.DataFrame:
    """Régresseurs d'une variante, à partir de la table de `realized_measures.daily_measures`."""
    if variant not in VARIANTS:
        raise ValueError(f"variante inconnue : {variant} (attendu : {', '.join(VARIANTS)})")
    log_v = np.log(m["total"].clip(lower=TINY))
    X = har_columns(log_v)
    if variant == "lhar":
        scaled = m["ret"] / np.sqrt(m["total"].rolling(WINDOWS[-1]).mean())
        X = X.join(har_columns(scaled, prefix="ret").clip(upper=0.0))
    return X


def har_variant_forecasts(m: pd.DataFrame, variant: str, min_train: int, refit_every: int) -> pd.Series:
    return ols_log_forecasts(m["total"], design(m, variant), min_train, refit_every)


def night_har_forecasts(m: pd.DataFrame, min_train: int, refit_every: int) -> pd.Series:
    """Variance totale prévue par la nuit sur 5, 22 et 66 jours et la séance sur 1, 5 et 22 jours. Un marché coté en continu n'a pas de nuit : refusé quand
    les écarts d'ouverture manquent. Devises et crypto passent parfois ce contrôle par simple bruit du fournisseur : ne pas les demander."""
    share = float((m["overnight"] > 1e-10).mean())
    if share < 0.9:
        raise ValueError(f"Pas de variance de nuit exploitable ({share:.0%} des jours ont un écart d'ouverture).")
    floor = _FLOOR_SHARE * m["total"].rolling(WINDOWS[-1], min_periods=1).mean()      # écart nul : plancher relatif, connu à la date même
    night = m["overnight"].clip(lower=floor)
    # moyennes en niveau puis log : une nuit calme isolée ne doit pas dominer la moyenne des logs
    X = np.log(har_columns(night, (5, 22, 66), "night").clip(lower=TINY)).join(np.log(har_columns(m["session"], prefix="session").clip(lower=TINY)))
    return ols_log_forecasts(m["total"], X, min_train, refit_every)


def event_dummies(index: pd.DatetimeIndex, events: dict[str, pd.DatetimeIndex]) -> pd.DataFrame:
    """Une colonne par type d'annonce : 1 le jour même (première séance à partir de la date), et `_veille` : 1 la séance d'avant."""
    out = pd.DataFrame(0.0, index=index, columns=[f"{k}{s}" for k in events for s in ("", "_veille")])
    for name, dates in events.items():
        pos = index.searchsorted(pd.DatetimeIndex(dates).normalize())
        gap = np.array([(index[p] - d).days if p < len(index) else 99 for p, d in zip(pos, dates, strict=True)], dtype=float)
        pos = np.unique(pos[(gap >= 0) & (gap <= 4)])
        out.iloc[pos, out.columns.get_loc(name)] = 1.0
        out.iloc[pos[pos > 0] - 1, out.columns.get_loc(f"{name}_veille")] = 1.0
    return out


def event_effect(m: pd.DataFrame, events: dict[str, pd.DatetimeIndex], hac_lags: int = 5) -> dict:
    """Effet de chaque annonce sur la variance du jour, à niveau de HAR égal : multiplicateur exp(coef) et p-value de Newey-West (tout l'échantillon)."""
    import statsmodels.api as sm

    X = design(m, "har").join(event_dummies(pd.DatetimeIndex(m.index), events)).dropna()
    fit = sm.OLS(np.log(m.loc[X.index, "total"]), sm.add_constant(X)).fit(cov_type="HAC", cov_kwds={"maxlags": hac_lags})
    names = [c for c in X.columns if not c.startswith("har_")]
    return {c: {"multiplier": float(np.exp(fit.params[c])), "p": float(fit.pvalues[c]), "n": int(X[c].sum())} for c in names}
