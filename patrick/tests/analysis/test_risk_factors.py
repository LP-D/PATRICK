"""Facteurs de marché (IM8), liquidité (IM10) et comparaison de deux portefeuilles (IM11)."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.analysis import risk_compare as rc
from patrick.analysis import risk_factors as rf

BETAS = {"^GSPC": 0.9, "^TNX": -0.04, "DX-Y.NYB": 0.3, "CL=F": 0.05}


def _factor_world(seed: int, weeks: int = 220, lag: bool = False):
    rng, n = np.random.default_rng(seed), weeks * 5
    idx = pd.bdate_range("2020-01-06", periods=n)
    eq, usd, oil = rng.normal(0, 0.01, n), rng.normal(0, 0.004, n), rng.normal(0, 0.02, n)
    dy = rng.normal(0, 0.05, n)
    factors = {"^GSPC": pd.Series(100 * np.exp(np.cumsum(eq)), idx), "DX-Y.NYB": pd.Series(100 * np.exp(np.cumsum(usd)), idx),
               "CL=F": pd.Series(60 * np.exp(np.cumsum(oil)), idx), "^TNX": pd.Series(4 + np.cumsum(dy), idx)}
    moves = 0.9 * eq - 0.04 * dy + 0.3 * usd + 0.05 * oil
    if lag:                                                                # la place ferme avant : elle réagit le lendemain
        moves = np.roll(moves, 1)
    lines = {"A": pd.Series(50 * np.exp(np.cumsum(moves + rng.normal(0, 0.004, n))), idx), "B": pd.Series(20 * np.exp(np.cumsum(rng.normal(0, 0.004, n))), idx)}
    return lines, factors


@pytest.mark.parametrize("lag", [False, True])
def test_known_betas_are_found_even_when_closes_are_not_simultaneous(lag):
    hits, betas = [], []
    for seed in range(25):
        out = rf.factor_shocks(*_with_weights(_factor_world(seed, lag=lag)))
        betas.append([f["beta"] for f in out["factors"]])
        hits += [f["beta_lo"] <= 0.5 * BETAS[f["symbol"]] <= f["beta_hi"] for f in out["factors"]]
    known = 0.5 * np.array([0.9, -0.04, 0.3, 0.05])
    if lag:
        assert np.mean(betas, axis=0)[0] > 0.75 * known[0]                 # il manque un jour sur cinq, pas toute la réaction
    else:
        assert np.mean(betas, axis=0) == pytest.approx(known, abs=0.03) and 0.88 <= np.mean(hits) <= 0.99


def _with_weights(world):
    return world[0], {"A": 0.5, "B": 0.3}, world[1]


def test_effects_are_beta_times_shock_and_lines_add_up():
    out = rf.factor_shocks(*_with_weights(_factor_world(1)))
    assert out["available"] and out["missing"] == [] and 0 < out["r2"] < 1 and out["covered"] == pytest.approx(0.8)
    for f in out["factors"]:
        assert f["effect"] == pytest.approx(f["beta"] * f["shock"]) and f["effect_lo"] <= f["effect"] <= f["effect_hi"]
        assert sum(e["effect"] for e in f["lines"]) == pytest.approx(f["effect"])


def test_scenarios_add_the_factor_effects_and_the_vix_row_overlaps_the_equity_one():
    lines, weights, factors = _with_weights(_factor_world(3))
    factors["^VIX"] = 20 - 150 * factors["^GSPC"].pct_change().fillna(0).cumsum()
    out = rf.factor_shocks(lines, weights, factors)
    betas = {f["key"]: f["beta"] for f in out["factors"]}
    assert [s["key"] for s in out["scenarios"]] == [k for k, _ in rf.SCENARIOS]
    for s in out["scenarios"]:
        assert s["effect"] == pytest.approx(sum(betas[k] * v for k, v in s["moves"].items())) and s["effect_lo"] < s["effect"] < s["effect_hi"]
    assert out["vix"]["effect"] == pytest.approx(0.5 * 0.9 * -rf.VIX_SHOCK / 150, abs=0.01) and out["vix"]["p"] < 0.001
    without_oil = rf.factor_shocks(lines, weights, {**factors, "CL=F": None, "^VIX": None})
    assert without_oil["scenarios"] == [] and without_oil["vix"] is None


def test_the_reverse_stress_reaches_the_loss_with_the_risky_line_first():
    out = rf.factor_shocks(*_with_weights(_factor_world(1)))["reverse"]
    assert sum(r["contribution"] for r in out["rows"]) == pytest.approx(-rf.REVERSE_LOSS) and out["rows"][0]["symbol"] == "A"


def test_negative_oil_and_a_missing_factor_do_not_break_the_estimate():
    lines, factors = _factor_world(2)
    factors["CL=F"].iloc[304] = -37.6                                      # un vendredi à prix négatif : deux semaines sans rendement
    whole = rf.factor_shocks(lines, {"A": 0.5, "B": 0.3}, _factor_world(2)[1])
    out = rf.factor_shocks(lines, {"A": 0.5, "B": 0.3}, {**factors, "^TNX": None})
    assert out["missing"] == ["rates"] and out["n"] == whole["n"] - 2 and abs(out["factors"][-1]["beta"]) < 0.2
    assert not rf.factor_shocks({s: v.iloc[-200:] for s, v in lines.items()}, {"A": 0.5, "B": 0.3}, factors)["available"]


# ----------------------------------------------------------------------------------------------------------------- IM10
def _bars(volume, close=10.0, n=30):
    return pd.DataFrame({"close": close, "volume": volume}, index=pd.bdate_range("2026-01-01", periods=n)).astype(float)


def test_days_to_sell_at_ten_percent_of_the_average_volume():
    bars = {"BIG": _bars(1000), "COIN-USD": _bars(5000, close=50.0), "IDX": _bars(0)}
    prices = {"BIG": pd.Series([10.0]), "COIN-USD": pd.Series([40.0]), "IDX": pd.Series([5.0])}
    rows = [{"symbol": "BIG", "value": 5000.0}, {"symbol": "COIN-USD", "value": 400.0}, {"symbol": "IDX", "value": 600.0}]
    out = rf.liquidity(rows, prices.get, bars.get)
    days = {r["symbol"]: r["days"] for r in out["rows"]}
    assert days == {"BIG": pytest.approx(5.0), "COIN-USD": pytest.approx(1.0), "IDX": None}      # 500 titres / 100 par jour ; 10 unités / (5000 / 50 × 10 %)
    assert out["rows"][-1]["symbol"] == "IDX" and out["measured_share"] == pytest.approx(0.9)
    assert out["sold"]["1"] == pytest.approx((1000 + 400) / 6000) and out["sold"]["5"] == pytest.approx(5400 / 6000)


def test_no_volume_or_too_few_sessions_is_not_measurable():
    assert rf.average_volume(None, "A") is None and rf.average_volume(_bars(100, n=10), "A") is None
    half = _bars(100)
    half.iloc[-20::2, 1] = 0
    assert rf.average_volume(half, "A") is None


# ----------------------------------------------------------------------------------------------------------------- IM11
def _prices(n=600):
    rng, idx = np.random.default_rng(9), pd.bdate_range("2023-01-02", periods=n)
    return {s: pd.Series(100 * np.cumprod(1 + rng.normal(0, v, n)), index=idx) for s, v in (("X", 0.01), ("Y", 0.02), ("Z", 0.01))}


def test_a_portfolio_compared_with_itself_and_with_its_opposite():
    p = _prices()
    long, short = {"label": "a", "weights": {"X": 0.6, "Y": 0.4}}, {"label": "b", "weights": {"X": -0.6, "Y": -0.4}}
    same = rc.compare(long, {**long, "label": "b"}, p.get)
    assert same["correlation"] == pytest.approx(1) and same["gap_vol"] == pytest.approx(0, abs=1e-12) and same["sides"][0]["vol"] == same["sides"][1]["vol"]
    out = rc.compare(long, short, p.get)
    a, b = out["sides"]
    assert out["correlation"] == pytest.approx(-1) and a["vol"] == pytest.approx(b["vol"]) and (a["net"], b["net"], b["gross"]) == pytest.approx((1, -1, 1))
    assert a["bets"]["n"] == 2 and b["bets"] is None


def test_both_sides_use_the_same_days_and_gaps_are_sorted():
    p = _prices()
    p["Z"] = p["Z"].iloc[-300:]
    out = rc.compare({"label": "a", "weights": {"X": 0.5}}, {"label": "b", "weights": {"X": 0.4, "Z": 0.6}}, p.get)
    assert out["n"] == 299 and [r["symbol"] for r in out["lines"]] == ["Z", "X"]
    assert out["sides"][0]["vol"] == pytest.approx(0.5 * p["X"].pct_change().iloc[-299:].std(ddof=1) * np.sqrt(252))
    assert rc.compare({"label": "a", "weights": {}}, {"label": "b", "weights": {"X": 1.0}}, p.get)["reason"] == "empty"


def test_fund_weights_keep_the_side_and_use_the_notional_of_a_margin_position():
    snap = {"kpis": {"nav": 1000.0}, "positions": [
        {"status": "open", "symbol": "X", "side": "long", "value_base": 300.0}, {"status": "open", "symbol": "Y", "side": "short", "value_base": 200.0},
        {"status": "open", "symbol": "F=F", "side": "short", "value_base": 0.0, "quantity": 2, "last_price": 100.0, "fx_now": 0.5}, {"status": "closed", "symbol": "Z", "value_base": 9.0}]}
    assert rc.fund_weights(snap) == pytest.approx({"X": 0.3, "Y": -0.2, "F=F": -0.1})
