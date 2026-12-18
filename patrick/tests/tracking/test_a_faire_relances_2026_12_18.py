"""Demande du 18/12/2026 : l'encart « À faire » de la Synthèse ne baissait pas après les relances demandées. Une relance battue au duel est
élaguée (ou gardée en ombre, statut « failed ») : la table `run` ne la montre plus, seule son issue reste dans `duel_outcome`. Une relance
jugée compte désormais comme faite, sauf pour un champion suspect encore en titre."""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from patrick.core.clock import utc_now
from patrick.tracking import db, relaunch_stats
from patrick.tracking import home as trackhome
from patrick.webapp import forms, todo_actions


def _at(days_ago: float) -> str:
    return (utc_now() - timedelta(days=days_ago)).strftime("%Y-%m-%d %H:%M:%S")


def _run(conn, run_id: str, target: str, horizon: int, status: str, started: str) -> None:
    cfg = forms.default_config_dict()
    cfg["objective"].update(target_symbol=target, horizons=[horizon])
    db.create_run(conn, run_id, target, horizon, "snap", json.dumps(cfg), "c", "s", 42)
    db.finish_run(conn, run_id, status=status, n_trials=1, error="interrupted: the worker died" if status == "failed" else None)
    conn.execute("UPDATE run SET started_at = ?, finished_at = ? WHERE run_id = ?", (started, started, run_id))
    conn.commit()


def _duel(conn, run_id: str, target: str, horizon: int, decision: str, at: str) -> None:
    relaunch_stats.record_duel(conn, job_id=None, run_id=run_id, target=target, horizon=horizon, decision={"decision": decision})
    conn.execute("UPDATE duel_outcome SET decided_at = ? WHERE run_id = ?", (at, run_id))
    conn.commit()


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "p.db"))
    connection = db.connect(str(tmp_path / "p.db"))
    db.upsert_snapshot(connection, "snap", "h", None, None, None)
    yield connection
    connection.close()


def _failure(run_id: str, at: str) -> list[dict]:
    return [{"id": run_id, "target": "LRCX", "kind": "orphaned", "at": at[:16]}]


def test_a_failure_whose_relaunch_lost_its_duel_is_no_longer_counted(conn):
    _run(conn, "LRCX_10_h1_a", "LRCX", 1, "failed", _at(5))
    assert len(trackhome.unresolved_failures(conn, _failure("LRCX_10_h1_a", _at(5)))) == 1
    _duel(conn, "LRCX_11_h1_b", "LRCX", 1, "champion_wins", _at(2))          # la relance a perdu : son run est élagué
    assert trackhome.unresolved_failures(conn, _failure("LRCX_10_h1_a", _at(5))) == []


def test_a_duel_that_crashed_is_not_a_relaunch(conn):
    _run(conn, "LRCX_10_h1_a", "LRCX", 1, "failed", _at(5))
    _duel(conn, "LRCX_11_h1_b", "LRCX", 1, "error", _at(2))
    assert len(trackhome.unresolved_failures(conn, _failure("LRCX_10_h1_a", _at(5)))) == 1


def test_a_duel_judged_before_the_failure_does_not_count(conn):
    _run(conn, "LRCX_10_h1_a", "LRCX", 1, "failed", _at(5))
    _duel(conn, "LRCX_9_h1_z", "LRCX", 1, "challenger_wins", _at(8))
    assert len(trackhome.unresolved_failures(conn, _failure("LRCX_10_h1_a", _at(5)))) == 1


def _suspect(run_id: str, target: str = "GC=F", horizon: int = 1, started: str = "2026-10-01 10:00:00") -> dict:
    return {"run_id": run_id, "target": target, "horizon": horizon, "status": "done", "suspect": "AUC_dir 0.90 ≥ 0.85", "started_at": started}


def test_a_suspect_run_relaunched_and_judged_since_is_handled_even_if_the_relaunch_lost(conn):
    _duel(conn, "GC_F_9_h1_b", "GC=F", 1, "champion_wins", "2026-12-01 10:00:00")
    judged = trackhome.judged_duels(conn)
    pending = {"pairs": set(), "rl": set()}
    assert trackhome.actionable_suspects([_suspect("GC_F_3_h1_a")], pending, judged) == []


def test_the_suspect_runs_own_duel_is_not_a_relaunch(conn):
    _duel(conn, "GC_F_3_h1_a", "GC=F", 1, "champion_wins", "2026-10-01 12:00:00")         # joué à la fin de son propre entraînement
    judged = trackhome.judged_duels(conn)
    pending = {"pairs": set(), "rl": set()}
    assert [r["run_id"] for r in trackhome.actionable_suspects([_suspect("GC_F_3_h1_a")], pending, judged)] == ["GC_F_3_h1_a"]


def test_a_suspect_champion_still_in_title_stays_counted(conn):
    _duel(conn, "GC_F_9_h1_b", "GC=F", 1, "champion_wins", "2026-12-01 10:00:00")
    judged = trackhome.judged_duels(conn)
    pending = {"pairs": set(), "rl": set()}
    left = trackhome.actionable_suspects([_suspect("GC_F_3_h1_a")], pending, judged, in_title={"GC_F_3_h1_a"})
    assert [r["run_id"] for r in left] == ["GC_F_3_h1_a"]


def test_the_failures_page_shows_the_relaunch_and_its_outcome(conn, monkeypatch):
    monkeypatch.setattr(todo_actions, "is_launchable", lambda symbol: True)
    _run(conn, "LRCX_10_h1_a", "LRCX", 1, "failed", _at(5))
    _duel(conn, "LRCX_11_h1_b", "LRCX", 1, "suspect_not_promoted", _at(2))
    page = todo_actions.detail(conn, "failures", history={})
    (line,) = [i for g in page["groups"] for i in g["lines"]]
    assert (line["state"], line["outcome"]) == ("redone", "suspect_not_promoted")
    assert page["totals"] == {"redone": 1}
