"""AM7 et AF10 : lignes absentes d'une crise, et perte de la crise décomposée ligne par ligne."""
from __future__ import annotations

import pandas as pd
import pytest
from test_portfolio_risk import _holdings, _provider

from patrick.analysis import portfolio_risk as pr


def _flat(start: str, end: str, drop=0.0) -> pd.Series:
    idx = pd.bdate_range(start, end)
    return pd.Series([100.0 * (1 - drop) if d >= pd.Timestamp("2020-03-23") else 100.0 + (i % 7) / 10 for i, d in enumerate(idx)], index=idx)


SERIES = {"OLD": _flat("2019-01-01", "2021-12-31", 0.3), "LATE": _flat("2020-06-01", "2021-12-31"), "GONE": _flat("2019-01-01", "2020-03-10"),
          "NEW": _flat("2021-12-01", "2021-12-31")}


def _covid(weights):
    rep = pr.risk_report(_holdings(weights), _provider(SERIES), lookback=300)
    return rep, next(w for w in rep["stress"] if w["key"] == "covid")


def test_missing_lines_are_named_with_their_weight_and_reason():
    out = {w["key"]: w for w in pr.stress_windows(SERIES, {"OLD": 0.5, "LATE": 0.2, "GONE": 0.1, "NONE": 0.05})}
    missing = {m["symbol"]: m for m in out["covid"]["missing"]}
    assert {s: m["reason"] for s, m in missing.items()} == {"LATE": "late", "GONE": "stopped", "NONE": "no_data"}
    assert missing["LATE"]["date"] == "2020-06-01" and missing["GONE"]["date"] == "2020-03-10" and missing["LATE"]["weight"] == 0.2
    assert [m["weight"] for m in out["covid"]["missing"]] == [0.2, 0.1, 0.05]


def test_the_report_counts_the_lines_it_had_to_exclude():
    rep, covid = _covid({"OLD": 0.4, "LATE": 0.2, "NEW": 0.3, "NODATA": 0.1})
    assert {e["symbol"] for e in rep["excluded"]} == {"NEW", "NODATA"}
    assert {m["symbol"] for m in covid["missing"]} == {"LATE", "NEW", "NODATA"}
    assert covid["coverage"] == pytest.approx(0.4) and covid["sufficient"] is False          # 0,4 sur 1,0, et non 0,4 sur les 0,6 utilisables


def test_the_line_contributions_and_the_extrapolated_rest_add_up_to_the_loss():
    _, covid = _covid({"OLD": 0.6, "LATE": 0.2})
    measured = sum(leg["contribution"] for leg in covid["legs"])
    assert covid["sufficient"] and measured == pytest.approx(covid["return_risky"] * 0.6)
    assert covid["return_total"] - measured == pytest.approx(covid["return_risky"] * 0.2)
