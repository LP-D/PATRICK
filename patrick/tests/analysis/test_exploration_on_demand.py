"""Études à la demande de /exploration (`exploration/on_demand.py`) : ce qu'elles concluent sur des séries dont la réponse est connue."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.econometrics.threshold_coint import simulate_threshold_pair
from patrick.exploration import on_demand as OD


def _noise(n=500, k=3, seed=0) -> pd.DataFrame:
    values = np.random.default_rng(seed).standard_normal((n, k)) * 0.01
    return pd.DataFrame(values, index=pd.bdate_range("2020-01-01", periods=n), columns=list("ABC")[:k])


def _levels(returns: pd.DataFrame) -> pd.DataFrame:
    return 100 * np.exp(returns.cumsum())


def test_an_explosive_price_is_flagged_and_its_neighbours_count_in_the_p_value():
    r = _noise(300)
    y = np.zeros(300)
    for t in range(1, 300):
        y[t] = y[t - 1] * (1.05 if 180 <= t < 240 else 1.0) + r["A"].iloc[t] + (0.02 if t == 180 else 0)
    levels = _levels(r).assign(A=100 * np.exp(y))
    res = OD.run("bubble", levels, r, "D", "A", None)
    assert res["verdict"] == "bubble_yes" and res["episodes"] and res["n_tests"] == 3
    assert res["p_adj"] == pytest.approx(3 * res["p"])


def test_random_walks_rarely_give_a_bubble_and_a_long_series_goes_weekly():
    """Fausses alertes mesurées le 2026-12-27 sur 200 marches au hasard : 2,5 à 4 % à 5 %. Six tirages : une seule au plus (la graine 0 en est une)."""
    got = [OD.run("bubble", _levels(r), r, "D", "A", None) for r in (_noise(700, seed=s) for s in range(6))]
    assert sum(g["verdict"] == "bubble_yes" for g in got) <= 1
    assert all(g["weekly"] is True and len(g["chart"]["x"]) < 150 for g in got)


def test_a_gap_that_only_closes_past_a_band_is_told_from_unlinked_prices():
    pair = simulate_threshold_pair(900, 0.05, -0.35, seed=2).rename(columns={"a": "A", "b": "B"})
    linked = OD.run("threshold", pair, np.log(pair).diff().dropna(), "D", "A", "B")
    assert linked["verdict"] == "threshold_yes" and linked["n_tests"] == 1
    r = _noise(500)
    assert OD.run("threshold", _levels(r), r, "D", "A", "B")["verdict"] == "threshold_unlinked"


def test_a_same_day_link_is_not_sold_as_a_lead():
    r = _noise(900, seed=4)
    together, lead = r.copy(), r.copy()
    together["B"] = 0.7 * r["A"] + r["B"]
    lead["B"] = 0.7 * r["A"].shift(1).fillna(0) + r["B"]
    got = {name: OD.run("response", _levels(f), f, "D", "A", "B")["verdict"] for name, f in (("together", together), ("lead", lead), ("none", r))}
    assert got == {"together": "response_same_day", "lead": "response_after", "none": "response_none"}


def test_granger_through_time_finds_the_direction_that_exists():
    r = _noise(400, 2, seed=5)
    r["B"] = 0.6 * r["A"].shift(1).fillna(0) + r["B"]
    yes, no = (OD.run("granger_time", _levels(r), r, "D", a, b) for a, b in (("A", "B"), ("B", "A")))
    assert (yes["verdict"], no["verdict"]) == ("granger_yes", "granger_no") and yes["n_tests"] == 2


def test_spillovers_are_read_against_the_noise_floor():
    r = _noise(600)
    assert OD.run("contagion", _levels(r), r, "D", None, None)["verdict"] == "contagion_no"
    shared = r.add(np.random.default_rng(9).standard_normal(600) * 0.02, axis=0)
    res = OD.run("contagion", _levels(shared), shared, "D", None, None)
    assert res["verdict"] == "contagion_yes" and res["p"] is None and {row["symbol"] for row in res["net"]} == {"A", "B", "C"}
    assert sum(row["net"] for row in res["net"]) == pytest.approx(0, abs=1e-9)
