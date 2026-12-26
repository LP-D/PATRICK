"""Commandes de stockage OP23 à OP26 et IM44, sur des bases et des dossiers fictifs : rien de réel n'est lu ni réécrit."""
from __future__ import annotations

import os
import shutil
import sqlite3
import time
from datetime import datetime
from pathlib import Path

import pandas as pd
import pytest
from test_storage import _seed
from typer.testing import CliRunner

from patrick.analysis import frames
from patrick.data.store import DataStore
from patrick.desktop import runtime
from patrick.storage import cli, store_index
from patrick.storage.cache_manager import duplicate_files
from patrick.tracking import backup_verify
from patrick.tracking import db as trackdb
from patrick.tracking import prediction_archive as archive

run = CliRunner().invoke


@pytest.fixture
def db(tmp_path, monkeypatch):
    """Base fictive avec de la place perdue, et sa sauvegarde du jour."""
    path = tmp_path / "maison" / "patrick.db"
    path.parent.mkdir()
    (tmp_path / "sauvegardes").mkdir()
    monkeypatch.setenv("PATRICK_DB_PATH", str(path))
    monkeypatch.setenv("PATRICK_STORE_ROOT", str(tmp_path / "store"))
    monkeypatch.setattr(cli, "_why_not_now", lambda **_: None)
    monkeypatch.setattr(runtime, "server_processes", list)
    monkeypatch.setattr(runtime, "backup_running", lambda: False)                            # pas la vraie sauvegarde de nuit de ce PC
    from patrick.core import paths
    monkeypatch.setattr(paths, "backups_dir", lambda: tmp_path / "sauvegardes")
    monkeypatch.setattr(paths, "archive_dir", lambda: tmp_path / "archive")
    conn = trackdb.connect(str(path))
    _seed(conn, n_trials=8, rows_per_split=28)
    with conn:
        conn.execute("CREATE TABLE bourrage (x BLOB)")
        conn.executemany("INSERT INTO bourrage VALUES (?)", [(b"x" * 4000,)] * 300)
    with conn:
        conn.execute("DELETE FROM bourrage")
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.close()
    shutil.copy2(path, _backup(tmp_path))
    return path


def _backup(tmp_path) -> Path:
    return tmp_path / "sauvegardes" / f"patrick_backup_{datetime.now():%Y%m%d_%H%M%S}.db"  # noqa: DTZ005 -- horodatage local des sauvegardes


# ------------------------------------------------------------------------------------------------------------- OP23

def test_compaction_only_checks_without_yes_then_gives_the_space_back(db):
    size = db.stat().st_size
    seen = run(cli.storage_app, ["vacuum"])
    assert seen.exit_code == 0 and "Relance avec --yes" in seen.output and "récupérables" in seen.output
    assert db.stat().st_size == size
    done = run(cli.storage_app, ["vacuum", "--yes"])
    assert done.exit_code == 0, done.output
    assert "aucune perdue" in done.output and db.stat().st_size < size / 2
    wal = Path(f"{db}-wal")
    assert not wal.exists() or wal.stat().st_size == 0                                      # le journal ne gonfle pas la taille affichée


def test_compaction_refuses_without_a_recent_backup_or_while_patrick_runs(db, tmp_path, monkeypatch):
    size = db.stat().st_size
    monkeypatch.setattr(runtime, "server_processes", lambda: ["serveur"])
    out = run(cli.storage_app, ["vacuum", "--yes"])
    assert out.exit_code == 1 and "PATRICK est ouvert" in out.output and db.stat().st_size == size
    monkeypatch.setattr(runtime, "server_processes", list)
    for path in (tmp_path / "sauvegardes").iterdir():
        path.rename(path.with_name("patrick_backup_20200101_000000.db"))
    out = run(cli.storage_app, ["vacuum", "--yes"])
    assert out.exit_code == 1 and "pas de sauvegarde complète" in out.output and db.stat().st_size == size


def test_compaction_waits_for_a_running_backup(db, monkeypatch):
    # 25/12/2026 : « aucun programme ne tient la base » pendant que la sauvegarde de nuit la copiait.
    size = db.stat().st_size
    monkeypatch.setattr(runtime, "backup_running", lambda: True)
    seen = run(cli.storage_app, ["vacuum"])
    assert "KO  une sauvegarde de la base est en cours" in seen.output and "Relance avec --yes" not in seen.output
    out = run(cli.storage_app, ["vacuum", "--yes"])
    assert out.exit_code == 1 and "sauvegarde de la base est en cours" in out.output and db.stat().st_size == size


def test_a_table_that_lost_rows_is_reported(db, monkeypatch):
    counts = iter(({"run": 2}, {"run": 1}))
    monkeypatch.setattr(cli, "_table_counts", lambda _conn: next(counts))
    out = run(cli.storage_app, ["vacuum", "--yes"])
    assert out.exit_code == 1 and "run : 2 -> 1" in out.output


# ------------------------------------------------------------------------------------------------------------- IM44

