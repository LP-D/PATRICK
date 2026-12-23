"""IM36 : le journal d'un run RL se rejoue exactement, sans modèle ni variables."""
from __future__ import annotations

import io

import numpy as np
import pandas as pd
import pytest
from test_rl_walkforward import _cfg, _data, _run, _spiky

from patrick.rl import journal as rlj


def _policy(seed):
    rng = np.random.default_rng(seed)
    return lambda obs: float(rng.choice([0.0, 0.5, 1.0]))


@pytest.mark.parametrize("rl", [{}, {"reward": "dsr"}, {"reward": "excess", "risk_aversion": 0.2, "rebalance_every": 5, "n_seeds": 2}])
def test_the_journal_replays_to_the_same_rewards_after_a_round_trip_through_csv(rl):
    cfg = _cfg(**rl)
    out = _run(_data(), cfg, positions=_policy(1))
    text = out["journal"].to_csv(index=False)
    saved = pd.read_csv(io.StringIO(text), parse_dates=["date"])
    again = rlj.replay(saved, cfg.rl)
    np.testing.assert_allclose(again.to_numpy(), saved[rlj.OUTCOMES].to_numpy(), atol=1e-12)
    assert set(saved["actor"]) == {"strategy", "agent", *(f"seed{i + 1}" for i in range(cfg.rl.n_seeds))}
    assert saved["reward"].abs().sum() > 0


def test_the_strategy_rows_are_the_published_curve_and_decisions_follow_the_pace():
    out = _run(_data(), _cfg(rebalance_every=5), positions=_policy(2))
    mine = out["journal"][out["journal"]["actor"] == "strategy"]
    np.testing.assert_array_equal(mine["net_return"], out["oos"]["net"])
    np.testing.assert_array_equal(mine["position"], out["oos"]["position"])
    for _, g in mine.groupby("fold"):
        assert g["decision"].tolist() == [int(i % 5 == 0) for i in range(len(g))]


def test_a_tampered_line_no_longer_replays():
    cfg = _cfg()
    log = _run(_data(), cfg, positions=_policy(3))["journal"]
    log.loc[10, "target"] = 1.0 - log.loc[10, "target"] + 0.25
    assert not np.allclose(rlj.replay(log, cfg.rl).to_numpy(), log[rlj.OUTCOMES].to_numpy())


def test_a_ruined_account_replays_too():
    cfg = _cfg(allow_short=True, n_folds=1)
    out = _run(_spiky({900: 1.5}), cfg, positions=-1.0)
    assert out["strategy"]["ruined"]
    np.testing.assert_allclose(rlj.replay(out["journal"], cfg.rl).to_numpy(), out["journal"][rlj.OUTCOMES].to_numpy(), atol=1e-12)
