"""Forme du momentum de la cible, lue sur ses seuls cours : quatre constructeurs du lot 3 des 200 idées quant (26/12/2026).

- `high_52w` (FE1) : distance au plus haut de 252 séances et ancienneté de ce plus haut (George et Hwang, 2004).
- `information_continuity` (FE3) : même gain en petits pas ou en quelques sauts (Da, Gurun et Warachka, 2014).
- `acceleration` (FE4) : courbure de la tendance, en écarts-types des rendements.
- `max_effect` (FE5) : plus fortes hausses quotidiennes du mois (Bali, Cakici et Whitelaw, 2011).

NON BRANCHÉ et apport NON MESURÉ : rien n'appelle ce module. Chaque fonction reçoit le logarithme du cours (`realized_shape.level`) et rend
`{nom: série}`, comme les familles de `optional_families`. Une valeur en t ne lit que des cours datés de t ou avant."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

HIGH_WINDOW = 252
CONTINUITY_WINDOWS = (63, 252)
ACCELERATION_WINDOWS = (21, 63, 126)
MAX_EFFECT_WINDOW = 21
MAX_EFFECT_TOP = 5

# Plus longue profondeur lue par famille, en séances (un rendement lit un cours de plus que sa fenêtre).
WINDOWS = {"high_52w": HIGH_WINDOW, "information_continuity": max(CONTINUITY_WINDOWS) + 1,
           "acceleration": 2 * max(ACCELERATION_WINDOWS) + 1, "max_effect": MAX_EFFECT_WINDOW + 1}


def high_52w(x: pd.Series) -> dict[str, pd.Series]:
    """`high52_gap` : log(cours / plus haut), 0 au plus haut. `high52_age` : séances depuis le plus haut le plus récent, en part de la fenêtre."""
    roll = x.rolling(HIGH_WINDOW)
    age = roll.apply(lambda v: float(np.argmax(v[::-1])), raw=True)
    return {"high52_gap": x - roll.max(), "high52_age": age / (HIGH_WINDOW - 1)}


def information_continuity(x: pd.Series) -> dict[str, pd.Series]:
    """Signe du gain x (part de baisses - part de hausses) : négatif = gain par petits pas réguliers, positif = quelques sauts."""
    r = x.diff()
    sign = pd.Series(np.sign(r), index=x.index)
    return {f"infodisc_{w}d": -np.sign(r.rolling(w).sum()) * sign.rolling(w).mean() for w in CONTINUITY_WINDOWS}


def acceleration(x: pd.Series) -> dict[str, pd.Series]:
    """Gain des w dernières séances moins celui des w précédentes, divisé par l'écart-type attendu de cette différence sous marche au hasard."""
    out = {}
    for w in ACCELERATION_WINDOWS:
        sd = x.diff().rolling(2 * w).std() * math.sqrt(2 * w)
        out[f"momaccel_{w}d"] = (x.diff(w) - x.diff(w).shift(w)) / sd.where(sd > 1e-12)
    return out


def max_effect(x: pd.Series) -> dict[str, pd.Series]:
    """Plus forte hausse du mois, et moyenne des cinq plus fortes."""
    roll = x.diff().rolling(MAX_EFFECT_WINDOW)
    top = roll.apply(lambda v: float(np.sort(v)[-MAX_EFFECT_TOP:].mean()), raw=True)
    return {"max1_21d": roll.max(), f"max{MAX_EFFECT_TOP}_21d": top}


BUILDERS = {"high_52w": high_52w, "information_continuity": information_continuity,
            "acceleration": acceleration, "max_effect": max_effect}
