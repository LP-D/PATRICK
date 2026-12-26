"""Une obligation à taux fixe face à la courbe : portage et roulement (AL23), sensibilité par point de courbe (AL24), défaut implicite (AL25).

Mêmes conventions que `bonds.py` (coupon annuel, remboursement au pair, intérêts courus ACT/ACT, prix en fraction du nominal). L'obligation est
actualisée sur la courbe zéro-coupon plus un écart constant (`spread`) qui redonne exactement son prix : l'écart résume le crédit, la liquidité
et l'erreur d'ajustement de la courbe. Tout est calculé avant frais et impôts.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.core.lazy import lazy_module
from patrick.wealth.bonds import (
    BondError,
    accrued_interest,
    coupon_period,
    yield_to_maturity,
)
from patrick.wealth.rates_curve import Curve

_scipy_optimize = lazy_module("scipy.optimize")

KEYS = (1.0, 2.0, 5.0, 10.0, 20.0, 30.0)
BUMP = 1e-4                                      # un point de base
RECOVERY = 0.40                                  # convention de marché pour une dette senior non garantie ; à faire varier, pas une mesure


def cash_flows(rate: float, maturity, day) -> tuple[np.ndarray, np.ndarray]:
    """`(années jusqu'au flux, montant pour 1 de nominal)`, coupons après `day` et remboursement."""
    d, mat = pd.Timestamp(day), pd.Timestamp(maturity)
    if d >= mat:
        raise BondError("obligation échue")
    prev, nxt = coupon_period(mat, d)
    first, n = (nxt - d).days / (nxt - prev).days, int(mat.year - nxt.year)
    t = first + np.arange(n + 1)
    cf = np.full(n + 1, float(rate))
    cf[-1] += 1.0
    return t, cf


def present_value(t: np.ndarray, cf: np.ndarray, curve: Curve, spread: float = 0.0, shift: np.ndarray | float = 0.0) -> float:
    return float(cf @ np.exp(-(curve.zero(t) + spread + shift) * t))


def implied_spread(rate: float, maturity, day, clean: float, curve: Curve) -> float:
    """Écart continu constant sur la courbe qui redonne le prix coté (pied de coupon)."""
    t, cf = cash_flows(rate, maturity, day)
    dirty = clean + accrued_interest(1.0, rate, maturity, day)
    try:
        return float(_scipy_optimize.brentq(lambda s: present_value(t, cf, curve, s) - dirty, -0.5, 2.0, xtol=1e-14))
    except ValueError as exc:
        raise BondError(f"prix {clean:.4f} hors de portée d'un écart réaliste") from exc


def carry_roll(rate: float, maturity, day, clean: float, curve: Curve, months: int = 12) -> dict:
    """Rendement sur `months` mois si la courbe et l'écart ne bougent pas, en part du prix payé (coupon couru compris).

    `carry` : ce que rapporte l'obligation à rendement actuariel inchangé ; `roll` : le supplément dû au glissement vers des maturités plus
    courtes, donc souvent moins rémunérées ; `total` = `carry` + `roll`. Coupons reçus gardés sans intérêt. `excess` : `total` moins le taux de
    la courbe à cet horizon. Courbe inchangée est une hypothèse de calcul, pas une prévision."""
    start, end = pd.Timestamp(day), pd.Timestamp(day) + pd.DateOffset(months=months)
    if end >= pd.Timestamp(maturity):
        raise BondError("l'obligation est remboursée avant la fin de la période")
    spread = implied_spread(rate, maturity, day, clean, curve)
    paid = clean + accrued_interest(1.0, rate, maturity, day)
    coupons = rate * (len(cash_flows(rate, maturity, start)[0]) - len(cash_flows(rate, maturity, end)[0]))
    t, cf = cash_flows(rate, maturity, end)
    later = present_value(t, cf, curve, spread)
    y = yield_to_maturity(rate, maturity, day, clean)
    same_yield = float(cf @ (1 + y) ** -t)
    total, carry = (later + coupons) / paid - 1, (same_yield + coupons) / paid - 1
    funding = float(1 / curve.discount(months / 12) - 1)
    return {"total": total, "carry": carry, "roll": total - carry, "excess": total - funding, "spread": spread, "ytm": y}


def _tents(t: np.ndarray, keys: tuple[float, ...]) -> np.ndarray:
    """Chocs triangulaires `(clés, flux)` : 1 à sa clé, 0 aux voisines, plats au-delà des extrémités. Leur somme vaut 1 partout."""
    return np.array([np.interp(t, keys, row) for row in np.eye(len(keys))])


def key_rate_durations(rate: float, maturity, day, clean: float, curve: Curve, keys: tuple[float, ...] = KEYS) -> dict[float, float]:
    """Baisse relative du prix pour +1 point de taux à CHAQUE maturité clé, les autres immobiles. La somme est la sensibilité à un déplacement
    parallèle de la courbe."""
    t, cf = cash_flows(rate, maturity, day)
    s = implied_spread(rate, maturity, day, clean, curve)
    base = present_value(t, cf, curve, s)
    out = {}
    for k, tent in zip(keys, _tents(t, keys), strict=True):
        up, down = (present_value(t, cf, curve, s, sign * BUMP * tent) for sign in (1, -1))
        out[k] = (down - up) / (2 * BUMP * base)
    return out


def portfolio_key_rates(positions: list[tuple[float, dict[float, float]]]) -> dict[float, float]:
    """Sensibilités d'un ensemble d'obligations : moyenne pondérée par la valeur ; `positions` : `(valeur, key_rate_durations)`."""
    total = sum(v for v, _ in positions)
    if total <= 0:
        raise BondError("aucune valeur à pondérer")
    return {k: sum(v * d[k] for v, d in positions) / total for k in positions[0][1]}


def default_intensity(rate: float, maturity, day, clean: float, curve: Curve, recovery: float = RECOVERY) -> float:
    """Intensité annuelle de défaut constante qui redonne le prix sur une courbe SANS risque. En cas de défaut entre deux coupons, le porteur
    reçoit `recovery` fois le nominal, au milieu de la période. Bornée à zéro : un écart négatif ne contient pas de défaut."""
    if not 0 <= recovery < 1:
        raise BondError("le taux de recouvrement doit être compris entre 0 et 1")
    t, cf = cash_flows(rate, maturity, day)
    dirty = clean + accrued_interest(1.0, rate, maturity, day)
    before = np.concatenate([[0.0], t[:-1]])
    mid = (before + t) / 2

    def value(h: float) -> float:
        alive, gone = np.exp(-h * t), np.exp(-h * before) - np.exp(-h * t)
        return float((cf * curve.discount(t)) @ alive + recovery * curve.discount(mid) @ gone)

    if value(0.0) <= dirty:
        return 0.0
    try:
        return float(_scipy_optimize.brentq(lambda h: value(h) - dirty, 0.0, 20.0, xtol=1e-13))
    except ValueError as exc:
        raise BondError("prix inférieur au recouvrement supposé : aucune probabilité de défaut ne l'explique") from exc


def default_table(rate: float, maturity, day, clean: float, curve: Curve, recoveries: tuple[float, ...] = (0.2, 0.3, 0.4, 0.5, 0.6)) -> pd.DataFrame:
    """Probabilité de défaut implicite selon le recouvrement supposé : à un an, jusqu'à l'échéance, et approximation `écart / (1 - R)`.

    Probabilité « implicite » : elle contient aussi la prime de risque et de liquidité, donc dépasse la fréquence réelle des défauts."""
    s, last = implied_spread(rate, maturity, day, clean, curve), float(cash_flows(rate, maturity, day)[0][-1])
    rows = []
    for r in recoveries:
        h = default_intensity(rate, maturity, day, clean, curve, r)
        rows.append({"recovery": r, "intensity": h, "one_year": 1 - np.exp(-h), "to_maturity": 1 - np.exp(-h * last), "rule_of_thumb": max(s, 0.0) / (1 - r)})
    return pd.DataFrame(rows).set_index("recovery")
