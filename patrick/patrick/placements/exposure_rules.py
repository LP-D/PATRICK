"""Part risquée qui varie dans le temps : volatilité gérée (AL9), coussin (AL16), Kelly à paramètres incertains (AL14).

Toutes rendent une part de risque entre 0 et `cap` (1 par défaut : ni PEA ni compte-titres au comptant n'ont de levier) connue au DÉBUT du mois.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.core.perf import TRADING_DAYS

MIN_DAYS = 15


def managed_exposure(daily: pd.Series, months: pd.DatetimeIndex, warmup: int = 60, cap: float = 1.0) -> pd.Series:
    """Moreira et Muir (2017) : part proportionnelle à l'inverse de la variance réalisée du mois précédent. La constante est la moyenne passée de la
    variance (croissante, `warmup` mois au moins) ; l'article la règle sur tout l'échantillon, ce qui regarde vers l'avant."""
    by_month = daily.groupby(daily.index.to_period("M"))
    var = by_month.var()[by_month.count() >= MIN_DAYS] * TRADING_DAYS
    harmonic = 1 / (1 / var).expanding(warmup).mean()                    # part moyenne de 1 avant plafond
    share = (harmonic / var).clip(upper=cap).shift(1)
    return share.reindex(months.to_period("M")).set_axis(months)


def target_volatility(p: pd.Series, exposure: pd.Series) -> float:
    """Part constante qui a la même exposition moyenne : la référence loyale d'une règle qui réduit surtout le risque moyen."""
    return float(exposure.reindex(p.index).mean())


def cushion_path(risky: pd.Series, safe: pd.Series, floor: float = 0.8, multiplier: float = 4.0, ratchet: bool = False, cap: float = 1.0,
                 cost: float = 0.0) -> pd.DataFrame:
    """Assurance à coussin (Black et Jones, 1987), révisée à chaque ligne : part risquée = `multiplier` × (valeur - plancher) / valeur.

    `ratchet=False` (CPPI) : le plancher part de `floor` × mise et croît au taux sans risque. `ratchet=True` (TIPP) : il vaut `floor` × plus haut
    atteint. Le plancher n'est franchi que si l'actif risqué perd plus de `1 / multiplier` entre deux révisions."""
    if not 0 < floor < 1 or multiplier <= 0:
        raise ValueError("Le plancher doit être entre 0 et 1 et le multiplicateur positif.")
    value, base, high, held = 1.0, floor, 1.0, 0.0
    rows = []
    for r, s in zip(risky.to_numpy(dtype=float), safe.to_numpy(dtype=float), strict=True):
        base = floor * high if ratchet else base
        share = float(np.clip(multiplier * (value - base) / value, 0.0, cap))
        value *= 1 - cost * abs(share - held)
        grown = share * (1 + r) + (1 - share) * (1 + s)
        value, held = value * grown, share * (1 + r) / grown
        if not ratchet:
            base *= 1 + s
        high = max(high, value)
        rows.append((share, value, floor * high if ratchet else base))
    return pd.DataFrame(rows, index=risky.index, columns=["share", "value", "floor"])


def kelly_share(excess: np.ndarray, confidence: float = 0.5, cap: float | None = 1.0) -> float:
    """Part de Kelly qui maximise la croissance dépassée avec la probabilité `confidence`, l'erreur sur la moyenne comprise.

    La croissance d'une part f vaut `f μ - f² σ² / 2` et μ n'est connu qu'à `σ / √T` près. Au quantile voulu, μ est remplacé par `μ̂ - z σ / √T` :
    f = max(0, μ̂ - z σ/√T) / σ². À 0,5 : Kelly plein. La fraction retenue est donc `1 - z / t`, t étant le t de Student de la moyenne :
    le demi-Kelly correspond à t = 2 z, pas à une règle générale."""
    from scipy.stats import norm

    x = np.asarray(excess, dtype=float)
    sd = float(x.std(ddof=1))
    if sd <= 0:
        raise ValueError("Volatilité nulle : la part de Kelly n'est pas définie.")
    share = max(0.0, float(x.mean()) - float(norm.ppf(confidence)) * sd / np.sqrt(len(x))) / sd ** 2
    return share if cap is None else min(share, cap)
