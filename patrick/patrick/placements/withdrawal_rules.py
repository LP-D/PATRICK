"""Règles de retrait à garde-fous (AL18 ; Guyton et Klinger, 2006) contre retrait fixe, en pouvoir d'achat.

`stock`, `bond` : rendements annuels RÉELS, un tableau `(trajectoires, années)`. Les retraits ont lieu en début d'année, avant impôts et frais. Rien
n'est un conseil : la fonction dit ce qu'une règle aurait donné sur les trajectoires fournies. Les garde-fous ne créent pas de rendement : ils
remplacent le risque d'épuisement par des retraits plus bas. Il faut donc lire `spending` avec `ruined`, jamais `ruined` seul.
"""
from __future__ import annotations

import numpy as np

# Paramètres publiés par Guyton et Klinger : garde-fous à 20 % du taux de départ, ajustement de 10 %, plus de baisse les 15 dernières années.
GUARD, STEP, LAST_YEARS = 0.20, 0.10, 15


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
