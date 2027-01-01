"""Copies de ce qui ne se rachète pas (`storage/irreplaceable.py`, DN21)."""
from __future__ import annotations

import sqlite3

import pytest
from typer.testing import CliRunner

from patrick.cli import app as cli
from patrick.core import paths
from patrick.data import option_chains
from patrick.fund import spread_log
from patrick.storage import irreplaceable
from patrick.strategylab import trials


@pytest.fixture
def kept(tmp_path, monkeypatch):
    """Dossier maison et racine de données séparés, comme sur deux disques."""
    home, data = tmp_path / "maison", tmp_path / "donnees"
    home.mkdir()
    data.mkdir()
    for var in ("PATRICK_BACKUP_DIR", "PATRICK_BACKUPS_DIR"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("PATRICK_DB_PATH", str(home / "patrick.db"))
    monkeypatch.setenv("PATRICK_DATA_ROOT", str(data))
    files = [option_chains.folder() / "SPY" / "2026-12-24.parquet", trials.path(), spread_log.history_path()]
    for f in files:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"une ligne\n")
    return files


def test_each_file_gets_a_copy_on_the_other_disk(kept):
    assert [s["missing"] for s in irreplaceable.audit().values()] == [1, 1, 1]
    done = irreplaceable.protect()
    assert [s["ok"] for s in done.values()] == [1, 1, 1] and done == irreplaceable.audit()
    data, home = paths.data_root(), paths.home_dir()
    for src, copy in (pair for pairs in irreplaceable.sets().values() for pair in pairs):
        assert copy.read_bytes() == src.read_bytes() and src.is_relative_to(data) != copy.is_relative_to(data), copy
    assert home != data


def test_a_grown_file_is_copied_again_and_a_cut_one_never_replaces_its_copy(kept):
    irreplaceable.protect()
    with kept[1].open("ab") as f:
        f.write(b"deux\n")
    assert irreplaceable.audit()["trials"]["behind"] == 1 and irreplaceable.protect()["trials"]["ok"] == 1
    kept[1].write_bytes(b"")
    kept[0].unlink()
    after = irreplaceable.protect()
    copies = paths.home_dir() / irreplaceable.FOLDER
    assert after["trials"]["shorter"] == 1 and (copies / "trials.jsonl").read_bytes() == b"une ligne\ndeux\n"
    assert after["options"]["files"] == 0 and (copies / "option_chains" / "SPY" / "2026-12-24.parquet").is_file()


def test_the_command_reads_only_and_counts_the_lines_of_the_backup(kept):
    live = sqlite3.connect(paths.db_path())
    live.execute("CREATE TABLE user_decision (x)")
    live.execute("INSERT INTO user_decision VALUES (1)")
    live.commit()
    paths.backups_dir().mkdir(parents=True, exist_ok=True)
    old = sqlite3.connect(paths.backups_dir() / "patrick_backup_20261224_030000.db")
    live.backup(old)
    old.close()
    live.execute("INSERT INTO user_decision VALUES (2)")
    live.commit()
    live.close()
    before = sorted(paths.home_dir().rglob("*")), sorted(paths.data_root().rglob("*"))
    out = CliRunner().invoke(cli, ["storage", "irreplaceable"])
    assert out.exit_code == 0 and "user_decision : dernière ligne n° 2 ici ; dernière ligne n° 1 dans patrick_backup_20261224_030000.db" in out.output, out.output
    assert "user_decision_review : absente ici" in out.output and "1 à copier" in out.output
    assert (sorted(paths.home_dir().rglob("*")), sorted(paths.data_root().rglob("*"))) == before
    assert "1 copié(s), 0 à copier" in CliRunner().invoke(cli, ["storage", "irreplaceable", "--copy"]).output
