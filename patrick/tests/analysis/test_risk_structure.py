"""Devises, paris communs et durée d'un repli (`analysis/risk_structure.py`), incertitude des corrélations, exposition des dérivés."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from test_portfolio_risk import _holdings, _provider

from patrick.analysis import portfolio_risk as pr
from patrick.analysis import risk_compare as rc
from patrick.analysis import risk_measures as rm
from patrick.analysis import risk_structure as rs

N = 1200
DAYS = pd.bdate_range("2019-01-01", periods=N)


def _level(r, start=100.0):
    return pd.Series(start * np.cumprod(1 + r), index=DAYS)


def _world(seed=0):
    """Deux actions américaines et une européenne ; le dollar bouge de son côté. Cours en euros, comme le fournisseur de prix."""
    rng = np.random.default_rng(seed)
    common = rng.normal(0, 0.01, N)
    eurusd = _level(rng.normal(0, 0.005, N), 1.1)
    aaa, bbb = _level(common + rng.normal(0, 0.003, N)), _level(common + rng.normal(0, 0.003, N))
    return {"AAA": aaa / eurusd, "BBB": bbb / eurusd, "CCC.PA": _level(rng.normal(0, 0.01, N)), "EURUSD=X": eurusd}, eurusd, (aaa, bbb)


def test_the_currency_share_is_found_back_from_prices_already_in_euros():
    prices, eurusd, (aaa, _) = _world()
    out = rs.structure(_holdings({"AAA": 0.5, "CCC.PA": 0.3}, cash=0.2), prices.get, 500)["currency"]
    assert out["available"] and out["n"] == 500 and [r["currency"] for r in out["rows"]] == ["USD"] and out["rows"][0]["exposure"] == 0.5
    euro = prices["AAA"].pct_change().iloc[-500:] * 0.5 + prices["CCC.PA"].pct_change().iloc[-500:] * 0.3
    assert out["vol"] == pytest.approx(float(euro.std(ddof=0) * np.sqrt(252)), rel=1e-9)            # le change est DÉJÀ dans le risque du rapport
    hedged = aaa.pct_change().iloc[-500:] * 0.5 + prices["CCC.PA"].pct_change().iloc[-500:] * 0.3
    assert out["vol_hedged"] == pytest.approx(float(hedged.std(ddof=0) * np.sqrt(252)), rel=1e-9)
    assert 0.02 < out["share"] < 0.4 and eurusd is not None


def test_a_euro_portfolio_has_no_currency_block_and_unknown_quotes_are_named():
    prices, _, _ = _world()
    out = rs.structure(_holdings({"CCC.PA": 1.0}), prices.get)["currency"]
    assert not out["available"] and not out["foreign"] and out["unknown"] == []
    prices["LON.L"] = prices["CCC.PA"] * 1.0
    out = rs.structure(_holdings({"AAA": 0.5, "LON.L": 0.5}), prices.get)["currency"]
    assert out["available"] and out["unknown"] == [{"symbol": "LON.L", "weight": 0.5}]
    del prices["EURUSD=X"]
    assert rs.structure(_holdings({"AAA": 1.0}), prices.get)["currency"]["reason"] == "no_rate"


def test_two_lines_that_move_together_are_one_bet():
    prices, _, _ = _world()
    out = rs.structure(_holdings({"AAA": 0.4, "BBB": 0.3, "CCC.PA": 0.3}), prices.get)["groups"]
    assert [sorted(g["symbols"]) for g in out["groups"]] == [["AAA", "BBB"], ["CCC.PA"]]
    assert sum(g["risk_share"] for g in out["groups"]) == pytest.approx(1.0) and 1 < out["effective"] < 2
    assert rs.structure(_holdings({"AAA": 1.0}), prices.get)["groups"]["available"] is False


def test_the_recovery_probability_carries_its_measured_margin():
    r = np.random.default_rng(1).normal(0.0003, 0.01, N)
    r[-20:] = -0.01
    out = rs.recovery_block(pd.Series(r, index=DAYS))
    half, year = out["rows"]
    assert out["available"] and out["depth"] > 0.15 and half["probability"] > year["probability"]
    assert (half["days"], half["margin"], year["days"], year["margin"]) == (126, 0.06, 252, 0.05) and half["hi"] <= 1.0
    assert half["hi"] - half["lo"] == pytest.approx(min(1.0, half["probability"] + 0.06) - (half["probability"] - 0.06))


def test_no_recovery_probability_outside_what_was_measured():
    r = np.random.default_rng(1).normal(0.0003, 0.01, N)
    r[-1] = 0.9                                                                                      # nouveau plus haut
    top = rs.recovery_block(pd.Series(r, index=DAYS))
    assert top["reason"] == "shallow" and top["depth"] == 0.0
    assert rs.recovery_block(pd.Series(r[-500:], index=DAYS[-500:]))["reason"] == "too_few_days"


def test_correlation_intervals_contain_the_truth_and_shrink_with_more_days():
    rng, hits = np.random.default_rng(2), 0
    for k in range(120):
        z = rng.standard_t(5, (250, 2))
        x = pd.DataFrame({"a": z[:, 0], "b": 0.5 * z[:, 0] + np.sqrt(0.75) * z[:, 1]})
        ci = rm.correlation_intervals(x, n=200, seed=k)
        hits += ci["lo"][0][1] <= 0.5 <= ci["hi"][0][1]
    assert hits >= 105                                                                              # 95 % annoncés ; 87 % au moins ici
    long = pd.DataFrame(rng.normal(size=(2000, 2)), columns=["a", "b"])
    wide, tight = rm.correlation_intervals(long.iloc[:100]), rm.correlation_intervals(long)
    assert tight["hi"][0][1] - tight["lo"][0][1] < 0.5 * (wide["hi"][0][1] - wide["lo"][0][1])


def test_the_report_gives_the_correlation_interval_in_the_displayed_order():
    prices, _, _ = _world()
    rep = pr.risk_report(_holdings({"AAA": 0.4, "BBB": 0.3, "CCC.PA": 0.3}), _provider(prices))
    c = rep["correlation"]
    i, j = c["symbols"].index("AAA"), c["symbols"].index("BBB")
    assert c["ci"]["lo"][i][j] < c["values"][i][j] < c["ci"]["hi"][i][j] and c["ci"]["lo"][i][j] > 0.7


def test_a_line_without_early_exchange_rate_is_not_said_to_be_newly_listed():
    """RP1 : une action cotée depuis 2000 dont les cours en euros ne commencent qu'avec le taux de change, en décembre 2003."""
    idx = pd.bdate_range("2003-12-01", "2011-12-31")
    late = pd.Series(100.0, index=idx)
    late.attrs["fx"] = {"dropped": 900, "first_rate": "2003-12-01"}
    dotcom = next(w for w in pr.stress_windows({"AAA": late}, {"AAA": 1.0}) if w["key"] == "dotcom")
    assert dotcom["missing"][0]["reason"] == "no_fx" and dotcom["missing"][0]["date"] == "2003-12-01"


@pytest.mark.parametrize(("position", "expected"), [
    ({"kind": "stock", "symbol": "X", "value_base": 300.0}, 300.0),
    ({"kind": "cfd", "symbol": "X", "value_base": 12.0, "quantity": 10, "last_price": 100.0, "fx_now": 0.9}, 900.0),        # 12 € de gain latent
    ({"kind": "future", "symbol": "ESZ26.CME", "value_base": 0.0, "quantity": 1, "last_price": 6000.0, "fx_now": 1.0}, 300_000.0),
    ({"kind": "future", "symbol": "MES=F", "value_base": 0.0, "quantity": 2, "last_price": 6000.0, "fx_now": 1.0}, 60_000.0),
])
def test_a_derivative_counts_for_the_underlying_it_moves_with(position, expected):
    assert rc.exposure(position) == pytest.approx(expected)
