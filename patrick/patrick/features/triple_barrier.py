"""Étiquettes « barrière triple » (López de Prado, AFML ch. 3) : un module OPTIONNEL, désactivé par défaut et relié à aucun entraînement.

Pour chaque date d'entrée t0, trois barrières : une haute (gain visé), une basse (perte tolérée), l'une et l'autre proportionnelles à la
volatilité du moment (donc plus larges quand le marché est agité), et une barrière verticale (`horizon` séances). L'étiquette est celle de la
première barrière touchée : +1 (haute), -1 (basse), et à l'échéance 0 ou le signe du rendement final (`vertical_label`).

Contrairement à « le cours monte-t-il dans h jours », l'étiquette tient compte du chemin : un titre qui s'effondre puis remonte n'est pas un
gain. Elle fournit aussi la date de fin réelle `t1` de chaque observation, utile pour purger les plis (`validation`) et pondérer les
chevauchements (`models/uniqueness.py`).

Point dans le temps : la volatilité de t0 n'utilise que des cours jusqu'à t0 (écart-type pondéré exponentiellement, décalé d'une séance) ;
les barrières futures sont, par construction, regardées après coup, c'est le principe d'une étiquette. Les `horizon` dernières dates, dont
la fenêtre n'est pas complète, ne reçoivent pas d'étiquette plutôt qu'une étiquette tronquée."""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.core import compiled

VERTICAL_LABELS = ("sign", "zero")


def daily_volatility(close: pd.Series, span: int = 20) -> pd.Series:
    """Écart-type pondéré exponentiellement des rendements journaliers, connu à la clôture de t0 (inclusive)."""
    ret = close.pct_change().replace([np.inf, -np.inf], np.nan)
    return ret.ewm(span=span, min_periods=max(5, span // 2)).std()


_BARRIERS = {1: "upper", -1: "lower", 0: "vertical"}


@compiled.loop
def _first_touch(px: np.ndarray, sigma: np.ndarray, horizon: int, pt: float, sl: float, min_vol: float) -> tuple[np.ndarray, np.ndarray]:
    """Séance de sortie de chaque entrée (0 = la première, -1 = pas d'étiquette) et barrière touchée (1 haute, -1 basse, 0 verticale)."""
    exits, sides = np.full(len(px), -1), np.zeros(len(px), dtype=np.int64)
    for i in range(len(px) - horizon):
        s = sigma[i]
        if not np.isfinite(s) or s < min_vol:
            continue
        exits[i] = horizon - 1
        for k in range(horizon):
            ret = px[i + 1 + k] / px[i] - 1.0
            if pt > 0 and ret >= pt * s:                                      # au plus une barrière par séance : seule la clôture est connue
                exits[i], sides[i] = k, 1
                break
            if sl > 0 and ret <= -sl * s:
                exits[i], sides[i] = k, -1
                break
    return exits, sides


def triple_barrier_labels(close: pd.Series, horizon: int, vol: pd.Series | None = None, pt: float = 1.0, sl: float = 1.0,
                          min_vol: float = 1e-6, vertical_label: str = "sign", vol_span: int = 20) -> pd.DataFrame:
    """Étiquettes par date d'entrée : colonnes `label`, `ret` (rendement jusqu'à la sortie), `t1` (date de sortie), `barrier` (`upper`, `lower`, `vertical`),
    `vol` (volatilité utilisée), `bars` (séances écoulées).

    `pt` et `sl` sont des multiples de la volatilité (0 désactive la barrière correspondante). Les dates sans volatilité connue, ou à moins de
    `horizon` séances de la fin, sont absentes du résultat."""
    if horizon < 1:
        raise ValueError("horizon doit valoir au moins 1")
    if vertical_label not in VERTICAL_LABELS:
        raise ValueError(f"vertical_label inconnu : {vertical_label!r} ({VERTICAL_LABELS})")
    if pt < 0 or sl < 0:
        raise ValueError("pt et sl doivent être positifs ou nuls")
    close = close.dropna()
    if (close <= 0).any():
        raise ValueError("les cours doivent être strictement positifs")
    vol = daily_volatility(close, vol_span) if vol is None else vol.reindex(close.index)
    px = close.to_numpy(dtype=float)
    sigma = vol.to_numpy(dtype=float)
    idx = close.index
    exits, sides = _first_touch(px, sigma, horizon, float(pt), float(sl), float(min_vol))
    entry = np.flatnonzero(exits >= 0)
    if not len(entry):
        return pd.DataFrame([], columns=["t0", "label", "ret", "t1", "barrier", "vol", "bars"]).set_index("t0")
    exit_ = entry + 1 + exits[entry]
    ret, side = px[exit_] / px[entry] - 1.0, sides[entry]
    label = np.where(side == 0, np.sign(ret).astype(np.int64), side) if vertical_label == "sign" else side
    out = pd.DataFrame({"label": label, "ret": ret, "t1": idx[exit_], "barrier": [_BARRIERS[s] for s in side.tolist()], "vol": sigma[entry],
                        "bars": exits[entry] + 1}, index=idx[entry].rename("t0"))
    return out
