"""OP7 : le banc refuse une machine occupée et ne donne pas toujours la même place au même réglage."""
from __future__ import annotations

import importlib.util
from pathlib import Path

SPEC = importlib.util.spec_from_file_location("bench_processus", Path(__file__).parents[2] / "scripts" / "bench_processus.py")
BENCH = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BENCH)


def test_a_busy_machine_is_refused(monkeypatch, capsys):
    monkeypatch.setattr(BENCH, "machine_load", lambda *_: 90.0)
    monkeypatch.setattr(BENCH, "bench", lambda *_: 0)
    assert BENCH.main([]) == 2 and "occupée" in capsys.readouterr().err
    assert BENCH.main(["--forcer"]) == 0


def test_each_setting_takes_each_place_and_the_median_is_compared_to_one_process():
    assert BENCH.orders([1, 2, 4], 3) == [[1, 2, 4], [2, 4, 1], [4, 1, 2]]
    lines = BENCH.summary({1: [100.0, 110.0, 90.0], 2: [50.0, 60.0, 40.0]})
    assert "x1.00" in lines[0] and "x2.00" in lines[1]


def test_nights_reads_the_journal_of_each_pass(tmp_path, monkeypatch):
    session = {"first_start": "2026-12-20T23:00:00", "last": "2026-12-20T23:10:00", "ok": 59, "failed": 1, "skipped": 3}
    monkeypatch.setattr("patrick.system.night_report.sessions", lambda *_: [session])
    assert "60 modèle(s)" in BENCH.nights(tmp_path)[0] and "10.0 s par modèle" in BENCH.nights(tmp_path)[0]
