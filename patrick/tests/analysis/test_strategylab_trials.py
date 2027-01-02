"""Registre des réglages essayés d'une étude à l'autre (`strategylab/trials.py`)."""
from __future__ import annotations

import json
import math
import subprocess
import sys

import pytest
from lock_support import Holder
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


def test_a_line_cut_by_a_crash_does_not_swallow_the_next_one():
    """Arrêt brutal en pleine écriture : la dernière ligne n'a pas de fin. L'ajout suivant commence sur sa propre ligne."""
    trials.add(["AAA"], {"a": 0.01})
    cut = trials.path().read_bytes() + b'{"key": "c", "sha'
    trials.path().write_bytes(cut)
    trials.add(["AAA"], {"d": 0.02})
    assert trials.add(["AAA"], {}) == {"a": 0.01, "d": 0.02}
    assert trials.path().read_bytes().startswith(cut)                                         # rien de déjà écrit n'est touché


def test_the_register_waits_for_another_process(monkeypatch):
    trials.add(["AAA"], {"a": 0.01})
    monkeypatch.setattr(trials, "LOCK_TIMEOUT_S", 0.0)
    with Holder(trials.lock_path()), pytest.raises(TimeoutError):
        trials.add(["AAA"], {"b": 0.02})
    assert trials.add(["AAA"], {"b": 0.02}) == {"a": 0.01, "b": 0.02}


WRITER = """
import sys
from patrick.strategylab import trials
for i in range(40):
    trials.add([f"T{k}" for k in range(300)], {f"{sys.argv[1]}{i}": 0.01 + i / 1000})
"""


def test_two_processes_writing_together_lose_nothing():
    procs = [subprocess.Popen([sys.executable, "-c", WRITER, name]) for name in "ab"]
    assert [p.wait(timeout=120) for p in procs] == [0, 0]
    lines = trials.path().read_text(encoding="utf-8").splitlines()
    assert sorted(json.loads(x)["key"] for x in lines) == sorted(f"{n}{i}" for n in "ab" for i in range(40))


def test_without_a_register_nothing_is_written():
    service.run(_spec(robustness={"random": False, "bootstrap": False}), _book())
    assert not trials.path().exists()


def test_the_haircut_sharpe_uses_the_same_trials_as_the_deflated_one():
    """VF14 : t du Sharpe -> p -> p x nombre d'essais -> Sharpe, à côté du Sharpe déflaté qui ne bouge pas."""
    import numpy as np
    from scipy import stats

    from patrick.strategylab import robustness

    r = np.random.default_rng(0).normal(0.0012, 0.01, 1000)
    out = robustness.deflated(r, np.linspace(-0.02, 0.05, 20))
    sr = r.mean() / r.std(ddof=1)
    p = min(1.0, 20 * 2 * stats.t.sf(sr * np.sqrt(1000), 999))
    assert out["trials"] == 20 and out["haircut"]["p_adjusted"] == pytest.approx(p)
    assert out["haircut"]["sharpe_annual"] == pytest.approx(sr * np.sqrt(252))
    assert 0 <= out["haircut"]["adjusted_annual"] < out["haircut"]["sharpe_annual"]
