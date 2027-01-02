"""Titres témoins de la nuit (`data/sources/canary.py`) et les contrôles de `/sante` qui vont avec ; aucun réseau."""
from __future__ import annotations

import datetime as dt

import pandas as pd
import pytest
from typer.testing import CliRunner

from patrick.cli import app as cli
from patrick.data import exchange_holidays, option_chains
from patrick.data.sources import canary
from patrick.tracking import health

NOW = dt.datetime(2026, 12, 29, 1, 0, tzinfo=dt.UTC)


def _bars(end: str = "2026-12-28", two_levels: bool = True) -> pd.DataFrame:
    days = pd.bdate_range(end=end, periods=18)
    frame = pd.DataFrame({"Close": 10.0, "High": 11.0, "Low": 9.0, "Open": 10.0, "Volume": 5}, index=days)
    if two_levels:                                                  # la forme que yfinance rend pour un seul titre
        frame.columns = pd.MultiIndex.from_product([frame.columns, ["AAPL"]], names=["Price", "Ticker"])
    return frame


@pytest.mark.parametrize("change, expected", [
    (lambda f: f, None), (lambda f: f.iloc[:0], "empty"), (lambda f: f.rename(columns={"Close": "close"}), "columns"),
    (lambda f: f.reset_index(drop=True), "dates"), (lambda f: f.iloc[::-1], "dates"), (lambda f: f.astype(str), "values"),
    (lambda f: f.iloc[-3:], "values"), (lambda f: f.assign(Close=0.0), "values"), (lambda f: f.assign(Close=50.0), "values"),
    (lambda f: f.set_index(f.index - pd.Timedelta(days=20)), "late_title")])
def test_each_way_of_going_wrong_has_its_name(change, expected):
    assert canary.problem(change(_bars(two_levels=False)), NOW.date()) == expected


def test_the_answer_of_yahoo_for_one_title_is_understood():
    assert canary.problem(_bars(), NOW.date()) is None and canary.problem(None, NOW.date()) == "empty"


def test_one_title_warns_several_accuse_the_provider():
    assert health._canary(NOW)["status"] == "unknown"
    canary.run(NOW, lambda s, start: _bars())
    assert health._canary(NOW)["status"] == "ok"
    assert (health._canary(NOW + dt.timedelta(days=3))["status"], health._canary(NOW + dt.timedelta(days=3))["value"]) == ("warning", 0)
    canary.run(NOW, lambda s, start: _bars() if s != "AAPL" else None)
    assert health._canary(NOW)["status"] == "warning"

    def down(symbol, start):
        raise RuntimeError("format inconnu")
    canary.run(NOW, down)
    assert (health._canary(NOW)["status"], health._canary(NOW)["value"]) == ("error", 5)


def test_the_command_fails_when_a_witness_does(monkeypatch):
    monkeypatch.setattr(canary.yfinance_source, "raw_bars", lambda s, start: _bars(end=str(dt.datetime.now(dt.UTC).date())))
    good = CliRunner().invoke(cli, ["data", "canary"])
    assert good.exit_code == 0 and good.output.count("normal") == 5
    monkeypatch.setattr(canary.yfinance_source, "raw_bars", lambda s, start: _bars().iloc[:0])
    bad = CliRunner().invoke(cli, ["data", "canary"])
    assert bad.exit_code == 1 and "aucune réponse" in bad.output


def test_the_option_archive_alerts_while_the_loss_is_recent(monkeypatch):
    assert (health._options(NOW)["status"], health._options(NOW)["value"]) == ("warning", None)
    full, none = [], list(option_chains.DEFAULT_SYMBOLS)

    def days(*missing):
        monkeypatch.setattr(option_chains, "coverage", lambda now: [{"session": f"2026-12-{i + 1:02d}", "missing": m} for i, m in enumerate(missing)])
        return health._options(NOW)
    assert days(full, full, full)["status"] == "ok"
    assert days(none, full, full, full, full, full)["status"] == "ok" and days(none, full, full, full, full, full)["value"] == 1
    assert days(full, full, ["TLT"])["status"] == "warning" and days(full, none, full)["status"] == "warning"
    assert days(full, none, none, none)["status"] == "error"


def test_the_calendars_warn_before_they_end_place_by_place():
    """DN22 : São Paulo n'était recopié que pour 2026."""
    ends = {r["place"]: r for r in exchange_holidays.last_days(dt.date(2026, 12, 15))}
    assert ends["São Paulo"]["days"] == 16 and ends["New York"]["end"] == "2028-12-31" and "VIX" not in ends
    after = {r["place"]: r for r in exchange_holidays.last_days(dt.date(2027, 1, 1))}
    assert after["São Paulo"]["days"] == -1 and after["Mexico"]["end"] == "2027-12-31"
    check = health._holidays(dt.datetime(2027, 1, 1, tzinfo=dt.UTC))
    assert check["status"] == "warning" and [r["place"] for r in check["detail"]["ending"]] == ["São Paulo"]
    assert health._holidays(dt.datetime(2026, 11, 1, tzinfo=dt.UTC))["status"] == "ok"
