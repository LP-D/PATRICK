"""Placement des actifs entre PEA, compte-titres et assurance-vie (AL13).

L'allocation d'ensemble est donnée ; seule la question « quel actif dans quelle enveloppe » est résolue, par programme linéaire : maximiser la
valeur finale attendue nette d'impôts, sous les plafonds de versement, l'éligibilité et la cible de chaque actif. Taux et plafonds :
`envelopes.py` et `tax_rules.py` (service-public.gouv.fr, fiches F21618, F2385, F2329 et F22414, relues le 26/12/2026). Simplifications : un seul
versement au départ, aucun rééquilibrage, revenus réinvestis, vente totale au terme, taux 2026 constants, frais de gestion de l'assurance-vie sur
les unités de compte seulement. L'abattement annuel de l'assurance-vie, qui dépend des autres rachats, est compté une fois.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from patrick.core.lazy import lazy_module
from patrick.placements.envelopes import ENVELOPES, exit_tax

_scipy_optimize = lazy_module("scipy.optimize")

PEA_DEPOSITS = 150_000.0


@dataclass(frozen=True)
class Asset:
    growth: float                       # hausse annuelle attendue du cours (hypothèse de l'utilisateur)
    income: float = 0.0                 # coupon ou dividende versé chaque année
    pea: bool = False                   # éligible au PEA
    euro: bool = False                  # fonds en euros : assurance-vie seulement, prélèvements sociaux chaque année


def net_factor(asset: Asset, kind: str, years: int, allowance: bool = False) -> float:
    """Valeur nette au terme de 1 € placé. En compte-titres le revenu est taxé chaque année ; dans le PEA et l'assurance-vie, à la sortie."""
    env = ENVELOPES[kind]
    fee = 0.0 if asset.euro else env["mgmt_fee"] / 100
    if kind == "cto":
        rate = (env["ps_exit"] + env["ir_after"]) / 100
        value = basis = 1.0
        for _ in range(years):
            paid = value * asset.income * (1 - rate)
            value, basis = value * (1 + asset.growth) + paid, basis + paid
        return value - max(value - basis, 0.0) * rate
    total = asset.growth + asset.income
    if asset.euro:
        total *= 1 - env["euro_ps"] / 100
    value = ((1 + total) * (1 - fee)) ** years
    taxed = value - 1 if asset.euro else 0.0
    rules = env if allowance else {**env, "allowance": 0.0}
    return value - exit_tax(value - 1, 1.0, years, rules, taxed)["total"]


def locate(assets: dict[str, Asset], target: dict[str, float], years: int, room: dict[str, float]) -> dict:
    """`target` : euros à placer par actif ; `room` : versements possibles par enveloppe (le PEA est borné à 150 000 €).

    Renvoie `placement` (actifs en lignes, enveloppes en colonnes), `net`, et la même chose pour une répartition au prorata des places."""
    kinds = list(room)
    names = list(assets)
    cap = {k: min(room[k], PEA_DEPOSITS) if k == "pea" else room[k] for k in kinds}
    ok = np.array([[not (k == "pea" and not assets[a].pea) and not (assets[a].euro and k != "av") for k in kinds] for a in names])
    F = np.array([[net_factor(assets[a], k, years) if ok[i, j] else 0.0 for j, k in enumerate(kinds)] for i, a in enumerate(names)])
    n, m = F.shape
    rows = np.zeros((n, n * m))
    cols = np.zeros((m, n * m))
    for i in range(n):
        rows[i, i * m:(i + 1) * m] = 1
    for j in range(m):
        cols[j, j::m] = 1
    want, limit = np.array([target[a] for a in names]), np.array([cap[k] for k in kinds])

    def solve(cost: np.ndarray) -> np.ndarray:
        res = _scipy_optimize.linprog(cost, A_eq=rows, b_eq=want, A_ub=cols, b_ub=limit,
                                      bounds=[(0, None if good else 0) for good in ok.ravel()], method="highs")
        if not res.success:
            raise ValueError("Les enveloppes ne peuvent pas accueillir cette allocation (plafonds ou éligibilité).")
        return res.x.reshape(n, m)

    best, worst = solve(-F.ravel()), solve(F.ravel())
    frame = lambda x: pd.DataFrame(x, index=names, columns=kinds)
    return {"placement": frame(best), "net": float((best * F).sum()), "worst": frame(worst), "net_worst": float((worst * F).sum()), "factors": frame(F)}


def annual_gain(best: float, other: float, years: int) -> float:
    """Écart de rendement annuel net entre deux placements de la même somme."""
    return (best / other) ** (1 / years) - 1
