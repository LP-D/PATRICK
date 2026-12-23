"""OP37, QT44, QT45 : épisodes avancés ensemble, comparaison de récompenses, entraînement sur blocs remélangés. Rien d'actif par défaut."""
from __future__ import annotations

import importlib.util

import numpy as np
import pytest
from test_rl_walkforward import _cfg, _data, _run

from patrick.config import defaults as D
from patrick.rl import data as rl_data
from patrick.rl import experiments as ex
from patrick.rl.config import _ENGINE1_KEYS, RLSettings
from patrick.rl.core import TradingCore

HAS_RL = all(importlib.util.find_spec(m) for m in ("torch", "gymnasium", "stable_baselines3"))
needs_rl = pytest.mark.skipif(not HAS_RL, reason="extra optionnel rl non installé")


def test_the_trial_settings_are_off_and_do_not_change_how_an_old_config_is_read():
    s = RLSettings()
    assert (s.n_envs, s.train_scenarios) == (1, "history") and not {"n_envs", "train_scenarios", "scenario_block", "scenario_paths"} & set(D.DEFAULT_RL)
    old = {k: D.RL_LEGACY_SETTINGS.get(k, D.DEFAULT_RL[k]) for k in _ENGINE1_KEYS}
    assert RLSettings.model_validate(old).engine_version == 1
    with pytest.raises(ValueError, match="PPO ou A2C"):
        RLSettings(n_envs=4, algo="DQN", action_space="discrete")


@needs_rl
@pytest.mark.parametrize("rl", [{"reward": "excess", "rebalance_every": 5}, {"reward": "dsr", "rebalance_every": 1, "obs_lookback": 3},
                                {"reward": "log", "risk_aversion": 0.3, "allow_short": True, "max_leverage": 2.0},
                                {"reward": "pnl", "action_space": "continuous", "episode_length": 0}])
def test_each_episode_of_the_batch_moves_exactly_like_a_single_one(rl):
    from patrick.rl.env import TradingEnv
    from patrick.rl.vec_env import BatchTradingEnv

    rng = np.random.default_rng(0)
    ret = rng.normal(0, 0.01, 400)
    ret[[90, 210]] = 1.4, -0.7                        # de quoi ruiner une position vendeuse ou à levier
    s = RLSettings(**{"random_start": False, "episode_length": 63, **rl})
    core = TradingCore(rng.normal(size=(400, 3)), ret, s, 100.0, fee_mult=2.0)
    batch = BatchTradingEnv(core, s, 0, 400, 4, seed=0)
    singles = [TradingEnv(TradingCore(core.features, ret, s, 100.0, fee_mult=2.0), s, 0, 400) for _ in range(4)]
    seen = batch.reset()
    np.testing.assert_array_equal(seen, [e.reset()[0] for e in singles])
    ended = 0
    for _ in range(150):
        actions = np.array([e.action_space.sample() for e in singles])
        obs, rewards, dones, infos = batch.step(actions)
        for i, env in enumerate(singles):
            o, r, terminated, truncated, _ = env.step(actions[i])
            assert rewards[i] == pytest.approx(r, rel=1e-5, abs=1e-5) and dones[i] == (terminated or truncated)
            if dones[i]:
                ended += 1
                np.testing.assert_allclose(infos[i]["terminal_observation"], o, atol=1e-6)
                assert infos[i]["TimeLimit.truncated"] == truncated
                o = env.reset()[0]
            np.testing.assert_allclose(obs[i], o, atol=1e-6)
    assert ended >= 4


@needs_rl
def test_training_in_batches_works_end_to_end():
    from patrick.rl import agents
    s = RLSettings(n_envs=8, n_steps=128, batch_size=64, total_timesteps=1000, n_epochs=2, policy_units=16, policy_layers=1)
    rng = np.random.default_rng(1)
    model = agents.train_agent(TradingCore(rng.normal(size=(600, 3)), rng.normal(0, 0.01, 600), s, 100.0), s, 0, 0, 600)
    assert model.num_timesteps == 1024 and agents.policy_from_model(model, s)(np.zeros(4, dtype=np.float32)) in s.positions()


def test_block_scenarios_keep_the_order_inside_blocks_and_cover_the_history():
    idx = rl_data.block_scenarios(500, 20, 4, seed=3)
    assert len(idx) == 2000 and idx.min() >= 0 and idx.max() < 500 and len(np.unique(idx)) > 450
    joins = int((np.diff(idx) % 500 != 1).sum())
    assert 60 < joins < 145                           # environ 2000 / 20 = 100 blocs
    np.testing.assert_array_equal(idx, rl_data.block_scenarios(500, 20, 4, seed=3))


def test_scenarios_are_built_from_the_learned_rows_only_and_the_judgement_does_not_move():
    data, spy, plain = _data(), [], []
    base = {"val_frac": 0.2, "gate": False}

    def go(log, **rl):
        def train(core, settings, seed, start, end, on_progress, validate=None):
            log.append((core, end))
            return object()
        from patrick.rl import walkforward as wf
        return wf.run_walkforward(data, _cfg(**base, **rl), train, lambda m, s: lambda obs: 1.0, lambda ps: ps[0], progress=lambda line: None)
    a, b = go(plain), go(spy, train_scenarios="blocks", scenario_paths=3)
    assert a["strategy"] == b["strategy"] and a["folds"] == b["folds"]
    for (core, end), (ref, n_fit) in zip(spy, plain, strict=True):
        assert end == 3 * n_fit == core.n
        pairs = {(float(r), *map(float, x)) for r, x in zip(ref.fwd_ret, ref.features, strict=True)}
        assert {(float(r), *map(float, x)) for r, x in zip(core.fwd_ret, core.features, strict=True)} <= pairs


class _Fake:
    """Agent factice : investi avec la récompense `dsr` ou sur blocs, à moitié sinon."""

    @staticmethod
    def train_agent(core, settings, *a, **k):
        return settings

    @staticmethod
    def policy_from_model(model, settings):
        full = settings.reward == "dsr" or settings.train_scenarios == "blocks"
        return lambda obs: 1.0 if full else 0.5

    @staticmethod
    def ensemble_policy(policies):
        return policies[0]


@pytest.mark.parametrize("kind", sorted(ex.VARIANTS))
def test_a_comparison_changes_one_setting_and_counts_every_variant(kind):
    config = ex.config_for("^GSPC", {"n_folds": 2, "n_seeds": 1, "bootstrap_samples": 200, "min_train_frac": 0.6})
    out = ex.compare(_data(), config, ex.VARIANTS[kind], _Fake, prior_trials=3)
    first, second = ex.VARIANTS[kind]
    assert out["n_trials"] == 5 and out["variants"][first]["exposure"] == 0.5 and out["variants"][second]["exposure"] == 1.0
    assert out["gaps"][second]["diff"] == pytest.approx(out["variants"][second]["sharpe"] - out["variants"][first]["sharpe"], abs=1e-3)


def test_the_plain_run_is_unchanged_by_the_new_options():
    seen = []
    _run(_data(), _cfg(), spy=seen)
    assert all(x["core"].n == x["end"] for x in seen)
