"""AL6 (bandes de composition) et AL10 (pénalité de rotation) : solutions connues sur des cas simples. Données inventées."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.placements import oos_judge as J
from patrick.placements import turnover_penalty as tp
from patrick.placements.composition_bands import composition_bands


def _panel(seed=0, months=120, n=5):
    rng = np.random.default_rng(seed)
    f = rng.normal(0, 0.02, months)
    data = {f"f{i}": 0.003 + 0.001 * i + f * (0.3 + 0.25 * i) + rng.normal(0, 0.01, months) for i in range(n)}
    return pd.DataFrame({**data, "cash": 0.001}, index=pd.date_range("2005-01-31", periods=months, freq="ME"))


def test_bands_shrink_on_a_certain_choice_and_widen_on_a_coin_flip():
    rng = np.random.default_rng(6)
    idx = pd.date_range("2005-01-31", periods=120, freq="ME")
    sure = pd.DataFrame({"a": rng.normal(0, 0.002, 120), "b": rng.normal(0, 0.05, 120), "cash": 0.0}, index=idx)
    inverse = lambda tr, cash, held: (1 / tr.drop(columns=cash).var()).pipe(lambda v: v / v.sum())
    got = composition_bands(sure, "cash", inverse, draws=60)
    assert got.loc["a", "stable"] > 0.98 and got.loc["b", "stable"] < 0.02
    best = lambda tr, cash, held: pd.Series(1.0, index=[tr.drop(columns=cash).mean().idxmax()])          # parie sur le meilleur du passé
    flip = pd.DataFrame(rng.normal(0.005, 0.04, (120, 4)), columns=list("abcd"), index=idx).assign(cash=0.0)
    bands = composition_bands(flip, "cash", best, draws=100)
    assert bands["weight"].max() == 1 and bands["stable"].sum() < 0.5 and bands["mean"].sum() == pytest.approx(1)


def test_the_l1_penalty_creates_a_no_trade_zone():
    C = np.diag([0.04, 0.04])
    held = np.array([0.55, 0.45])
    # gradient de l'écart : γ·0,04·(0,55 - 0,45) = 0,02 ; pas d'échange tant que 2λ >= 0,02
    assert tp.penalised_weights(C, held, 0.0101) == pytest.approx(held, abs=1e-6)
    assert tp.penalised_weights(C, held, 0.0) == pytest.approx([0.5, 0.5], abs=1e-5)
    assert tp.penalised_weights(C, held, 0.005) == pytest.approx([0.525, 0.475], abs=1e-5)


def test_the_penalty_is_chosen_on_the_past_and_lowers_turnover():
    R = _panel(9, 300)
    full, picks = tp.tuned(R, "cash", window=60)
    cut, _ = tp.tuned(R.iloc[:200], "cash", window=60)
    assert all(np.allclose(full[t], cut[t]) for t in cut if t + 12 <= 200) and set(picks.values()) <= set(tp.GRID)
    plain = J.schedule(R, lambda tr, c, h: pd.Series(tp.penalised_weights(tr.drop(columns=c).cov().to_numpy() * 12, None, 0), index=tr.columns.drop(c)), "cash", 60)
    assert J.simulate(R, full, "cash", 60).turnover < J.simulate(R, plain, "cash", 60).turnover
