"""CO14 : une stratégie dont un indicateur n'est jamais calculable sur l'historique chargé est refusée, au lieu de rester en liquidités en silence."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.strategylab import data, indicators, service


def _px(n: int, seed=1, start="2015-01-01") -> pd.DataFrame:
    idx = pd.bdate_range(start, periods=n)
    close = 100 * np.exp(np.cumsum(np.random.default_rng(seed).normal(0.0003, 0.01, n)))
    return pd.DataFrame({"open": close, "high": close * 1.01, "low": close * 0.99, "close": close, "volume": np.arange(1.0, n + 1)}, index=idx)


def _run(frames, **spec):
    spec = {"symbols": ["A"], "start": "2015-01-01", "end": "2030-01-01", "allow_yahoo": False, "robustness": {"random": False, "bootstrap": False}, **spec}
    return service.run(spec, data.PriceBook(frames, allow_yahoo=False))


@pytest.mark.parametrize("op", [{"ind": k, **v["params"]} for k, v in indicators.INDICATORS.items() if k not in ("event", "drawdown")]
                         + [{"ind": "sma", "n": 30, "shift": 12}, {"ind": "mom", "n": 40, "skip": 5}])
def test_the_need_is_exactly_the_first_session_with_a_value(op):
    m, _, _ = data.build_market(["A", "B"], [], data.PriceBook({"A": _px(420), "B": _px(420, 2)}, allow_yahoo=False), benchmark="B")
    values = indicators.compute(m, op)["A"]
    assert indicators.sessions_needed(op) == int(np.flatnonzero(values.notna())[0]) + 1


def test_a_strategy_that_can_never_be_computed_is_refused():
    with pytest.raises(service.StudyError, match=r"sma\(200\).*200 séances.*120"):
        _run({"A": _px(120)}, template="price_sma", params={"n": 200})


def test_the_history_before_the_start_counts():
    frames = {"A": _px(900)}
    rule = {"all": [{"left": {"ind": "price"}, "op": ">", "right": {"ind": "sma", "n": 200, "mult": 0.5}}]}
    res = _run(frames, template="custom", rules={"long_entry": rule}, start="2018-01-01", end="2018-05-31")
    assert res["period"]["days"] < 200 and res["trade_stats"]["count"] > 0
    assert not any("calculable" in n for n in res["notes"])


def test_an_indicator_available_only_later_in_the_study_is_said():
    res = _run({"A": _px(500)}, template="price_sma", params={"n": 200})
    note = next(n for n in res["notes"] if "calculable" in n)
    assert _px(500).index[199].date().isoformat() in note


def test_an_auxiliary_instrument_with_a_short_history_is_refused():
    rule = {"all": [{"left": {"ind": "sma", "n": 60, "symbol": "V"}, "op": ">", "right": {"value": 0}}]}
    with pytest.raises(service.StudyError, match="V n'en a que 40"):
        _run({"A": _px(500), "V": _px(40)}, template="custom", rules={"long_entry": rule})


def test_ranking_and_sizing_windows_are_checked_too():
    frames = {"A": _px(150), "B": _px(150, 2)}
    with pytest.raises(service.StudyError, match="mom"):
        _run(frames, symbols=["A", "B"], template="xs_momentum", params={"n": 252, "top": 1})
    with pytest.raises(service.StudyError, match="vol"):
        _run(frames, symbols=["A", "B"], template="inverse_vol", params={"n": 200})


def test_one_instrument_too_recent_does_not_refuse_the_others():
    res = _run({"A": _px(600), "B": _px(600, 2).iloc[-100:]}, symbols=["A", "B"], template="price_sma", params={"n": 200})
    assert any("B" in n and "sma(200)" in n for n in res["notes"]) and {t["symbol"] for t in res["trades"]} == {"A"}


def test_an_impossible_grid_setting_is_marked_instead_of_scored():
    res = _run({"A": _px(300)}, template="price_sma", params={"n": 50}, robustness={"random": False, "bootstrap": False, "grid": {"x": {"param": "n", "min": 50, "max": 400, "steps": 2}}})
    low, high = res["robustness"]["grid"]["cells"]
    assert low["sharpe"] is not None and "error" in high and "sharpe" not in high
