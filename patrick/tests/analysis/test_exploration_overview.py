"""Vue d'ensemble et nuage de points de la page Exploration (`patrick/exploration/overview.py`)."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from patrick.exploration import overview as OV
from patrick.exploration.panel import Panel, transform_returns


def _panel(levels: dict[str, np.ndarray], freq: str = "D") -> Panel:
    n = len(next(iter(levels.values())))
    lev = pd.DataFrame(levels, index=pd.bdate_range("2020-01-01", periods=n))
    ret, used = transform_returns(lev)
    return Panel(levels=lev, returns=ret, freq=freq, transforms=used)


def test_rebased_starts_at_100_and_keeps_the_proportions():
    res = OV.curves(_panel({"A": np.linspace(50, 100, 600), "B": np.linspace(10, 5, 600)}))
    a, b = (s["values"] for s in res["series"])
    assert a[0] == b[0] == 100 and a[-1] == pytest.approx(200) and b[-1] == pytest.approx(50)
    assert res["rows"][0]["total"] == pytest.approx(1.0) and len(res["dates"]) == 600 and res["step"] == 1


def test_drawdown_is_measured_from_the_running_peak():
    levels = np.concatenate([np.linspace(100, 200, 50), np.linspace(200, 150, 50)])
    res = OV.curves(_panel({"A": levels}), "drawdown")
    values = res["series"][0]["values"]
    assert max(values) == 0 and values[-1] == pytest.approx(-0.25) and res["rows"][0]["max_drawdown"] == pytest.approx(-0.25)


def test_rolling_volatility_is_annualised_and_has_no_empty_start():
    rng = np.random.default_rng(1)
    pan = _panel({"A": 100 * np.exp(np.cumsum(rng.normal(0, 0.01, 800)))})
    values = OV.curves(pan, "vol", 60)["series"][0]["values"]
    assert len(values) == len(pan.returns) - 59 and None not in values
    assert values[-1] == pytest.approx(float(pan.returns["A"].iloc[-60:].std() * math.sqrt(252)), abs=1e-5)


def test_a_series_that_is_not_a_price_is_named_not_faked():
    pan = _panel({"A": np.linspace(50, 100, 100), "SPREAD": np.linspace(-1, 1, 100)})
    res = OV.curves(pan)
    assert [s["symbol"] for s in res["series"]] == ["A"] and res["skipped"] == ["SPREAD"]
    row = next(r for r in res["rows"] if r["symbol"] == "SPREAD")
    assert row["last"] == pytest.approx(1.0) and row["total"] is None and row["vol"] is None
    assert OV.curves(pan, "level")["skipped"] == []


def test_under_one_year_no_annualised_figure():
    assert OV.curves(_panel({"A": np.linspace(50, 100, 100)}))["rows"][0]["cagr"] is None


def test_a_large_selection_is_thinned_but_keeps_the_last_date_and_the_exact_figures(monkeypatch):
    monkeypatch.setattr(OV, "MAX_CELLS", 100)
    levels = np.linspace(100, 200, 601)
    levels[300] = 20.0                                       # creux d'un seul jour, absent de la courbe allégée
    pan = _panel({"A": levels})
    monkeypatch.setattr(OV, "_step", lambda *a, **k: 7)
    res = OV.curves(pan)
    assert res["step"] == 7 and res["dates"][-1] == pan.levels.index[-1].strftime("%Y-%m-%d") and len(res["dates"]) < 100
    assert res["rows"][0]["max_drawdown"] == pytest.approx(20.0 / levels[299] - 1)


def test_the_step_follows_the_number_of_cells():
    assert OV._step(1000, 40) == 1 and OV._step(6500, 40) == 3
    assert list(OV._thin(10, 4)) == [1, 5, 9]


def test_scatter_reads_a_before_b():
    rng = np.random.default_rng(2)
    x = rng.normal(0, 0.01, 500)
    y = np.concatenate([[0.0], 2 * x[:-1]])                  # B répète A le lendemain, en double
    pan = _panel({"A": 100 * np.exp(np.cumsum(x)), "B": 100 * np.exp(np.cumsum(y))})
    led, same = OV.scatter(pan, "A", "B", 1), OV.scatter(pan, "A", "B", 0)
    assert led["slope"] == pytest.approx(2.0, abs=1e-6) and led["corr"] == pytest.approx(1.0) and abs(same["corr"]) < 0.2
    assert led["n_obs"] == same["n_obs"] - 1


def test_scatter_says_how_many_points_it_shows():
    rng = np.random.default_rng(3)
    pan = _panel({k: 100 * np.exp(np.cumsum(rng.normal(0, 0.01, 4000))) for k in "AB"})
    res = OV.scatter(pan, "A", "B")
    assert res["n_obs"] == 3999 and res["n_shown"] == len(res["x"]) <= OV.MAX_SCATTER
    assert res["dates"][-1] == pan.returns.index[-1].strftime("%Y-%m-%d")


def test_a_flat_series_has_no_slope():
    pan = _panel({"A": np.full(100, 5.0), "B": np.linspace(10, 20, 100)})
    res = OV.scatter(pan, "A", "B")
    assert res["slope"] is None and res["corr"] is None and res["r2"] is None


def test_bad_requests_are_readable():
    pan = _panel({"A": np.linspace(50, 100, 100), "B": np.linspace(5, 10, 100)})
    for call, message in [(lambda: OV.curves(pan, "nope"), "vue inconnue"), (lambda: OV.curves(pan, "vol", 200), "trop longue"),
                          (lambda: OV.scatter(pan, "A", "A"), "différents")]:
        with pytest.raises(ValueError, match=message):
            call()
