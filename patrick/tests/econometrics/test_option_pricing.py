"""Prix et grecques de Black-Scholes-Merton (`econometrics/option_pricing.py`)."""
from __future__ import annotations

import math

import pytest

from patrick.econometrics import option_pricing as op

ARGS = {"spot": 100.0, "strike": 105.0, "years": 0.5, "sigma": 0.25, "rate": 0.03, "dividend": 0.01}


def test_textbook_prices_and_parity():
    assert op.price("C", 42, 40, 0.5, 0.20, 0.10)["price"] == pytest.approx(4.76, abs=0.005)          # Hull, exemple 15.6
    assert op.price("P", 42, 40, 0.5, 0.20, 0.10)["price"] == pytest.approx(0.81, abs=0.005)
    call, put = op.price("C", **ARGS), op.price("P", **ARGS)
    assert call["price"] - put["price"] == pytest.approx(100 * math.exp(-0.005) - 105 * math.exp(-0.015))
    assert call["breakeven"] == pytest.approx(105 + call["price"]) and put["breakeven"] == pytest.approx(105 - put["price"])


@pytest.mark.parametrize("kind", ["C", "P"])
def test_greeks_are_the_derivatives_of_the_price(kind):
    def value(**change):
        return op.price(kind, **{**ARGS, **change})["price"]

    def slope(name, step, scale=1.0):
        return (value(**{name: ARGS[name] + step}) - value(**{name: ARGS[name] - step})) / (2 * step) * scale
    g = op.price(kind, **ARGS)
    assert g["delta"] == pytest.approx(slope("spot", 0.01), rel=1e-5)
    assert g["gamma"] == pytest.approx((value(spot=100.1) - 2 * value() + value(spot=99.9)) / 0.01, rel=1e-4)
    assert g["vega"] == pytest.approx(slope("sigma", 1e-4, 0.01), rel=1e-5)
    assert g["rho"] == pytest.approx(slope("rate", 1e-4, 0.01), rel=1e-5)
    assert g["theta"] == pytest.approx(-slope("years", 1e-5, 1 / 365), rel=1e-4)


@pytest.mark.parametrize("kind", ["C", "P"])
def test_the_implied_volatility_gives_the_price_back(kind):
    premium = op.price(kind, **ARGS)["price"]
    args = {k: v for k, v in ARGS.items() if k != "sigma"}
    assert op.implied_volatility(kind, premium, **args) == pytest.approx(0.25, abs=1e-6)
    assert op.implied_volatility(kind, 200.0, **args) is None


def test_impossible_inputs_are_refused():
    for change in ({"spot": 0}, {"years": 0}, {"sigma": 0}):
        with pytest.raises(ValueError):
            op.price("C", **{**ARGS, **change})
    with pytest.raises(ValueError):
        op.price("X", **ARGS)
