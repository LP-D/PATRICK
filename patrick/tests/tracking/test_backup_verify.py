"""A29 : une sauvegarde se restaure -- ouverte en lecture seule absolue, schéma et tables clés comparés à la base vivante."""
from __future__ import annotations

import sqlite3

import pytest

from patrick.tracking import backup_verify
from patrick.tracking import db as trackdb


def _live(tmp_path):
    conn = trackdb.connect(str(tmp_path / "patrick.db"))
    trackdb.upsert_snapshot(conn, "s", "h", None, None, None)
    trackdb.create_run(conn, "r1", target="AAPL", horizon=1, snapshot_id="s", config_json="{}", config_hash="c", git_sha="g", seed=1)
    tid = trackdb.create_trial(conn, "r1", "GLOBAL", "XGBoost", "none", 3, "shap")
    conn.execute("INSERT INTO prediction (trial_id, ts, split, y_pred) VALUES (?, '2026-01-02', 'live', 3)", (tid,))
    conn.commit()
    return conn


def _backup(live, folder, name="patrick_backup_20260101_000000.db"):
    folder.mkdir(exist_ok=True)
    dest = sqlite3.connect(folder / name)
    live.backup(dest)
    dest.close()
    return folder / name


def test_a_fresh_backup_passes_every_check_and_leaves_no_file_beside_it(tmp_path):
    live = _live(tmp_path)
    path = _backup(live, tmp_path / "backups")
    report = backup_verify.verify(path, live)
    assert report["ok"], report["checks"]
    assert {c["name"] for c in report["checks"]} >= {"complete", "schema", "table:run", "table:prediction", "tail"}
    assert sorted(p.name for p in (tmp_path / "backups").iterdir()) == [path.name]       # immutable : ni -wal ni -shm


def test_a_truncated_backup_or_one_that_lost_rows_fails(tmp_path):
    live = _live(tmp_path)
    path = _backup(live, tmp_path / "backups")
    data = path.read_bytes()
    bad = tmp_path / "backups" / "patrick_backup_20260102_000000.db"
    bad.write_bytes(data[: len(data) // 2])
    assert backup_verify.verify(bad, live)["ok"] is False
    live.execute("DELETE FROM prediction")
    live.commit()
    path2 = _backup(live, tmp_path / "b2")
    live.execute("INSERT INTO prediction (trial_id, ts, split, y_pred) SELECT trial_id, '2026-01-03', 'live', 3 FROM trial")
    live.commit()
    assert backup_verify.verify(path2, live)["ok"] is False                               # 0 prédiction dans la sauvegarde, 1 en vrai


def test_latest_backup_ignores_incomplete_files(tmp_path):
    live = _live(tmp_path)
    good = _backup(live, tmp_path / "backups", "patrick_backup_20260101_000000.db")
    (tmp_path / "backups" / "patrick_backup_20260105_000000.db").write_bytes(b"SQLite format 3\x00" + b"x" * 50)
    assert backup_verify.latest_backup(tmp_path / "backups") == good


@pytest.mark.parametrize("old_version", [1, 25, 50])
def test_an_old_backup_restores_then_migrates_to_the_latest_schema_with_its_rows(tmp_path, monkeypatch, old_version):
    """A42 (200 idées, 2026-12-09) : sauvegarder une base d'un ancien schéma, la restaurer (copie du fichier de sauvegarde à la place
    de la base) puis l'ouvrir : toutes les migrations passent et les lignes d'origine sont là."""
    import shutil

    from patrick.tracking import backup as backup_mod

    old_dir = tmp_path / "migrations_old"
    old_dir.mkdir()
    for script in sorted(trackdb.MIGRATIONS_DIR.glob("*.sql")):
        if int(script.name.split("_", 1)[0]) <= old_version:
            shutil.copy(script, old_dir / script.name)
    latest = max(int(p.name.split("_", 1)[0]) for p in trackdb.MIGRATIONS_DIR.glob("*.sql"))
    src = tmp_path / "old.db"
    monkeypatch.setattr(trackdb, "MIGRATIONS_DIR", old_dir)
    conn = trackdb.connect(str(src))
    assert conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0] == old_version
    conn.execute("INSERT INTO snapshot (snapshot_id, created_at, data_hash) VALUES ('s1', datetime('now'), 'h')")
    conn.execute("INSERT INTO run (run_id, target, horizon, snapshot_id, config_json, config_hash, git_sha, seed, lib_versions, status, "
                 "started_at) VALUES ('r1', '^GSPC', 1, 's1', '{}', 'x', 'x', 1, '{}', 'done', datetime('now'))")
    conn.commit()
    conn.close()
    monkeypatch.undo()

    saved = backup_mod.backup_database(str(src), str(tmp_path / "backups"))
    assert backup_mod.is_complete_backup(saved)
    restored = tmp_path / "restored.db"
    shutil.copy(saved, restored)
    conn = trackdb.connect(str(restored))
    try:
        assert conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0] == latest
        assert conn.execute("SELECT target, status FROM run WHERE run_id = 'r1'").fetchone() == ("^GSPC", "done")
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        conn.close()
    assert backup_verify.verify(restored, full=True)["ok"]                       # la base migrée passe les contrôles d'une sauvegarde


def test_a_backup_with_more_runs_than_the_live_base_is_fine(tmp_path):
    """15/12/2026 : le duel a supprimé 3 runs perdants après la copie ; la vérification criait « PROBLÈME »."""
    live = _live(tmp_path)
    trackdb.create_run(live, "r2", target="MSFT", horizon=1, snapshot_id="s", config_json="{}", config_hash="c", git_sha="g", seed=1)
    path = _backup(live, tmp_path / "backups")
    live.execute("DELETE FROM run WHERE run_id = 'r2'")
    live.commit()
    report = backup_verify.verify(path, live)
    assert report["ok"], report["checks"]


def test_the_prediction_table_is_not_counted_row_by_row(tmp_path, monkeypatch):
    """`COUNT(*)` sur des dizaines de millions de prédictions durait 22 min sur le disque D: ; seule sa dernière ligne est lue."""
    live = _live(tmp_path)
    path = _backup(live, tmp_path / "backups")
    seen: list[str] = []
    real = backup_verify._ro

    class Spy:
        def __init__(self, conn):
            self.conn = conn

        def execute(self, sql, *args):
            seen.append(sql)
            return self.conn.execute(sql, *args)

        def close(self):
            self.conn.close()

    monkeypatch.setattr(backup_verify, "_ro", lambda p: Spy(real(p)))
    report = backup_verify.verify(path, live)
    assert report["ok"], report["checks"]
    assert not [sql for sql in seen if "COUNT(*)" in sql and "prediction" in sql]
