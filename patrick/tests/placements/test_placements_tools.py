"""Versement unique ou étalé (IM34), phase de retrait (IM35), réglage de l'épargne (RA31) ; données inventées."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.placements import projection, service, tools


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
