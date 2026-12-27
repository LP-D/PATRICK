"""Registre des réglages essayés d'une étude à l'autre (`strategylab/trials.py`)."""
from __future__ import annotations

import math

import pytest
from test_strategylab_robustness_plus import _book, _ohlc, _spec

from patrick.strategylab import service, trials


def _run(**kw):
    return service.run(_spec(robustness={"random": False, "bootstrap": False, **kw.pop("robustness", {})}, **kw), _book(AAA=_ohlc(1), BBB=_ohlc(2), CCC=_ohlc(3)),
                       register=trials.add)["robustness"]["dsr"]


def test_ten_studies_of_one_setting_count_like_a_grid_of_ten():
    """Le même choix parmi les mêmes réglages : dix études séparées ou une grille donnent le même Sharpe déflaté."""
    fasts = [10, 20, 30, 40]
    assert _run(params={"fast": fasts[0], "slow": 160}) is None                               # premier essai : rien à déflater
    for fast in fasts[1:]:
        last = _run(params={"fast": fast, "slow": 160})
    assert (last["trials"], last["earlier"]) == (4, 3)
    trials.path().unlink()
    grid = _run(params={"fast": 40, "slow": 160}, robustness={"grid": {"x": {"param": "fast", "min": 10, "max": 40, "steps": 4}}})
    assert (grid["trials"], grid["earlier"]) == (4, 0)
    assert last["dsr"] == pytest.approx(grid["dsr"]) and last["sr0_annual"] == pytest.approx(grid["sr0_annual"])


def test_the_same_setting_counts_once_whatever_its_name_or_its_end():
    _run()
    assert _run(name="Autre nom", end="2015-06-30", capital=50_000) is None
    assert _run(costs={"commission": 0.0})["trials"] == 2                                     # changer les frais, c'est un autre essai


def test_only_studies_on_the_same_ground_are_counted():
    _run()
    assert _run(symbols=["CCC"]) is None                                                      # aucun titre commun
    assert _run(symbols=["AAA"])["earlier"] == 1                                              # un titre sur deux


def test_a_study_stopped_after_its_first_results_still_counts():
    def stop(_result):
        raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        service.run(_spec(robustness={"random": False, "bootstrap": False}), _book(), partial=stop, register=trials.add)
    assert _run(params={"fast": 20, "slow": 160})["earlier"] == 1


def test_a_flat_strategy_and_a_broken_line_are_ignored():
    assert trials.add(["AAA"], {"a": math.nan, "b": 0.05}) == {"b": 0.05}
    with trials.path().open("a", encoding="utf-8") as f:
        f.write('{"key": "c", "sha\n')
    assert trials.add(["AAA"], {"d": 0.02}) == {"b": 0.05, "d": 0.02}


def test_without_a_register_nothing_is_written():
    service.run(_spec(robustness={"random": False, "bootstrap": False}), _book())
    assert not trials.path().exists()
