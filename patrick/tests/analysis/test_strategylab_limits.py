"""CO13 : la limite de temps et l'arrêt demandé interrompent vraiment le calcul (le fil se termine, rien n'est enregistré)."""
from __future__ import annotations

import threading
import time

import numpy as np
import pandas as pd
import pytest

from patrick.strategylab import data, indicators, jobs, limits, service


@pytest.fixture(autouse=True)
def _own_runs(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_DATA_ROOT", str(tmp_path))
    monkeypatch.setenv("PATRICK_STORE_ROOT", str(tmp_path / "store"))


def _prices(seed=1, start="2004-01-01", end="2020-12-31") -> pd.DataFrame:
    idx = pd.bdate_range(start, end)
    close = 100 * np.exp(np.cumsum(np.random.default_rng(seed).normal(0.0003, 0.01, len(idx))))
    return pd.DataFrame({"open": close, "high": close, "low": close, "close": close, "volume": 1e6}, index=idx)


def _study(progress):
    book = data.PriceBook({"A": _prices()}, allow_yahoo=False)
    grid = {"x": {"param": "fast", "min": 5, "max": 100, "steps": 12}, "y": {"param": "slow", "min": 120, "max": 400, "steps": 12}}
    return service.run({"symbols": ["A"], "template": "sma_cross", "start": "2005-01-01", "end": "2020-12-31", "allow_yahoo": False, "robustness": {"grid": grid}}, book, progress)


def _wait(job, seconds=20.0):
    end = time.time() + seconds
    while job.status == "running" and time.time() < end:
        time.sleep(0.02)
    for t in threading.enumerate():
        if t.name == f"strategylab-{job.id}":
            t.join(2)
            assert not t.is_alive(), "le fil travaille encore"
    return job


def test_a_study_over_its_time_limit_stops_and_saves_nothing(monkeypatch):
    monkeypatch.setattr(jobs, "TIME_LIMIT_S", 1.0)
    began = time.time()
    job = _wait(jobs.start(_study))
    assert job.status == "error" and "limite" in job.error and time.time() - began < 15
    assert jobs.list_runs() == []


def test_the_user_can_stop_a_study_and_start_another():
    job = jobs.start(_study)
    while job.fraction < 0.5 and job.status == "running":
        time.sleep(0.01)
    assert jobs.cancel(job.id) is True
    assert _wait(job).status == "error" and "arrêtée" in job.error
    following = jobs.start(lambda progress: (_ for _ in ()).throw(service.StudyError("suivante")))
    assert following.id != job.id and _wait(following).error == "suivante"
    assert jobs.cancel(job.id) is False and jobs.cancel("inconnue") is False


def test_a_single_backtest_stops_before_its_end():
    book = data.PriceBook({"A": _prices()}, allow_yahoo=False)
    m, _, _ = data.build_market(["A"], [], book)
    s = service.normalise({"symbols": ["A"], "start": "2005-01-01", "end": "2020-12-31"})
    strat, _ = service.compile_strategy(s)
    indicators.compute(m, {"ind": "sma", "n": 50})
    with limits.guard(deadline=time.monotonic() - 1), pytest.raises(limits.StudyStopped):
        service.run_once(m, s, strat, service.costs_of(s))
    assert service.run_once(m, s, strat, service.costs_of(s)).daily["equity"].iloc[-1] > 0      # hors étude surveillée : aucune limite


def test_an_impossible_setting_is_not_confused_with_a_stopped_study():
    assert not issubclass(limits.StudyStopped, ValueError)
