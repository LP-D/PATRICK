"""Relevé quotidien des écarts achat-vente (QT10) : seulement en séance, historique ajouté, bilan sans conclusion hâtive. Aucun réseau."""
from __future__ import annotations

import datetime as dt

from typer.testing import CliRunner

from patrick.fund import spread_log

BOTH_OPEN = dt.datetime(2026, 11, 17, 15, 30, tzinfo=dt.UTC)          # mardi, 16 h 30 à Paris
SUNDAY = dt.datetime(2026, 11, 15, 12, 0, tzinfo=dt.UTC)


def test_it_records_open_markets_only_and_appends(tmp_path):
    path = tmp_path / "h.csv"
    done = spread_log.record(BOTH_OPEN, lambda s: (99.99, 100.01, "REGULAR"), path)
    assert {"AAPL", "MC.PA"} <= set(done["recorded"]) and done["missing"] == []
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[0] == ",".join(spread_log.FIELDS) and len(lines) == 1 + len(done["recorded"])
    spread_log.record(BOTH_OPEN, lambda s: (99.99, 100.01, "REGULAR"), path)
    assert len(path.read_text(encoding="utf-8").splitlines()) == 1 + 2 * len(done["recorded"])


def test_a_closed_market_a_holiday_or_a_bad_quote_writes_nothing(tmp_path):
    path = tmp_path / "h.csv"
    assert "AAPL" in spread_log.record(SUNDAY, lambda s: (99, 100, None), path)["closed"]
    path.unlink(missing_ok=True)
    assert "AAPL" in spread_log.record(BOTH_OPEN, lambda s: (99, 100, "CLOSED"), path)["closed"]
    assert "AAPL" in spread_log.record(BOTH_OPEN, lambda s: (0, 0, "REGULAR"), path)["missing"]

    def broken(symbol):
        raise OSError("réseau")
    assert "AAPL" in spread_log.record(BOTH_OPEN, broken, path)["missing"]
    assert not path.exists()


def test_the_report_waits_for_a_month_then_compares_the_median_of_the_days(tmp_path):
    path = tmp_path / "h.csv"
    assert {r["verdict"] for r in spread_log.report(path)} == {"short"}
    days = [BOTH_OPEN + dt.timedelta(days=d) for d in range(60)]
    for i, day in enumerate([d for d in days if d.weekday() < 5][:spread_log.MIN_DAYS]):
        spread_log.record(day, lambda s: (99.95, 100.05, "REGULAR"), path)       # 10 pb
        by = {r["fee_class"]: r for r in spread_log.report(path)}
        assert (by["equity_large"]["verdict"] == "short") == (i + 1 < spread_log.MIN_DAYS)
    assert by["equity_large"]["verdict"] == "under" and by["equity_large"]["days"] == spread_log.MIN_DAYS
    assert by["equity_mid"]["verdict"] == "holds" and by["cfd_crypto"]["verdict"] == "over"


def test_the_commands_are_registered(tmp_path, monkeypatch):
    from patrick.cli import app
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "patrick.db"))
    out = CliRunner().invoke(app, ["fund", "spread-report"])
    assert out.exit_code == 0 and "trop peu de jours" in out.output
    monkeypatch.setattr(spread_log, "record", lambda: {"recorded": ["A"], "closed": [], "missing": ["B"]})
    assert "1 écart(s) relevé(s)" in CliRunner().invoke(app, ["fund", "spread-record"]).output
