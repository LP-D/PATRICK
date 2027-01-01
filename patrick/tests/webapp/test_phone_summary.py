"""Résumé de ce PC pour le widget iPhone (`webapp/phone_summary.py`) : contenu, parties en échec, et branchement sur `sync auto`."""
from __future__ import annotations

import json
import os
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from patrick.cli import app
from patrick.sync import core as sync
from patrick.tracking import db
from patrick.tracking import jobs as jobs_db
from patrick.webapp import alerts, cached_views, phone_summary

MOVE = {"symbol": "EURUSD=X", "label": "EUR/USD", "pct": -0.021, "sigmas": 4.2, "asof": "2026-12-18"}


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "p.db"))
    monkeypatch.setenv("PATRICK_SETTINGS_PATH", str(tmp_path / "settings.json"))
    sync.settings_mod.save({sync.KEY_PC_NAME: "fixe"})
    overview = {"categories": [{"category": "quant", "fund": {"pnl": 120.0, "pnl_pct": 0.012}, "groups": [{"strategies": [
        {"strategy": {"name": "A"}, "series": [{"t": "2026-12-16", "nav": 1000.0}, {"t": "2026-12-17", "nav": 1010.0}]}]}]}]}
    monkeypatch.setattr(cached_views, "FUND_OVERVIEW", SimpleNamespace(refresh_if_stale_sync=lambda: True,
                                                                       load=lambda: SimpleNamespace(value=overview)))
    monkeypatch.setattr(alerts, "_compute_once", lambda: None)
    monkeypatch.setattr(alerts, "get_cached", lambda: {"error": None, "big_moves": [MOVE]})
    connection = db.connect(str(tmp_path / "p.db"))
    yield connection
    connection.close()


def _job(conn, target: str, status: str, finished: str | None, *, pid: int | None, error: str | None = None) -> None:
    job_id = jobs_db.enqueue_job(conn, json.dumps({"objective": {"target_symbol": target, "horizons": [5]}}))
    conn.execute("UPDATE job SET status = ?, started_at = datetime('now'), finished_at = ?, error = ?, worker_pid = ? WHERE job_id = ?",
                 (status, finished, error, pid, job_id))
    conn.commit()


def test_the_file_holds_funds_runs_and_moves_of_this_pc(conn, tmp_path):
    _job(conn, "GC=F", "done", "2026-12-18 08:00:00", pid=12)
    _job(conn, "HG=F", "error", "2026-12-18 09:00:00", pid=12, error="Stopped by user")
    _job(conn, "SI=F", "done", "2026-12-18 10:00:00", pid=None)                    # reçu de l'autre PC
    _job(conn, "^VIX", "running", None, pid=os.getpid())

    assert phone_summary.publish(str(tmp_path)) == []

    data = json.loads((tmp_path / "patrick-telephone-fixe.txt").read_text(encoding="utf-8"))
    assert (data["format"], data["pc"], data["pilot"]) == (1, "fixe", True) and data["at"].endswith("+00:00")
    assert data["funds"] == [{"category": "quant", "date": "2026-12-17", "delta": 10.0, "pct": 0.01, "pnl": 120.0, "pnl_pct": 0.012}]
    assert data["runs"]["active"]["target"] == phone_summary._name("^VIX") and not data["runs"]["active"]["paused"]
    last = data["runs"]["last"]
    assert (last["target"], last["status"], last["at"]) == (phone_summary._name("GC=F"), "done", "2026-12-18T08:00:00+00:00")
    assert (data["moves"][0]["symbol"], data["moves"][0]["date"]) == ("EURUSD=X", "2026-12-18")


def test_a_run_whose_worker_died_is_not_running(conn, monkeypatch):
    _job(conn, "^VIX", "running", None, pid=12)
    monkeypatch.setattr(jobs_db, "worker_process_alive", lambda *a, **k: False)
    assert phone_summary._runs() == {"active": None, "queued": 0, "last": None}


def test_a_failed_part_is_unknown_and_does_not_hold_the_others(conn, monkeypatch):
    monkeypatch.setattr(alerts, "get_cached", lambda: {"error": "HTTP 500", "big_moves": [MOVE]})
    summary, problems = phone_summary.build()
    assert summary["moves"] is None and summary["funds"] and summary["runs"] is not None
    assert problems == ["gros mouvements : HTTP 500"]


def test_only_the_hourly_pass_writes_it_and_only_when_asked(conn, tmp_path, monkeypatch):
    share = tmp_path / "share"
    share.mkdir()
    monkeypatch.setattr(sync, "auto", lambda *a, **k: {"actions": [], "skipped": []})
    runner, file = CliRunner(), share / "patrick-telephone-fixe.txt"

    def run(*args: str) -> str:
        result = runner.invoke(app, ["sync", *args, "--folder", str(share)])
        assert result.exit_code == 0, result.output
        return result.output

    run("auto", "--only", "push")
    assert not file.exists()
    assert "téléphone activé" in run("setup", "--phone")
    run("auto", "--only", "pull")
    assert not file.exists()
    run("auto", "--only", "push")
    assert file.exists()
