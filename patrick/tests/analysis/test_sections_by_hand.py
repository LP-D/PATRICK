"""Performance et robustesse d'un run sur des cas assez petits pour être calculés à la main (`analysis/sec_perf.py`, `sec_robust.py`)."""
from __future__ import annotations

import math
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from patrick.analysis import sec_perf, sec_robust
from patrick.analysis import stats_core as sc

DAYS = pd.bdate_range("2026-01-05", periods=6)
DAILY = [np.nan, 0.10, -0.05, 0.02, 0.01, -0.03]


def _frame(h: int) -> SimpleNamespace:
    return SimpleNamespace(levels=pd.Series(100.0, index=DAYS), daily=pd.Series(DAILY, index=DAYS), horizon=h)


def _signals(*ups: bool) -> pd.DataFrame:
    return pd.DataFrame({"ts": DAYS[:len(ups)], "up": list(ups)})


# ------------------------------------------------------------------------------------------------------------ stratégies
def test_one_day_positions_earn_the_next_bar():
    s = sec_perf.build_strategies(_frame(1), _signals(True, False, True))           # signaux du 1er, 2e et 3e jour
    assert s["dates"].tolist() == DAYS[:4].tolist()                                 # jusqu'à une barre après le dernier signal
    np.testing.assert_allclose(s["long_short"]["exposure"], [0, 1, -1, 1])
    np.testing.assert_allclose(s["long_short"]["gross"], [0, 0.10, 0.05, 0.02])     # -1 x -5 % = +5 %
    np.testing.assert_allclose(s["long_short"]["turn"], [0, 1, 2, 2])               # passer de +1 à -1, c'est vendre deux fois
    np.testing.assert_allclose(s["long_flat"]["gross"], [0, 0.10, 0.0, 0.02])
    np.testing.assert_allclose(s["long_flat"]["turn"], [0, 1, 1, 1])
    np.testing.assert_allclose(s["buy_hold"]["gross"], [0, 0.10, -0.05, 0.02])


def test_at_two_days_the_book_holds_two_halves():
    s = sec_perf.build_strategies(_frame(2), _signals(True, False))
    np.testing.assert_allclose(s["long_short"]["exposure"], [0, 0.5, 0.0, -1.0])
    np.testing.assert_allclose(s["long_short"]["gross"], [0, 0.05, 0.0, -0.02])
    np.testing.assert_allclose(s["long_short"]["turn"], [0, 0.5, 0.5, 1.0])


def test_costs_are_paid_on_what_is_traded():
    s = sec_perf.build_strategies(_frame(1), _signals(True, False, True))
    np.testing.assert_allclose(sec_perf._net(s["long_short"], 10.0), [0, 0.099, 0.048, 0.018])      # 0,1 % par unité échangée


def test_without_levels_or_signals_there_is_no_strategy():
    assert sec_perf.build_strategies(SimpleNamespace(levels=None, daily=None, horizon=1), _signals(True)) is None
    assert sec_perf.build_strategies(_frame(1), _signals()) is None
    late = pd.DataFrame({"ts": [pd.Timestamp("2030-01-01")], "up": [True]})
    assert sec_perf.build_strategies(_frame(1), late) is None                                       # date hors des cours


def test_performance_summary_of_three_days():
    out = sc.performance_summary([0.10, -0.10, 0.05])
    assert out["total"] == pytest.approx(1.1 * 0.9 * 1.05 - 1) and out["max_dd"] == pytest.approx(-0.10)
    assert out["win_rate"] == pytest.approx(2 / 3)
    sd = math.sqrt(((0.10 - 0.05 / 3) ** 2 + (-0.10 - 0.05 / 3) ** 2 + (0.05 - 0.05 / 3) ** 2) / 2)
    assert out["vol"] == pytest.approx(sd * math.sqrt(252)) and out["sharpe"] == pytest.approx(0.05 / 3 / sd * math.sqrt(252))


# --------------------------------------------------------------------------------------------------------------- erreurs
def test_group_table_counts_one_group_and_drops_the_small_one():
    d = pd.DataFrame({"g": ["a"] * 5 + ["b"] * 4, "ut": [1, 1, 1, 0, 0, 1, 1, 1, 1], "up": [True, True, False, False, True] + [True] * 4,
                      "ret": [0.02, 0.04, 0.01, -0.03, -0.06, 0, 0, 0, 0]})
    (row,) = sec_perf._group_table(d, "g")                                          # « b » n'a que 4 lignes
    assert (row["key"], row["n"], row["acc"], row["base"]) == ("a", 5, pytest.approx(0.6), pytest.approx(0.6))
    assert row["edge"] == pytest.approx(0) and row["share_pred_up"] == pytest.approx(0.6)
    assert row["ret_if_up"] == pytest.approx(0.0) and row["ret_if_down"] == pytest.approx(-0.01)


# ------------------------------------------------------------------------------------------------------------ robustesse
def test_chance_accuracy_of_an_unrelated_signal():
    assert sec_robust._chance_acc(0.6, 0.5) == pytest.approx(0.5)
    assert sec_robust._chance_acc(0.6, 1.0) == pytest.approx(0.6)                   # toujours « hausse » : la fréquence des hausses
    assert sec_robust._chance_acc(0.6, 0.75) == pytest.approx(0.75 * 0.6 + 0.25 * 0.4)


def test_block_p_value_counts_independent_blocks_only():
    assert sec_robust._block_p(3, 4, 0.5, 1) == pytest.approx(5 / 16)               # P(3 ou 4 succès sur 4)
    assert sec_robust._block_p(30, 40, 0.5, 10) == pytest.approx(5 / 16)            # 40 lignes à 10 jours : 4 blocs, même part
    assert sec_robust._block_p(0, 0, 0.5, 1) is None


def test_one_sample_on_a_signal_that_is_always_right():
    ut = np.tile([1.0, 1.0, 0.0], 20)
    d = pd.DataFrame({"ut": ut, "up": ut >= 0.5, "p_up": np.where(ut >= 0.5, 0.7, 0.3)})
    out = sec_robust._one_sample(d, 1, 1, 50, 50, seed=0)
    assert (out["n"], out["acc"], out["majority"]) == (60, 1.0, pytest.approx(2 / 3))
    assert out["chance"] == pytest.approx(5 / 9) and out["binom_p_naive"] == pytest.approx((2 / 3) ** 60)
    assert out["boot_acc"]["lo"] == out["boot_acc"]["hi"] == 1.0 and out["boot_auc"]["point"] == 1.0
    assert out["perm_acc"]["p_value"] == pytest.approx(1 / 51)                      # aucun des 50 mélanges ne fait aussi bien
