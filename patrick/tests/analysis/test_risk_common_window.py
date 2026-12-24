"""CO12 : la ligne qui raccourcit la fenêtre commune est nommée, avec ce que son retrait rendrait."""
from __future__ import annotations

import pandas as pd
import pytest
from test_portfolio_risk import _holdings, _prices, _provider

from patrick.analysis import portfolio_risk as pr


def _cut(symbol: str, keep: slice, n=900) -> dict[str, pd.Series]:
    series = _prices(n=n)
    series[symbol] = series[symbol].iloc[keep]
    return series


def test_the_most_recent_line_is_named_with_what_its_removal_gives_back():
    rep = pr.risk_report(_holdings({"A0": 0.4, "A1": 0.3, "A2": 0.1}), _provider(_cut("A2", slice(-200, None))), lookback=504)
    c = rep["common"]
    assert rep["n_days"] == 199 and c["n"] == 199 and c["short"] is True
    assert c["steps"][0] == {"symbol": "A2", "weight": pytest.approx(0.1), "first": str(_prices()["A2"].index[-200].date()),
                             "last": str(_prices()["A2"].index[-1].date()), "n": 899, "gain": 700}


def test_a_line_whose_prices_stopped_is_named_even_if_it_is_not_the_most_recent():
    series = _cut("A1", slice(0, 300))
    series["A2"] = series["A2"].iloc[50:]
    c = pr.risk_report(_holdings({"A0": 0.4, "A1": 0.3, "A2": 0.1}), _provider(series), lookback=504)["common"]
    assert c["steps"][0]["symbol"] == "A1" and c["steps"][0]["n"] == 849


def test_two_lines_that_only_give_days_back_together_are_both_listed():
    series = _cut("A1", slice(-150, None))
    series["A2"] = series["A2"].iloc[-150:]
    steps = pr.common_window({s: series[s] for s in ("A0", "A1", "A2")}, {"A0": 0.5, "A1": 0.2, "A2": 0.2})["steps"]
    assert [s["gain"] for s in steps] == [0, 750] and {s["symbol"] for s in steps} == {"A1", "A2"}


def test_the_line_is_named_when_no_figure_can_be_computed():
    series = _cut("A1", slice(0, 300))
    series["A2"] = series["A2"].iloc[290:]
    rep = pr.risk_report(_holdings({"A0": 0.4, "A1": 0.3, "A2": 0.1}), _provider(series), lookback=504)
    assert rep["available"] is False and rep["common"]["n"] < 60 and rep["common"]["steps"][0]["n"] > 500


def test_a_long_enough_history_names_nobody():
    c = pr.risk_report(_holdings({"A0": 0.4, "A1": 0.3}), _provider(_prices()), lookback=504)["common"]
    assert c["short"] is False and c["steps"] == []
