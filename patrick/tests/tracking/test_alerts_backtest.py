"""I34 : bilan des alertes actionnables (relances proposées par le conseiller) contre les duels lancés sans alerte."""
from __future__ import annotations

from patrick.tracking import relaunch_stats as R


def _duel(conn, job_id, run_id, decision):
    assert R.record_duel(conn, job_id=job_id, run_id=run_id, target="^GSPC", horizon=5, decision={"decision": decision})


def test_alerts_backtest_splits_advised_from_unadvised_duels(conn):
    for i, decision in enumerate(["challenger_wins", "champion_wins", "challenger_wins", "not_compared"]):
        assert R.record_relaunch(conn, f"j{i}", "parent", "overfit", "batch")
        _duel(conn, f"j{i}", f"r{i}", decision)
    _duel(conn, None, "manual", "champion_wins")              # run neuf, sans alerte
    _duel(conn, "jx", "manual2", "challenger_wins")           # job lancé hors conseiller

    out = R.alerts_backtest(conn)

    assert out["advised"]["n"] == 3 and out["advised"]["wins"] == 2         # « not_compared » n'est pas un duel tranché
    assert out["unadvised"] == {**out["unadvised"], "n": 2, "wins": 1}
    (row,) = out["by_key"]
    assert row["key"] == "overfit" and row["hit_rate"] == 2 / 3
    assert 0.0 <= row["lo"] < row["hit_rate"] < row["hi"] <= 1.0


def test_alerts_backtest_on_an_empty_base(conn):
    out = R.alerts_backtest(conn)
    assert out["by_key"] == [] and out["advised"]["hit_rate"] is None
