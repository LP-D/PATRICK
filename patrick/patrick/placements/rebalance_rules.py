"""Règles de rééquilibrage (AL11) et rééquilibrage par les seuls versements (AL12).

Une règle est une fonction `(rang du mois, poids détenus) -> poids visés ou None`, à passer à `oos_judge.simulate`. `contribution_split` répartit
un versement sans rien vendre : il comble d'abord les lignes les plus en retard, ce qui minimise l'écart maximal à la cible.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
import pandas as pd

from patrick.placements.oos_judge import COST, CTO_TAX, _rebalance, _tax
from patrick.placements.stats import FREQ

Rule = Callable[[int, pd.Series], "pd.Series | None"]


def calendar_rule(target: pd.Series, every: int, start: int = 0) -> Rule:
    """Retour à la cible tous les `every` mois ; `every=0` : jamais après la mise en place."""
    return lambda t, held: target if t == start or (every and (t - start) % every == 0) else None


def band_rule(target: pd.Series, absolute: float = 0.05, relative: float = 0.25, start: int = 0, check: int = 1) -> Rule:
    """Retour à la cible quand une ligne s'écarte de plus de `absolute` (en points de poids) ou de `relative` fois son poids visé, le plus petit
    des deux ; contrôle tous les `check` mois."""
    width = np.minimum(absolute, relative * target)

    def rule(t: int, held: pd.Series) -> pd.Series | None:
        if t == start:
            return target
        if (t - start) % check:
            return None
        return target if ((held.reindex(target.index).fillna(0.0) - target).abs() > width).any() else None
    return rule


def tracking_gap(R: pd.DataFrame, rule: Rule, target: pd.Series, cash: str, start: int = 0) -> float:
    """Écart moyen à la cible en cours de route : moitié de la somme des écarts de poids (part du portefeuille mal placée)."""
    X, h = R.to_numpy(dtype=float), None
    goal = target.reindex(R.columns).fillna(0.0).to_numpy()
    gaps = []
    for t in range(start, len(R)):
        held = pd.Series(goal if h is None else h, index=R.columns)
        want = rule(t, held)
        w = held.to_numpy() if want is None else want.reindex(R.columns).fillna(0.0).to_numpy()
        w = w * (1 + X[t])
        h = w / w.sum()
        gaps.append(0.5 * float(np.abs(h - goal).sum()))
    return float(np.mean(gaps))


def contribution_split(values: np.ndarray, target: np.ndarray, amount: float) -> np.ndarray:
    """Répartition d'un versement, sans vente : parts positives de somme `amount`. Les lignes au-dessus de leur cible ne reçoivent rien, les autres
    sont remontées au même taux de remplissage `valeur / cible` (remplissage par le bas). Exact dès que le versement suffit."""
    h, w = np.asarray(values, dtype=float), np.asarray(target, dtype=float)
    if amount < 0 or (h < 0).any() or (w < 0).any() or w.sum() <= 0:
        raise ValueError("Versement, valeurs et cibles doivent être positifs.")
    out, on = np.zeros_like(h), w > 0
    level = h[on] / w[on]
    order = np.argsort(level)
    ho, wo = h[on][order], w[on][order]
    fill = 0.0
    for k in range(1, len(order) + 1):                                    # les k lignes les plus en retard remontées ensemble
        fill = (amount + ho[:k].sum()) / wo[:k].sum()
        if k == len(order) or fill <= level[order][k]:
            break
    out[on] = np.maximum(fill * w[on] - h[on], 0.0)
    return out


@dataclass(frozen=True)
class SavingPath:
    final: float                 # valeur après impôts pour le total versé
    irr: float                   # rendement interne annuel net
    gap: float                   # écart moyen à la cible
    costs: float
    taxes: float


def save_monthly(R: pd.DataFrame, target: pd.Series, monthly: float, initial: float = 0.0, mode: str = "contributions", cost: float = COST,
                 tax: float = CTO_TAX, exit_tax: float | None = None) -> SavingPath:
    """Épargne mensuelle selon trois modes : `contributions` (versements vers les lignes en retard, aucune vente), `pro_rata` (versements aux poids
    visés, aucune vente) et `yearly` (versements aux poids visés, plus ventes et achats de retour à la cible chaque décembre)."""
    from patrick.placements.projection import irr

    if mode not in ("contributions", "pro_rata", "yearly"):
        raise ValueError(f"mode inconnu : {mode}")
    w = target.reindex(R.columns).fillna(0.0).to_numpy(dtype=float)
    rate, days = np.full(len(w), cost), R.index.to_series()
    month, year = days.dt.month.to_numpy(), days.dt.year.to_numpy()
    h, basis = np.zeros(len(w)), np.zeros(len(w))
    losses: list[list[float]] = []
    flows, gaps = np.zeros(len(R) + 1), []
    costs = taxes = 0.0
    for t, r in enumerate(R.to_numpy(dtype=float)):
        amount = monthly + (initial if t == 0 else 0.0)
        flows[t] -= amount
        buy = amount / (1 + cost)
        costs += amount - buy
        add = contribution_split(h, w, buy) if mode == "contributions" else w * buy
        h, basis = h + add, basis + add
        h = h * (1 + r)
        if mode == "yearly" and month[t] == 12:
            h, basis, gain, paid, _ = _rebalance(h, basis, w, rate)
            due = _tax(gain, losses, int(year[t]), tax) if tax else 0.0
            keep = 1 - due / h.sum()                                      # la petite vente qui paie l'impôt n'est pas retaxée dans l'année
            h, basis = h * keep, basis * keep
            costs, taxes = costs + paid, taxes + due
        gaps.append(0.5 * float(np.abs(h / h.sum() - w).sum()))
    gain = float((h - basis).sum())
    leave = tax if exit_tax is None else exit_tax
    if not tax and exit_tax is not None:                                  # enveloppe : gain total = valeur moins versements
        gain = float(h.sum() + flows.sum())
    due = _tax(gain, losses, int(year[-1]), leave) if gain > 0 else 0.0
    flows[-1] += h.sum() - due
    return SavingPath(float(h.sum() - due), irr(flows) or 0.0, float(np.mean(gaps[FREQ:])), costs, taxes + due)
