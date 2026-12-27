"""Prix et grecques d'une option européenne (Black-Scholes-Merton, dividende continu) et volatilité implicite d'un prix.

Une option américaine (actions et ETF américains) vaut un peu plus : l'écart est faible pour un call sans dividende proche, plus net pour un put
très dans la monnaie. Le modèle suppose une volatilité constante ; le sourire (`option_smile.py`) dit de combien le marché s'en écarte."""
from __future__ import annotations

import math

import numpy as np
from scipy.special import ndtr

from patrick.econometrics.option_smile import total_variance

DAYS = 365.0


def _check(spot: float, strike: float, years: float) -> None:
    if not (spot > 0 and strike > 0 and years > 0):
        raise ValueError("Cours, prix d'exercice et durée doivent être positifs.")


def price(kind: str, spot: float, strike: float, years: float, sigma: float, rate: float = 0.0, dividend: float = 0.0) -> dict:
    """`{price, delta, gamma, vega, theta, rho, d2_prob, breakeven}` pour une unité du sous-jacent. `vega` : pour 1 point de volatilité ;
    `theta` : par jour de calendrier ; `rho` : pour 1 point de taux ; `d2_prob` : probabilité NEUTRE AU RISQUE de finir dans la monnaie."""
    _check(spot, strike, years)
    if kind not in ("C", "P"):
        raise ValueError("Type d'option attendu : C ou P.")
    if sigma <= 0:
        raise ValueError("La volatilité doit être positive.")
    sign = 1.0 if kind == "C" else -1.0
    root = sigma * math.sqrt(years)
    d1 = (math.log(spot / strike) + (rate - dividend + sigma ** 2 / 2) * years) / root
    d2 = d1 - root
    carry, discount = math.exp(-dividend * years), math.exp(-rate * years)
    density = math.exp(-d1 * d1 / 2) / math.sqrt(2 * math.pi)
    n1, n2 = float(ndtr(sign * d1)), float(ndtr(sign * d2))
    value = sign * (spot * carry * n1 - strike * discount * n2)
    theta = (-spot * carry * density * sigma / (2 * math.sqrt(years)) - sign * rate * strike * discount * n2 + sign * dividend * spot * carry * n1)
    return {"price": value, "delta": sign * carry * n1, "gamma": carry * density / (spot * root), "vega": spot * carry * density * math.sqrt(years) / 100,
            "theta": theta / DAYS, "rho": sign * strike * years * discount * n2 / 100, "d2_prob": n2, "breakeven": strike + sign * value}


def implied_volatility(kind: str, premium: float, spot: float, strike: float, years: float, rate: float = 0.0, dividend: float = 0.0) -> float | None:
    """Volatilité qui redonne `premium`, ou None si ce prix sort des bornes d'arbitrage."""
    _check(spot, strike, years)
    forward, discount = spot * math.exp((rate - dividend) * years), math.exp(-rate * years)
    k = math.log(strike / forward)
    call = premium / (discount * forward) + (0.0 if kind == "C" else 1 - math.exp(k))
    w = float(total_variance(np.array([k]), np.array([call]))[0])
    return math.sqrt(w / years) if math.isfinite(w) else None
