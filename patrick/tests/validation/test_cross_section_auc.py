"""Note entre actifs (`validation/cross_section.py`) : une AUC par jour, comparée par blocs de jours."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.validation import cross_section as cs


def _panel(rng, days=60, assets=120, skill=0.0, market=0.0):
    day = np.repeat(np.arange(days), assets)
    drift = np.repeat(rng.normal(scale=market, size=days), assets) if market else 0.0
    move = rng.normal(size=days * assets) + drift
    return pd.DataFrame({"day": day, "up": (move > 0).astype(float), "good": skill * move + rng.normal(size=len(day)), "noise": rng.normal(size=len(day))})


def test_daily_auc_matches_a_hand_count_with_ties():
    auc = cs.daily_auc(["a"] * 4, [0.1, 0.5, 0.5, 0.9], [0, 1, 0, 1], min_assets=4, min_side=1)
    assert auc["a"] == pytest.approx((1 + 0.5 + 1 + 1) / 4)            # 4 couples hausse / baisse, dont une égalité


def test_a_day_with_too_few_assets_or_one_side_is_left_out():
    day = ["a"] * 4 + ["b"] * 4 + ["c"] * 2
    up = [0, 1, 0, 1, 1, 1, 1, 1, 0, 1]
    assert list(cs.daily_auc(day, np.arange(10.0), up, min_assets=4, min_side=1).index) == ["a"]


def test_a_market_wide_move_is_not_skill_and_a_better_score_wins():
    d = _panel(np.random.default_rng(0), skill=0.4, market=1.0)
    d["date_level"] = d["day"].astype(float)                            # même note pour tous les actifs d'un jour : ne classe rien
    res = cs.compare(d, 5, ["noise", "good", "date_level"], "noise")
    assert res["n_days"] > 40 and abs(res["auc"]["noise"] - 0.5) < 0.02 and res["auc"]["date_level"] == pytest.approx(0.5)
    gain = res["gain"]["good"]
    assert gain["diff"] > 0.05 and 0 < gain["interval"][0] < gain["diff"] < gain["interval"][1] and "noise" not in res["gain"]


def test_no_interval_below_six_blocks_and_nothing_without_a_usable_day():
    d = _panel(np.random.default_rng(1), days=25)
    assert cs.compare(d, 5, ["noise", "good"], "noise")["gain"]["good"]["interval"] is None
    assert cs.compare(d.head(50), 5, ["noise", "good"], "noise") is None
