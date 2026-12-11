"""Sauts de changement d'échéance des contrats à terme continus (CO26 du 25/11) : diagnostic, sans toucher à l'entraînement.

Yahoo sert les contrats continus (`ES=F`, `CL=F`…) NON ajustés : au passage d'une échéance à la suivante, le cours saute de l'écart entre les
deux contrats (le « roll »), un mouvement que personne n'a gagné ni perdu. Un modèle qui apprend la direction du lendemain prend ces sauts
pour de vrais mouvements. Les ajuster exigerait les contrats échus, que Yahoo ne sert pas (B18 du 24/11).

Ici, on REPÈRE les jours suspects : un rendement au-delà de `k` écarts robustes (médiane des écarts absolus, sur 60 séances passées), à
moins de `window` séances d'une date d'échéance probable (troisième vendredi du mois pour les contrats trimestriels et mensuels, fin de
mois pour l'énergie). Retirer ces jours des étiquettes changerait les résultats de tous les runs de contrats à terme : c'est une décision
(suivi du 25/11), ce module en donne la mesure.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

ENERGY = {"CL=F", "BZ=F", "NG=F", "HO=F", "RB=F"}


def _third_fridays(index: pd.DatetimeIndex) -> pd.DatetimeIndex:
    months = pd.period_range(index.min().to_period("M"), index.max().to_period("M"), freq="M")
    out = []
    for m in months:
        first = m.to_timestamp()
        offset = (4 - first.weekday()) % 7                  # vendredi = 4
        out.append(first + pd.Timedelta(days=offset + 14))
    return pd.DatetimeIndex(out)


def expiry_dates(symbol: str, index: pd.DatetimeIndex) -> pd.DatetimeIndex:
    if symbol in ENERGY:
        return pd.DatetimeIndex(sorted({(d + pd.offsets.MonthEnd(0)).normalize() for d in index}))
    return _third_fridays(index)


def suspected_rolls(symbol: str, close: pd.Series, k: float = 5.0, window: int = 3, lookback: int = 60) -> pd.DataFrame:
    """Jours suspects : `date`, `return`, `z` (en écarts robustes), `nearest_expiry`. Vide si la série est trop courte."""
    close = close.dropna().astype(float)
    close = close[close > 0]
    if len(close) <= lookback + 5:
        return pd.DataFrame(columns=["date", "return", "z", "nearest_expiry"])
    idx = pd.DatetimeIndex(close.index)
    r = np.log(close).diff()
    mad = r.abs().rolling(lookback, min_periods=lookback // 2).median().shift(1) * 1.4826
    z = (r / mad).replace([np.inf, -np.inf], np.nan)
    expiries = expiry_dates(symbol, idx)
    pos = np.searchsorted(idx.values, expiries.values)
    near = np.zeros(len(idx), dtype=bool)
    nearest = pd.Series(pd.NaT, index=idx)
    for p, e in zip(pos, expiries, strict=True):
        lo, hi = max(0, p - window), min(len(idx), p + window + 1)
        near[lo:hi] = True
        nearest.iloc[lo:hi] = e
    flag = (z.abs() > k) & near
    rows = pd.DataFrame({"date": idx[flag.to_numpy()], "return": r[flag].to_numpy(), "z": z[flag].to_numpy(),
                         "nearest_expiry": nearest[flag.to_numpy()].to_numpy()})
    return rows.reset_index(drop=True)


def summary(symbol: str, close: pd.Series, **kw) -> dict:
    rows = suspected_rolls(symbol, close, **kw)
    n = len(close.dropna())
    adjusted = back_adjusted(symbol, close, **kw) if len(rows) else None
    raw = close.dropna().astype(float)
    drift = (float(np.log(adjusted.iloc[0] / raw.iloc[0])) if adjusted is not None and raw.iloc[0] > 0 and adjusted.iloc[0] > 0
             else 0.0)
    return {"symbol": symbol, "n_days": n, "n_suspect": len(rows), "share": (len(rows) / n) if n else None,
            "cumulative_roll_log": drift,                 # I12 : écart (log) entre le premier cours ajusté et le premier cours brut
            "largest": rows.reindex(rows["z"].abs().sort_values(ascending=False).index).head(5).to_dict("records") if len(rows) else []}


def back_adjusted(symbol: str, close: pd.Series, method: str = "ratio", **kw) -> pd.Series:
    """Série continue AJUSTÉE (I12 des 200 idées, 2026-12-11) : chaque saut d'échéance repéré par `suspected_rolls` est retiré de tout
    l'historique ANTÉRIEUR (ajustement arrière, la dernière valeur reste le cours réel).

    - `ratio` (défaut) : les cours d'avant sont multipliés par exp(-saut) ; rendements relatifs conservés, cours toujours positifs.
    - `difference` : on retranche l'écart en points ; écarts en points conservés (cours négatifs possibles, comme le pétrole en 2020).

    Le rendement du jour de roll devient la médiane des rendements des `lookback` séances d'avant (≈ 0). [S] : sans les contrats échus,
    les dates de roll restent ESTIMÉES (seuil robuste près d'une échéance probable) ; un vrai mouvement près d'une échéance est retiré à
    tort, un roll discret est manqué. Diagnostic et étude : l'entraînement garde la série de Yahoo (décision du 25/11)."""
    if method not in ("ratio", "difference"):
        raise ValueError("method : 'ratio' ou 'difference'")
    raw = close.dropna().astype(float)
    rolls = suspected_rolls(symbol, raw, **kw)
    out = raw.copy()
    if rolls.empty:
        return out
    lookback = int(kw.get("lookback", 60))
    log_r = np.log(raw.where(raw > 0)).diff()
    for date in sorted(rolls["date"], reverse=True):         # du plus récent au plus ancien : chaque correction s'applique à l'avant
        pos = raw.index.get_loc(date)
        if not isinstance(pos, int) or pos == 0:
            continue
        normal = float(np.nanmedian(log_r.iloc[max(1, pos - lookback):pos])) if pos > 1 else 0.0
        before, after = out.iloc[pos - 1], out.iloc[pos]
        if method == "ratio":
            factor = after / (before * np.exp(normal))
            out.iloc[:pos] = out.iloc[:pos] * factor
        else:
            gap = after - before * np.exp(normal)
            out.iloc[:pos] = out.iloc[:pos] + gap
    return out
