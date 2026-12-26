"""Trajectoires d'allocation (AL17) et règles de retrait (AL18 ; Guyton et Klinger, 2006), en pouvoir d'achat.

`stock`, `bond` : rendements annuels RÉELS, un tableau `(trajectoires, années)`. Les retraits ont lieu en début d'année. Rien n'est un conseil : ces
fonctions disent ce qu'une règle aurait donné sur les trajectoires fournies.
"""
from __future__ import annotations

from collections.abc import Callable

import numpy as np

# Paramètres publiés par Guyton et Klinger : garde-fous à 20 % du taux de départ, ajustement de 10 %, plus de baisse les 15 dernières années.
GUARD, STEP, LAST_YEARS = 0.20, 0.10, 15

# (année écoulée, durée, richesse rapportée à la trajectoire prévue) -> part en actions
Glide = Callable[[int, int, np.ndarray], np.ndarray]


def fixed_glide(share: float) -> Glide:
    return lambda year, years, ratio: np.full(len(ratio), share)


def age_glide(start: float, end: float) -> Glide:
    """Part en actions qui descend en ligne droite (« 100 moins l'âge » sur 40 ans : 0,75 vers 0,35)."""
    return lambda year, years, ratio: np.full(len(ratio), start + (end - start) * year / max(years - 1, 1))


def guarded_glide(start: float, end: float, width: float = 0.2, cut: float = 0.2) -> Glide:
    """Règle d'âge, moins `cut` quand la richesse dépasse la trajectoire prévue de `width` (l'avance est mise à l'abri), plus `cut` en retard."""
    base = age_glide(start, end)
    return lambda year, years, ratio: np.clip(base(year, years, ratio) - cut * (ratio > 1 + width) + cut * (ratio < 1 - width), 0.0, 1.0)


def accumulate(stock: np.ndarray, bond: np.ndarray, glide: Glide, planned: float = 0.03, cost: float = 0.0) -> tuple[np.ndarray, np.ndarray]:
    """Un euro réel versé au début de chaque année : `(richesse finale, part moyenne en actions)`, une valeur par trajectoire."""
    n, years = stock.shape
    wealth, plan, held, mean = np.zeros(n), 0.0, np.zeros(n), np.zeros(n)
    for y in range(years):
        wealth, plan = wealth + 1, plan + 1
        share = glide(y, years, wealth / plan)
        held = held / wealth                                             # part en actions avant échange, versement compris
        wealth = wealth * (1 - cost * np.abs(share - held))
        up, down = wealth * share * (1 + stock[:, y]), wealth * (1 - share) * (1 + bond[:, y])
        wealth, held, plan = up + down, up, plan * (1 + planned)
        mean += share / years
    return wealth, mean


def withdraw(stock: np.ndarray, bond: np.ndarray, rate: float, share: float = 0.6, guard: bool = False, inflation: np.ndarray | None = None) -> dict:
    """Retraits réels d'un capital de 1 : `spending` (trajectoires, années), `final`, `ruined`.

    `guard=False` : montant constant en pouvoir d'achat. `guard=True` : pas de revalorisation après une année de perte nominale si le taux de
    retrait courant dépasse celui de départ ; retrait réduit de 10 % quand ce taux dépasse 120 % du départ (sauf les 15 dernières années), relevé
    de 10 % quand il passe sous 80 %."""
    n, years = stock.shape
    pi = np.zeros_like(stock) if inflation is None else inflation
    capital, pay = np.ones(n), np.full(n, rate)
    spending = np.zeros((n, years))
    for y in range(years):
        if guard and y:
            now = pay / np.maximum(capital, 1e-12)
            real = share * stock[:, y - 1] + (1 - share) * bond[:, y - 1]
            frozen = ((1 + real) * (1 + pi[:, y - 1]) < 1) & (now > rate)
            pay = np.where(frozen, pay / (1 + np.maximum(pi[:, y - 1], 0.0)), pay)
            now = pay / np.maximum(capital, 1e-12)
            if years - y > LAST_YEARS:
                pay = np.where(now > rate * (1 + GUARD), pay * (1 - STEP), pay)
            pay = np.where(now < rate * (1 - GUARD), pay * (1 + STEP), pay)
        taken = np.minimum(pay, capital)
        spending[:, y] = taken
        capital = (capital - taken) * (1 + share * stock[:, y] + (1 - share) * bond[:, y])
    return {"spending": spending, "final": capital, "ruined": spending[:, -1] < pay * (1 - 1e-9)}


def bond_returns(yields: np.ndarray, maturity: float = 10.0) -> np.ndarray:
    """Rendement annuel d'une obligation au pair de `maturity` ans revendue un an plus tard ; `yields` : taux de fin d'année."""
    y0, y1, m = yields[:-1], yields[1:], maturity - 1
    return y0 + y0 / y1 * (1 - (1 + y1) ** -m) + (1 + y1) ** -m - 1
