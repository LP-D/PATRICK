"""Versement unique ou étalé (IM34), phase de retrait (IM35), réglage de l'épargne (RA31) ; données inventées."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.placements import optimize, projection, service, tools


def _monthly(values):
    return pd.Series(values, index=pd.date_range("2015-01-31", periods=len(values), freq="ME"), dtype=float)


def test_spreading_only_lags_when_prices_rise_every_month_and_the_wait_earns_the_cash_rate():
    up, safe = _monthly([0.01] * 60), _monthly([0.002] * 60)
    out = tools.lump_vs_spread(up, safe, 1200, 3, 12)
    assert out["share_lump_ahead"] == 1.0 and out["windows"] == 49 and out["independent"] == 5
    by_hand = 400 * (1.01 ** 12 + 1.002 * 1.01 ** 11 + 1.002 ** 2 * 1.01 ** 10)
    assert out["spread"]["p50"] == pytest.approx(by_hand) and out["lump"]["p50"] == pytest.approx(1200 * 1.01 ** 12)
    same = tools.lump_vs_spread(safe, safe, 1200, 3, 12)          # allocation = monétaire : aucune différence
    assert same["gap"]["p95"] == pytest.approx(0, abs=1e-9)


def test_spreading_softens_a_fall_right_after_the_start():
    p = _monthly([-0.3] + [0.0] * 40)
    out = tools.lump_vs_spread(p, _monthly([0.0] * 41), 1000, 2, 12)
    assert out["best_for_spread"]["start"] == "2015-01-31" and out["best_for_spread"]["gap"] == pytest.approx(150)


def test_a_history_shorter_than_the_holding_period_is_refused():
    with pytest.raises(service.AnalysisError):
        tools.lump_vs_spread(_monthly([0.01] * 20), _monthly([0.0] * 20), 1000, 3, 12)


def _paths(matrix):
    m = np.asarray(matrix, dtype=float)
    return projection.Paths(m[0], m, np.zeros_like(m), 0.0, m.shape[1])


def _by_hand(returns, capital, rent, inflation):
    paid = 0
    for m, r in enumerate(returns):
        due = rent * (1 + inflation / 100) ** (m / 12)
        if due > capital + 1e-9:
            return 0.0, paid
        capital, paid = (capital - due) * (1 + r), paid + 1
    return capital, paid


def test_withdrawals_match_a_month_by_month_ledger():
    rng = np.random.default_rng(2)
    R = rng.normal(0.003, 0.03, (90, 120))
    out = tools.withdrawal(_paths(R), 100_000, 1_000, 2.0)
    hand = [_by_hand(r, 100_000, 1_000, 2.0) for r in R]
    assert out["ruin"] == pytest.approx(np.mean([paid < 120 for _c, paid in hand])) and 0 < out["ruin"] < 1
    assert out["final"]["p50"] == pytest.approx(np.median([c for c, _p in hand]), abs=1e-6)
    paid = sorted(p for _c, p in hand)
    assert out["lasts"]["p50"] == (None if paid[45] >= 120 else paid[45]) and out["lasts"]["p05"] == paid[4]
    assert len(out["fan"]["p50"]) == 121 and out["ruin_by_year"] == sorted(out["ruin_by_year"])


def test_the_sustainable_rent_empties_the_capital_exactly_at_the_end():
    R = np.random.default_rng(5).normal(0.002, 0.02, (1, 60))
    rent = tools.withdrawal(_paths(np.repeat(R, 3, axis=0)), 50_000, 0, 1.5)["rent"]["p50"]
    capital, paid = _by_hand(R[0], 50_000, rent * (1 - 1e-9), 1.5)
    assert paid == 60 and capital == pytest.approx(0, abs=0.01)
    flat = tools.withdrawal(_paths(np.zeros((3, 24))), 24_000, 1_000, 0.0)
    assert flat["rent"]["p05"] == pytest.approx(1_000) and flat["ruin"] == 0 and flat["lasts"]["p05"] is None


def test_the_same_returns_in_a_bad_order_exhaust_the_capital_first():
    good_first = [0.02] * 60 + [-0.01] * 60
    paths = [good_first] * 30 + [good_first[::-1]] * 30
    out = tools.withdrawal(_paths(paths), 100_000, 1_150, 0.0)
    seq = {g["group"]: g for g in out["sequence"]}
    assert seq["bad"]["ruin"] == 1 and seq["good"]["ruin"] == 0 and seq["good"]["rent"] > seq["bad"]["rent"]


# ---- outils du 26/12 repris dans la page (RP13 à RP17)
def _ctx(holdings=None, objective="min_vol", cap=1.0, euro=()):
    rng = np.random.default_rng(3)
    common = rng.normal(0.004, 0.03, 120)
    idx = pd.date_range("2015-01-31", periods=120, freq="ME")
    panel = pd.DataFrame({"a": common + rng.normal(0, 0.01, 120), "b": rng.normal(0.002, 0.012, 120), "c": common * 0.6 + rng.normal(0, 0.02, 120), "m": 0.001}, index=idx)
    params = service.Params(holdings=holdings or {}, euro_keys=tuple(euro))
    w = optimize.OPTIMIZERS[objective](panel, "m", cap)
    return tools.Context(panel, w, "m", 0.03, params, objective, cap)


def test_bands_surround_the_displayed_weights_and_keep_its_cap(monkeypatch):
    monkeypatch.setattr(tools, "BAND_DRAWS", 30)
    out = tools.run_bands(_ctx(cap=0.6))
    assert out["draws"] == 30 and out["months"] == 120
    for r in out["rows"]:
        assert 0 <= r["low"] <= r["high"] <= 0.6 + 1e-6 and r["low"] <= r["stable"] <= r["high"]
    assert max(r["weight"] for r in out["rows"]) == pytest.approx(out["rows"][0]["weight"]) and any(r["high"] - r["low"] > 0.02 for r in out["rows"])


def test_the_turnover_penalty_is_off_at_zero_and_keeps_more_of_what_is_held_when_on():
    assert tools.run_turnover(_ctx(), 0.01) == {"available": False}                                        # rien de saisi : rien à comparer
    ctx = _ctx({"a": 6000, "b": 2000, "c": 2000})
    off, on, strong = (tools.run_turnover(ctx, p) for p in (0.0, 0.002, 0.05))
    assert all(r["free"] == pytest.approx(r["penalised"], abs=1e-6) for r in off["rows"])
    assert off["plans"]["free"]["moved"] > on["plans"]["penalised"]["moved"] > strong["plans"]["penalised"]["moved"] - 1e-9
    assert on["plans"]["free"]["vol"] <= on["plans"]["penalised"]["vol"] + 1e-9 and off["total"] == 10_000


def test_a_contribution_is_split_without_any_sale():
    assert tools.run_contribution(_ctx(), 500)["available"] is False
    out = tools.run_contribution(_ctx({"a": 6000, "b": 2000, "zz": 50}), 1_500)
    assert sum(r["part"] for r in out["rows"]) == pytest.approx(1_500) and min(r["part"] for r in out["rows"]) >= 0
    assert out["gap_after"] < out["gap_before"] and out["total"] == 8_000


def test_asset_location_only_uses_the_returns_typed_by_the_user():
    ctx = _ctx()
    keys = [k for k, w in ctx.weights.items() if w > 0.0005]
    assert tools.run_location(ctx, 1e4, 10, {"pea": 1e5, "cto": 1e6, "av": 0}, {}) == {"available": False, "missing": keys}
    typed = {k: {"growth": 5.0, "income": 0.0, "pea": k == keys[0]} for k in keys}
    out = tools.run_location(ctx, 1e4, 10, {"pea": 1e5, "cto": 1e6, "av": 0}, typed)
    assert out["kinds"] == ["pea", "cto"] and out["net"] >= out["net_worst"] and out["rows"][0]["placed"][0] == pytest.approx(out["rows"][0]["amount"])
    assert all(r["placed"][0] == pytest.approx(0) for r in out["rows"][1:])                                # non éligibles : jamais dans le PEA
    with pytest.raises(service.AnalysisError):
        tools.run_location(ctx, 1e4, 10, {"pea": 100, "cto": 0, "av": 0}, typed)


def test_guard_rails_trade_ruin_for_cuts_on_the_same_paths():
    R = np.random.default_rng(4).normal(0.003, 0.035, (400, 300))
    out = tools.guarded(_paths(R), 100_000, 500, 2.0)
    fixed, guard = out["rows"]
    assert out["years"] == 25 and guard["ruin"] < fixed["ruin"] and guard["cut_paths"] > fixed["cut_paths"]
    flat = tools.guarded(_paths(np.zeros((3, 120))), 12_000, 50, 0.0)["rows"][0]                             # 10 ans à 600 € par an : rien ne baisse
    assert flat["ruin"] == 0 and flat["mean_spending"] == pytest.approx(50) and flat["final"] == pytest.approx(6_000)
    assert tools.guarded(_paths(R), 1_000, 200, 2.0) is None                                               # plus que le capital la première année
