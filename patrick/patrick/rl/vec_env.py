"""Plusieurs épisodes d'entraînement avancés d'un seul coup (OP37). Le réseau décide pour `n_envs` épisodes en un appel au lieu d'un : c'est là
que passait le temps, bien plus que dans le calcul des récompenses.

Chaque épisode suit exactement la mécanique de `rl/env.TradingEnv` (testé barre par barre) ; seul l'ENTRAÎNEMENT diffère, puisque les données de
chaque mise à jour viennent de plusieurs moments de l'histoire. Un run avec `n_envs > 1` ne redonne donc pas les agents d'un run à 1 : réglage
désactivé par défaut (`RLSettings.n_envs = 1`), et sans effet sur l'évaluation, toujours séquentielle."""
from __future__ import annotations

import numpy as np
from stable_baselines3.common.vec_env import VecEnv

from patrick.rl.config import RLSettings
from patrick.rl.core import REWARD_CLIP, TradingCore
from patrick.rl.env import TradingEnv


class BatchTradingEnv(VecEnv):
    def __init__(self, core: TradingCore, settings: RLSettings, start: int, end: int, n_envs: int, seed: int):
        one = TradingEnv(core, settings, start=start, end=end)
        super().__init__(n_envs, one.observation_space, one.action_space)
        self.core, self.s, self.lo, self.hi = core, settings, int(start), int(end)
        self._rng = np.random.default_rng(seed)
        self.fee = np.full(core.n, core.fee) if core.fee_rows is None else core.fee_rows
        self.levels = np.asarray(settings.positions()) if settings.action_space == "discrete" else None
        zeros = np.zeros(n_envs)
        self.t, self.end = zeros.astype(int), zeros.astype(int)
        self.pos, self.a, self.b = zeros.copy(), zeros.copy(), zeros.copy()
        self._actions = None

    # -------------------------------------------------------------------------------------------------------- épisodes
    def _start(self, which: np.ndarray) -> None:
        span, length = self.hi - self.lo, int(self.s.episode_length)
        k = len(which)
        if length <= 0 or length >= span:
            self.t[which], self.end[which] = self.lo, self.hi
        else:
            begin = self.lo + (self._rng.integers(0, span - length + 1, k) if self.s.random_start else np.zeros(k, dtype=int))
            self.t[which], self.end[which] = begin, begin + length
        self.pos[which] = self.a[which] = self.b[which] = 0.0

    def _observe(self) -> np.ndarray:
        lb = int(self.s.obs_lookback)
        t = np.minimum(self.t, self.core.n - 1)
        rows = np.clip(t[:, None] + np.arange(1 - lb, 1), 0, None)
        out = self.core.features[rows].reshape(self.num_envs, -1)
        if self.s.include_position:
            out = np.concatenate([out, (self.pos / self.s.max_leverage)[:, None]], axis=1)
        return out.astype(np.float32, copy=False)

    def reset(self) -> np.ndarray:
        self._start(np.arange(self.num_envs))
        return self._observe()

    # ------------------------------------------------------------------------------------------------------------- pas
    def _targets(self, actions: np.ndarray) -> np.ndarray:
        if self.levels is not None:
            return self.levels[np.asarray(actions).reshape(-1).astype(int)]
        a = np.clip(np.asarray(actions, dtype=np.float64).reshape(self.num_envs), -1.0, 1.0)
        return a * self.s.max_leverage if self.s.allow_short else (a + 1.0) / 2.0 * self.s.max_leverage

    def _reward(self, net: np.ndarray, asset: np.ndarray, on: np.ndarray) -> np.ndarray:
        s, scaled = self.s, net * self.core.scale
        if s.reward == "dsr":
            a, b = self.a[on], self.b[on]
            da, db = scaled - a, scaled * scaled - b
            var = b - a * a
            safe = np.where(var > 1e-8, var, 1.0)
            out = np.where(var > 1e-8, (b * da - 0.5 * a * db) / safe ** 1.5, 0.0)
            self.a[on], self.b[on] = a + s.dsr_eta * da, b + s.dsr_eta * db
            return out
        penalty = s.risk_aversion * scaled * scaled
        if s.reward == "excess":
            return (np.log1p(np.maximum(net, -0.999)) - np.log1p(np.maximum(asset, -0.999))) * self.core.scale - penalty
        if s.reward == "log":
            return np.log1p(np.maximum(net, -0.999)) * self.core.scale - penalty
        return scaled - penalty

    def step_async(self, actions: np.ndarray) -> None:
        self._actions = actions

    def step_wait(self):
        lev = float(self.s.max_leverage)
        target = np.clip(self._targets(self._actions), -lev if self.s.allow_short else 0.0, lev)
        rewards = np.zeros(self.num_envs)
        ruined = np.zeros(self.num_envs, dtype=bool)
        done = np.zeros(self.num_envs, dtype=bool)
        for _ in range(max(1, int(self.s.rebalance_every))):
            on = np.flatnonzero(~done)
            if not len(on):
                break
            t, asset = self.t[on], self.core.fwd_ret[self.t[on]]
            net = target[on] * asset - np.abs(target[on] - self.pos[on]) * self.fee[t]
            lost = net <= -1.0
            net = np.maximum(net, -1.0)
            rewards[on] += np.clip(self._reward(net, asset, on), -REWARD_CLIP, REWARD_CLIP)
            self.pos[on] = target[on]
            self.t[on] += 1
            ruined[on] = lost
            done[on] = lost | (self.t[on] >= self.end[on])
        obs = self._observe()
        infos: list[dict] = [{} for _ in range(self.num_envs)]
        over = np.flatnonzero(done)
        if len(over):
            for i in over:
                infos[i] = {"terminal_observation": obs[i].copy(), "TimeLimit.truncated": bool(not ruined[i])}
            self._start(over)
            obs = self._observe()
        return obs, rewards.astype(np.float32), done, infos

    # ------------------------------------------------------------------------------- méthodes demandées par Stable-Baselines3
    def close(self) -> None:
        return None

    def get_attr(self, attr_name, indices=None):
        return [getattr(self, attr_name, None)] * len(list(self._get_indices(indices)))

    def set_attr(self, attr_name, value, indices=None) -> None:
        raise NotImplementedError("épisodes calculés ensemble : pas de réglage par épisode")

    def env_method(self, method_name, *method_args, indices=None, **method_kwargs):
        raise NotImplementedError("épisodes calculés ensemble : pas d'appel par épisode")

    def env_is_wrapped(self, wrapper_class, indices=None) -> list[bool]:
        return [False] * len(list(self._get_indices(indices)))
