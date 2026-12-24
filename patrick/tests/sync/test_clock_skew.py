"""CO39 : deux PC dont les horloges ne donnent pas la même heure. L'avis vient avant la fusion, et ne bloque rien."""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from patrick.sync import clock_skew
from patrick.sync import core as sync

NOW = datetime(2026, 12, 23, 18, 0, tzinfo=UTC)


def _write(path, pc, at):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"pc": pc, "created_at": at.isoformat()}), encoding="utf-8")


@pytest.mark.parametrize("name", ["funds-pc2.json", "wealth-pc2.json", "runs/pc2/000003.json"])
def test_a_file_written_in_the_future_says_the_other_clock_is_ahead(tmp_path, name):
    _write(tmp_path / name, "pc2", NOW + timedelta(minutes=14, seconds=30))
    assert clock_skew.ahead(tmp_path, "pc1", NOW) == {"pc2": timedelta(minutes=14, seconds=30)}
    [line] = clock_skew.warnings(tmp_path, "pc1", NOW)
    assert "horloge de pc2 en avance d'au moins 14 min" in line


def test_the_largest_gap_wins_and_old_files_say_nothing(tmp_path):
    _write(tmp_path / "funds-pc2.json", "pc2", NOW + timedelta(minutes=5))
    _write(tmp_path / "wealth-pc2.json", "pc2", NOW + timedelta(hours=3))
    _write(tmp_path / "funds-pc3.json", "pc3", NOW - timedelta(days=2))
    assert clock_skew.ahead(tmp_path, "pc1", NOW) == {"pc2": timedelta(hours=3)}
    assert "3 h" in clock_skew.warnings(tmp_path, "pc1", NOW)[0]


def test_a_few_seconds_and_our_own_files_are_not_a_gap(tmp_path):
    _write(tmp_path / "funds-pc2.json", "pc2", NOW + timedelta(seconds=90))
    _write(tmp_path / "funds-pc1.json", "pc1", NOW + timedelta(hours=1))         # horloge d'ici remise à l'heure depuis
    _write(tmp_path / "runs/pc1/000009.json", "pc1", NOW + timedelta(hours=1))
    assert clock_skew.ahead(tmp_path, "pc1", NOW) == {}


def test_an_unreadable_or_undated_file_stops_nothing(tmp_path):
    (tmp_path / "funds-pc2.json").write_text("{coupé", encoding="utf-8")
    (tmp_path / "wealth-pc2.json").write_text('{"pc": "pc2"}', encoding="utf-8")
    assert clock_skew.warnings(tmp_path, "pc1", NOW) == [] and clock_skew.warnings(tmp_path / "absent", "pc1", NOW) == []


def test_the_pass_says_it_first_and_still_merges(tmp_path, monkeypatch):
    from patrick.tracking import db as trackdb

    share, db = tmp_path / "share", str(tmp_path / "patrick.db")
    trackdb.connect(db).close()
    _write(share / "wealth-pc2.json", "pc2", datetime.now(UTC) + timedelta(hours=1))
    order = []
    monkeypatch.setattr(sync, "_funds_stage", lambda *a: order.append("fonds"))
    monkeypatch.setattr(sync, "_wealth_stage", lambda *a: order.append("patrimoine"))
    out = sync.auto(str(share), only="pull", db_path=db)
    assert out["skipped"][0].startswith("horloge de pc2") and order == ["fonds", "patrimoine"]
    assert sync.report_code(out["skipped"][0]) == "clock"
