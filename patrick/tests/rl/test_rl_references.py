"""IM37 : volatilité cible et hasard, imposés à chaque run RL."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from test_rl_walkforward import _cfg, _data, _run

from patrick.rl import references as refs
from patrick.rl.config import RLSettings

S = RLSettings(rebalance_every=1)


def _price(vols, seed=0):
    rng = np.random.default_rng(seed)
    return pd.Series(100 * np.cumprod(1 + rng.normal(0, 1, len(vols)) * vols))


def test_the_vol_target_cuts_the_position_when_the_market_shakes_and_reads_no_future():
    vols = np.r_[np.full(300, 0.01), np.full(100, 0.04)]
    price = _price(vols)
    rows = np.arange(400)
    pos = refs.vol_target_positions(price, rows, S)
    assert pos[150:300].mean() > 0.85 and pos[330:].mean() < 0.4 and pos.min() >= 0 and pos.max() <= 1 and (pos[:70] == 0).all()
    changed = price.copy()
    changed.iloc[250:] *= 3
    np.testing.assert_array_equal(refs.vol_target_positions(changed, rows, S)[:250], pos[:250])


def test_the_vol_target_decides_at_the_pace_of_the_agent():
    pos = refs.vol_target_positions(_price(np.full(400, 0.01)), np.arange(100, 400), RLSettings(rebalance_every=5))
    assert all(np.ptp(pos[i:i + 5]) == 0 for i in range(0, 300, 5))


def test_random_timing_spots_skill_and_grants_none_to_chance():
    rng = np.random.default_rng(3)
    ret, fee = rng.normal(0, 0.01, 1000), np.full(1000, 7e-4)
    blocks = np.repeat(rng.integers(0, 2, 100), 10).astype(float)

    def run(pos):
        net = pos * ret - np.abs(np.diff(pos, prepend=0.0)) * fee
        return refs.random_timing(pos, ret, fee, float(net.mean() / net.std(ddof=1) * np.sqrt(252)))
    skilled = np.repeat((ret.reshape(-1, 10).sum(axis=1) > 0).astype(float), 10)
    assert run(skilled)["p_one_sided"] < 0.01
    assert run(blocks)["q05"] < run(blocks)["median"] < run(blocks)["q95"]
    assert run(np.ones(1000)) is None


def test_chance_reaches_five_percent_about_one_time_in_twenty():
    rng, low = np.random.default_rng(0), 0
    for i in range(200):
        ret, pos = rng.normal(0, 0.01, 400), np.repeat(rng.integers(0, 2, 40), 10).astype(float)
        net = pos * ret
        low += refs.random_timing(pos, ret, np.zeros(400), float(net.mean() / net.std(ddof=1) * np.sqrt(252)), 99, i)["p_one_sided"] <= 0.05
    assert 2 <= low <= 20


def test_every_run_carries_both_references():
    turn = iter(np.tile(np.r_[np.ones(7), np.zeros(5)], 500))
    out = _run(_data(), _cfg(), positions=lambda obs: next(turn))
    assert out["baselines"]["vol_target"]["n"] == out["strategy"]["n"] and out["baselines"]["vol_target"]["cost_drag"] > 0
    assert out["stats"]["vs_vol_target"]["n"] == out["strategy"]["n"]
    assert out["stats"]["vs_random"]["sharpe"] == pytest.approx(out["strategy"]["sharpe"], abs=1e-9)
    assert _run(_data(), _cfg(), positions=1.0)["stats"]["vs_random"] is None