def test_a_backup_is_restored_apart_and_the_live_base_never_moves(db, tmp_path):
    before = db.read_bytes()
    listed = run(cli.storage_app, ["restore-backup"])
    assert listed.exit_code == 0 and "patrick_backup_" in listed.output
    target = tmp_path / "consultation"
    out = run(cli.storage_app, ["restore-backup", "--to", str(target)])
    assert out.exit_code == 0, out.output
    for name in ("DB_PATH", "DATA_ROOT", "CACHE_ROOT", "FEATURE_CACHE_ROOT", "FEATURE_CACHE_SHARED_ROOT", "STORE_ROOT", "SETTINGS_PATH",
                 "SHORTCUTS_ROOT"):                                                          # rien du vrai PATRICK ne sert à la consultation
        assert Path(cli._apart_env(target / "patrick.db")[f"PATRICK_{name}"]).parent == target and f"$env:PATRICK_{name} = " in out.output
    assert "$env:PATRICK_LIVE_REFRESH = '0'" in out.output and "$env:PATRICK_NO_AUTO_WORKER = '1'" in out.output
    assert [p.name for p in target.iterdir()] == ["patrick.db"]
    conn = sqlite3.connect(target / "patrick.db")
    assert conn.execute("SELECT COUNT(*) FROM trial").fetchone()[0] == 8
    conn.close()
    assert db.read_bytes() == before


def test_a_restore_never_lands_on_the_live_base_nor_on_other_files(db, tmp_path):
    source = backup_verify.latest_backup()
    (tmp_path / "plein").mkdir()
    (tmp_path / "plein" / "a.txt").write_text("à moi")
    for folder in (db.parent, db.parent / "dedans", tmp_path, tmp_path / "plein"):
        with pytest.raises(backup_verify.RestoreRefused):
            backup_verify.restore_copy(source, folder, db)
    source.write_bytes(source.read_bytes()[:-4096])                                          # sauvegarde coupée
    with pytest.raises(backup_verify.RestoreRefused):
        backup_verify.restore_copy(source, tmp_path / "neuf", db)


# ------------------------------------------------------------------------------------------------------------- OP24

def test_an_archived_trial_reads_the_same_before_and_after_archiving(db):
    conn = trackdb.connect(str(db))
    try:
        trial = conn.execute("SELECT MIN(trial_id) FROM trial").fetchone()[0]
        conn.execute("UPDATE prediction SET y_pred = 2 WHERE trial_id = ? AND ts > '2026-02-10'", (trial,))
        conn.commit()
        before = frames.load_frame(conn, "r1", trial).df
        assert archive.archive_run(conn, "r1", top_k=2)["deleted"] > 0
        assert conn.execute("SELECT COUNT(*) FROM prediction WHERE trial_id = ? AND split = 'test'", (trial,)).fetchone()[0] == 0
        after = frames.load_frame(conn, "r1", trial).df
        pd.testing.assert_frame_equal(before, after)
        archive.archive_path("r1").write_bytes(b"abime")
        assert set(frames.load_frame(conn, "r1", trial).df["split"]) == {"holdout", "live"}
    finally:
        conn.close()


# ------------------------------------------------------------------------------------------------------------- OP25, OP26

def test_identical_models_are_found_by_content_not_by_name_or_size(tmp_path):
    for name, content in (("a", b"modele-1"), ("b", b"modele-1"), ("c", b"modele-2"), ("d", b"autre"), ("vide1", b""), ("vide2", b"")):
        (tmp_path / name).write_bytes(content)
    os.link(tmp_path / "a", tmp_path / "a_bis")                                              # second nom du même fichier : pas de place en trop
    groups = duplicate_files(sorted(tmp_path.iterdir()))
    assert [(size, [p.name for p in same]) for size, same in groups] == [(8, ["a", "b"])]


def test_unread_prices_are_listed_with_their_weight_and_stay_there(db):
    store = DataStore()
    index = pd.date_range("2026-01-01", periods=5, name="date")
    paths = {}
    for key in ("raw_AAA", "raw_BBB", "raw_CCC"):
        store.save(key, pd.DataFrame({"v": range(5)}, index=index).astype(float) + len(paths))
        paths[key] = Path(store.latest_entry(key)["path"])
    old = time.time() - 100 * 86400
    os.utime(paths["raw_AAA"], (old, old))
    os.utime(paths["raw_BBB"], (time.time(), old))                                           # écrit il y a longtemps, relu depuis
    rows = store_index.unread(store)
    assert [(r["key"], r["files"], r["bytes"]) for r in rows] == [("raw_AAA", 1, paths["raw_AAA"].stat().st_size)]
    out = run(cli.storage_app, ["unread-prices"])
    assert out.exit_code == 0 and "raw_AAA" in out.output and "Rien n'a été supprimé" in out.output
    assert all(p.exists() for p in paths.values())


def test_a_running_backup_forbids_compaction_and_pruning(tmp_path, monkeypatch):
    """CO5 : le compactage annonçait « OK » pendant une sauvegarde."""
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "patrick.db"))
    for name in ("worker_running", "nightly_running", "sync_running"):
        monkeypatch.setattr(runtime, name, lambda: False)
    monkeypatch.setattr(runtime, "backup_running", lambda: False)
    assert cli._why_not_now(in_nightly=False) is None
    monkeypatch.setattr(runtime, "backup_running", lambda: True)
    assert "sauvegarde" in cli._why_not_now(in_nightly=False)
    assert "sauvegarde" in cli._why_not_now(in_nightly=True)
    monkeypatch.setattr(runtime, "server_processes", list)
    checks, _ = cli._compact_checks(str(tmp_path / "patrick.db"))
    assert any(not ok and "sauvegarde de la base est en cours" in text for ok, text in checks)
