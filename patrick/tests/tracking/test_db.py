from __future__ import annotations

import json
import os
import sqlite3
import threading

import pytest

from patrick.tracking import db


def test_connect_creates_db_with_wal_and_migrates(tmp_path):
    path = str(tmp_path / "patrick.db")
    conn = db.connect(path)

    assert os.path.exists(path)
    mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
    assert mode.lower() == "wal"
    fk = conn.execute("PRAGMA foreign_keys").fetchone()[0]
    assert fk == 1

    tables = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"snapshot", "run", "trial", "fold_metric", "baseline_metric",
            "prediction", "schema_version"}.issubset(tables)
    conn.close()


def test_migrate_is_idempotent(tmp_path):
    path = str(tmp_path / "patrick.db")
    conn1 = db.connect(path)
    version1 = conn1.execute("SELECT MAX(version) FROM schema_version").fetchone()[0]
    conn1.close()

    conn2 = db.connect(path)  # reconnecte, remigre -> ne doit rien casser
    version2 = conn2.execute("SELECT MAX(version) FROM schema_version").fetchone()[0]
    assert version1 == version2
    row_count = conn2.execute("SELECT count(*) FROM schema_version").fetchone()[0]
    n_migrations = len(list(db.MIGRATIONS_DIR.glob("*.sql")))
    assert row_count == n_migrations  # une ligne par migration, aucune rejouée deux fois
    conn2.close()


def test_migrate_tolerates_tables_created_under_a_prior_migration_numbering(tmp_path):
    """Real incident, not hypothetical: `0011_phase9_tracking.sql` was
    numbered `0010_phase9_tracking.sql` before an earlier renumbering
    (collision with this project's own `0010_dm_result_kind.sql`). A
    database that applied it under the old number has `phase9_snapshot`/
    `phase9_journal` on disk but no `schema_version` row recording version
    11 -- reproduced here by creating those tables directly and connecting
    to a schema_version stuck below 11, without ever running the actual
    migration script under either number."""
    path = str(tmp_path / "patrick.db")
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE schema_version (version INTEGER PRIMARY KEY, "
        "applied_at TEXT NOT NULL DEFAULT (datetime('now')))"
    )
    # Genuinely apply 0001..0009 (real scripts, not faked schema_version rows)
    # so dependent tables (e.g. `run`, `dm_result` from 0009) actually exist
    # -- migration 0010 rebuilds `dm_result` and would fail on a hollow fake.
    for script in sorted(db.MIGRATIONS_DIR.glob("*.sql")):
        version = int(script.name.split("_", 1)[0])
        if version >= 10:
            continue
        conn.executescript(script.read_text())
        conn.execute("INSERT INTO schema_version (version) VALUES (?)", (version,))
    conn.commit()
    conn.execute(
        "CREATE TABLE phase9_snapshot (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "snapshot_name TEXT NOT NULL, payload_json TEXT NOT NULL, "
        "created_at TEXT NOT NULL DEFAULT (datetime('now')))"
    )
    conn.execute(
        "CREATE TABLE phase9_journal (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "action TEXT NOT NULL, actor TEXT NOT NULL DEFAULT 'system', "
        "before_json TEXT, after_json TEXT, reason TEXT NOT NULL DEFAULT '', "
        "created_at TEXT NOT NULL DEFAULT (datetime('now')))"
    )
    conn.commit()
    conn.close()

    conn = db.connect(path)  # must not raise sqlite3.OperationalError: table phase9_snapshot already exists
    applied = {r[0] for r in conn.execute("SELECT version FROM schema_version")}
    n_migrations = len(list(db.MIGRATIONS_DIR.glob("*.sql")))
    assert applied == set(range(1, n_migrations + 1))  # every version now recorded, none skipped forever
    # dm_result went through its real 0010 rebuild (kind column present) --
    # not silently skipped just because phase9's table-existence check fired.
    cols = {r[1] for r in conn.execute("PRAGMA table_info(dm_result)")}
    assert "kind" in cols
    conn.close()


def test_migrate_skips_phase9_tables_individually_when_schema_version_stops_just_below_0011(tmp_path):
    """Isolated reproduction of the specific claim under investigation:
    `phase9_snapshot`/`phase9_journal` genuinely present on disk,
    `schema_version` capped at exactly 10 (the real-world value: this is
    the OLD phase9-as-0010 numbering, not the real 0010_dm_result_kind.sql,
    which never ran) -- deliberately narrower than
    `test_migrate_repairs_dm_result_kind_when_watermark_absorbed_it_under_old_phase9_numbering`
    below (which also asserts on dm_result/kind): this one only asserts on
    phase9 itself, so a regression there can't hide behind an unrelated
    dm_result assertion passing."""
    path = str(tmp_path / "patrick.db")
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE schema_version (version INTEGER PRIMARY KEY, "
        "applied_at TEXT NOT NULL DEFAULT (datetime('now')))"
    )
    for script in sorted(db.MIGRATIONS_DIR.glob("*.sql")):
        version = int(script.name.split("_", 1)[0])
        if version >= 10:
            continue
        conn.executescript(script.read_text())
        conn.execute("INSERT INTO schema_version (version) VALUES (?)", (version,))
    conn.execute(
        "CREATE TABLE phase9_snapshot (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "snapshot_name TEXT NOT NULL, payload_json TEXT NOT NULL, "
        "created_at TEXT NOT NULL DEFAULT (datetime('now')))"
    )
    conn.execute(
        "CREATE TABLE phase9_journal (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "action TEXT NOT NULL, actor TEXT NOT NULL DEFAULT 'system', "
        "before_json TEXT, after_json TEXT, reason TEXT NOT NULL DEFAULT '', "
        "created_at TEXT NOT NULL DEFAULT (datetime('now')))"
    )
    # A pre-existing row -- if the guard fails and 0011 re-runs its
    # CREATE TABLE, this row is either wiped (table recreated) or the
    # connect() call below raises before we even get to check.
    conn.execute(
        "INSERT INTO phase9_snapshot (snapshot_name, payload_json) VALUES ('pre-existing', '{}')"
    )
    conn.execute("INSERT INTO schema_version (version) VALUES (10)")
    conn.commit()
    conn.close()

    conn = db.connect(path)  # must not raise sqlite3.OperationalError: table phase9_snapshot already exists
    applied = {r[0] for r in conn.execute("SELECT version FROM schema_version")}
    assert 11 in applied  # phase9 recorded as applied, not skipped forever like dm_result_kind used to be
    names = conn.execute(
        "SELECT snapshot_name FROM phase9_snapshot ORDER BY id"
    ).fetchall()
    assert names == [("pre-existing",)]  # table left untouched, not recreated/wiped
    conn.close()


def test_migrate_reproduces_0011_crash_using_the_real_migration_sql_verbatim(tmp_path):
    """Same real-world scenario as the test above, but the phase9 tables are
    created by executing 0011_phase9_tracking.sql's actual file content
    (read straight from MIGRATIONS_DIR) rather than a hand-typed
    approximation -- eliminating any risk that a manually retyped CREATE
    TABLE subtly differs from the real migration text and hides a
    reproduction gap. Confirmed by direct comparison against the exact SQL
    reported from the real Windows database: byte-identical (ignoring
    comments) to this repository's 0011_phase9_tracking.sql.

    Result recorded here for the record: run against commit b043c5b (before
    the per-statement fix in PR #45) this test FAILS with exactly
    `sqlite3.OperationalError: table phase9_snapshot already exists` --
    confirming the crash reproduces with the real file content, not just a
    synthetic approximation. Run against this commit (after the fix), it
    PASSES."""
    path = str(tmp_path / "patrick.db")
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE schema_version (version INTEGER PRIMARY KEY, "
        "applied_at TEXT NOT NULL DEFAULT (datetime('now')))"
    )
    for script in sorted(db.MIGRATIONS_DIR.glob("*.sql")):
        version = int(script.name.split("_", 1)[0])
        if version >= 10:
            continue
        conn.executescript(script.read_text())
        conn.execute("INSERT INTO schema_version (version) VALUES (?)", (version,))
    # The real 0011 file, executed verbatim -- not retyped.
    conn.executescript((db.MIGRATIONS_DIR / "0011_phase9_tracking.sql").read_text())
    conn.execute("INSERT INTO schema_version (version) VALUES (10)")
    conn.commit()
    conn.close()

    conn = db.connect(path)  # real migrate(), real 0011 file content already applied on disk
    applied = {r[0] for r in conn.execute("SELECT version FROM schema_version")}
    assert 11 in applied
    conn.close()


def test_migrate_repairs_dm_result_kind_when_watermark_absorbed_it_under_old_phase9_numbering(tmp_path):
    """Distinct instance of the same renumbering fallout covered by the test
    above, but worse: here `schema_version` genuinely records version 10 --
    not for the real `0010_dm_result_kind.sql`, but for the OLD
    `phase9_tracking` content that used to be numbered 0010 before the
    renumbering to 0011. The watermark (`version <= current`) then skips the
    real 0010 forever, since 10 already "looks done" -- `dm_result` is left
    on its pre-migration shape (no `kind` column) with no path back, unless
    migration 0012 (`0012_dm_result_kind_repair.sql`) catches it."""
    path = str(tmp_path / "patrick.db")
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE schema_version (version INTEGER PRIMARY KEY, "
        "applied_at TEXT NOT NULL DEFAULT (datetime('now')))"
    )
    for script in sorted(db.MIGRATIONS_DIR.glob("*.sql")):
        version = int(script.name.split("_", 1)[0])
        if version >= 10:
            continue
        conn.executescript(script.read_text())
        conn.execute("INSERT INTO schema_version (version) VALUES (?)", (version,))
    conn.execute(
        "CREATE TABLE phase9_snapshot (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "snapshot_name TEXT NOT NULL, payload_json TEXT NOT NULL, "
        "created_at TEXT NOT NULL DEFAULT (datetime('now')))"
    )
    conn.execute(
        "CREATE TABLE phase9_journal (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "action TEXT NOT NULL, actor TEXT NOT NULL DEFAULT 'system', "
        "before_json TEXT, after_json TEXT, reason TEXT NOT NULL DEFAULT '', "
        "created_at TEXT NOT NULL DEFAULT (datetime('now')))"
    )
    # The row that makes this the exact real-world case: version 10 recorded
    # for the OLD phase9 content, not for dm_result_kind, which never ran.
    conn.execute("INSERT INTO schema_version (version) VALUES (10)")
    conn.commit()
    conn.close()

    conn = db.connect(path)  # must not raise, must not skip dm_result_kind's fix forever
    cols = {r[1] for r in conn.execute("PRAGMA table_info(dm_result)")}
    assert "kind" in cols
    applied = {r[0] for r in conn.execute("SELECT version FROM schema_version")}
    n_migrations = len(list(db.MIGRATIONS_DIR.glob("*.sql")))
    assert applied == set(range(1, n_migrations + 1))
    conn.close()


def test_migrate_concurrent_calls_on_fresh_db_do_not_raise(tmp_path):
    """Real incident (Sep 12, 2026, on a freshly provisioned preview DB):
    `run_manager.ensure_worker_running` spawns `patrick worker` as a
    subprocess sharing the SAME `PATRICK_DB_PATH` as the web process (see
    `default_db_path`'s docstring) -- both independently call
    `connect()` -> `migrate()` around the same time. On a BRAND NEW db file,
    `migrate()`'s `current` (the schema_version high-water mark) is read
    ONCE via a plain, non-locking SELECT before any writer has committed,
    AND `_run_migration_script`'s per-statement `_ddl_target_already_exists`
    check has the same check-then-act gap -- so a second connection racing
    the first can decide a table/version isn't there yet, block on the
    write lock, and by the time it wakes up the first connection has
    already created/inserted it: `sqlite3.OperationalError: table X already
    exists` or `sqlite3.IntegrityError` on the `schema_version` insert
    (several migrations -- 0002, 0007, 0008, 0010, 0012, 0013, 0017 --
    also contain non-idempotent ALTER/DROP/RENAME/INSERT statements, so a
    replayed migration is not merely redundant there either).

    Reproduced here with real threads (not sequential calls, which
    wouldn't race at all) racing `db.connect()` on the same fresh path via
    a `Barrier` to maximize the chance they all read stale state before any
    of them has committed. The file is pre-created and switched to WAL
    mode single-threaded, BEFORE the race starts: `connect()`'s own
    `PRAGMA journal_mode = WAL` on a brand new file is a separate,
    known SQLite hazard (needs an exclusive lock to change modes, raises
    its own `database is locked` under this same concurrency) that is
    unrelated to `migrate()` and out of scope for this fix -- isolating it
    out keeps this test targeted at the `migrate()` race under
    investigation instead of conflating it with a second, independent one."""
    path = str(tmp_path / "patrick.db")
    warm = sqlite3.connect(path)
    warm.execute("PRAGMA journal_mode = WAL")
    warm.close()

    n_threads = 8
    barrier = threading.Barrier(n_threads)
    errors: list[BaseException] = []

    def worker():
        try:
            barrier.wait()
            conn = db.connect(path)
            conn.close()
        except BaseException as exc:  # noqa: BLE001 -- thread boundary: every error is re-raised by the test
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(n_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors, f"migrate() raised under concurrency: {errors!r}"

    conn = db.connect(path)
    applied = {r[0] for r in conn.execute("SELECT version FROM schema_version")}
    n_migrations = len(list(db.MIGRATIONS_DIR.glob("*.sql")))
    assert applied == set(range(1, n_migrations + 1))  # every version applied exactly once
    conn.close()


def test_migrate_repair_is_a_noop_when_dm_result_already_has_kind_column(tmp_path):
    """The common, healthy case: 0010_dm_result_kind.sql already ran
    normally. Migration 0012 must not rebuild dm_result a second time --
    verified by writing a row through the real save_dm_result() (which
    depends on the (run_id, kind) PRIMARY KEY for its ON CONFLICT clause)
    and confirming it survives a reconnect/remigrate untouched."""
    path = str(tmp_path / "patrick.db")
    conn = db.connect(path)
    db.upsert_snapshot(conn, "snap1", "hash1", None, None, None)
    db.create_run(conn, "run1", "^VIX", 5, "snap1", "{}", "cfg1", "sha", 42)
    db.save_dm_result(conn, "run1", {"baseline": "BASELINE_majority", "dm_stat": 1.2, "p_value": 0.05}, sample="holdout")
    conn.close()

    conn = db.connect(path)  # reconnect/remigrate -- must not raise, must not touch dm_result
    row = conn.execute("SELECT baseline, kind FROM dm_result WHERE run_id = 'run1'").fetchone()
    assert row == ("BASELINE_majority", "class_specific")
    conn.close()


def test_full_write_path_snapshot_run_trial_fold_metric_prediction(tmp_path):
    conn = db.connect(str(tmp_path / "patrick.db"))

    db.upsert_snapshot(conn, "snap1", "hash1", n_tickers=10, n_fred_series=2, fred_source="api")
    db.create_run(conn, "run1", target="^VIX", horizon=5, snapshot_id="snap1",
                   config_json=json.dumps({"a": 1}), config_hash="cfg1",
                   git_sha="deadbeef", seed=42)
    trial_id = db.create_trial(conn, run_id="run1", regime="GLOBAL", algo="RandomForest",
                                sampler="SMOTE", n_features=8, selector="shap")
    assert isinstance(trial_id, int)

    db.add_fold_metrics(conn, trial_id, fold_index=1, split="test",
                         metrics={"F1_dir": 0.61, "Acc_dir": 0.6, "AUC_ovr_4cls": float("nan")})
    db.add_baseline_metrics(conn, "run1", baseline="BASELINE_majority", split="test",
                             metrics={"F1_dir": 0.33})
    db.add_predictions(conn, trial_id, fold_index=1, split="test",
                        ts=["2020-01-01", "2020-01-02"], y_true=[1, 0], y_pred=[1, 1],
                        y_proba=[0.7, 0.4])
    db.finish_run(conn, "run1", status="done", n_trials=1)

    fm = conn.execute("SELECT metric, value FROM fold_metric WHERE trial_id = ?",
                       (trial_id,)).fetchall()
    assert ("F1_dir", 0.61) in fm
    # la métrique NaN (AUC absent pour ce fold) ne doit pas polluer la table
    assert not any(m == "AUC_ovr_4cls" for m, _ in fm)

    bm = conn.execute("SELECT value FROM baseline_metric WHERE run_id='run1'").fetchall()
    assert bm == [(0.33,)]

    preds = conn.execute("SELECT ts, y_true, y_pred, y_proba FROM prediction "
                          "WHERE trial_id = ? ORDER BY ts", (trial_id,)).fetchall()
    assert preds == [("2020-01-01", 1.0, 1.0, 0.7), ("2020-01-02", 0.0, 1.0, 0.4)]

    run_row = conn.execute("SELECT status, n_trials, finished_at FROM run WHERE run_id='run1'").fetchone()
    assert run_row[0] == "done" and run_row[1] == 1 and run_row[2] is not None

    conn.close()


def test_trial_deletion_cascades_to_fold_metric_and_prediction(tmp_path):
    conn = db.connect(str(tmp_path / "patrick.db"))
    db.upsert_snapshot(conn, "snap1", "hash1", None, None, None)
    db.create_run(conn, "run1", "^VIX", 5, "snap1", "{}", "cfg1", "sha", 42)
    trial_id = db.create_trial(conn, "run1", "GLOBAL", "RandomForest", "SMOTE", 8, "shap")
    db.add_fold_metrics(conn, trial_id, 1, "test", {"F1_dir": 0.5})
    db.add_predictions(conn, trial_id, 1, "test", ["2020-01-01"], [1], [1])

    with conn:
        conn.execute("DELETE FROM trial WHERE trial_id = ?", (trial_id,))

    assert conn.execute("SELECT count(*) FROM fold_metric").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM prediction").fetchone()[0] == 0
    conn.close()


def test_run_requires_existing_snapshot_foreign_key(tmp_path):
    conn = db.connect(str(tmp_path / "patrick.db"))
    with pytest.raises(sqlite3.IntegrityError):
        db.create_run(conn, "run1", "^VIX", 5, "does_not_exist", "{}", "cfg1", "sha", 42)
    conn.close()


def test_library_versions_returns_valid_json():
    versions = json.loads(db.library_versions())
    assert "python" in versions
    assert "numpy" in versions


def test_current_git_sha_does_not_raise_outside_git_repo(tmp_path):
    sha = db.current_git_sha(cwd=str(tmp_path))
    assert isinstance(sha, str) and len(sha) > 0


def test_migration_0016_creates_run_phase_timing_table(tmp_path):
    conn = db.connect(str(tmp_path / "patrick.db"))
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "run_phase_timing" in tables
    conn.close()


def test_record_phase_timing_stores_one_row_per_call(tmp_path):
    conn = db.connect(str(tmp_path / "patrick.db"))
    db.upsert_snapshot(conn, "snap1", "hash1", None, None, None)
    db.create_run(conn, "run1", "^VIX", 5, "snap1", "{}", "cfg1", "sha", 42)

    db.record_phase_timing(conn, "run1", "ingestion", started_at=1000.0, finished_at=1012.5)

    rows = conn.execute(
        "SELECT run_id, phase, started_at, finished_at FROM run_phase_timing"
    ).fetchall()
    assert len(rows) == 1
    run_id, phase, started_at, finished_at = rows[0]
    assert run_id == "run1"
    assert phase == "ingestion"
    # Stored as the same UTC 'YYYY-MM-DD HH:MM:SS' string format datetime('now')
    # produces elsewhere in this schema (run.started_at etc.) -- epoch 1000.0 /
    # 1012.5 land on 1970-01-01, seconds truncated (no fractional precision,
    # matching every other timestamp column already in this database).
    assert started_at == "1970-01-01 00:16:40"
    assert finished_at == "1970-01-01 00:16:52"
    conn.close()


def test_record_phase_timing_allows_multiple_rows_for_same_run_and_phase(tmp_path):
    """tuning is called once per top-config -- a run_id can legitimately
    have more than one 'tuning' occurrence, unlike a PRIMARY KEY on
    (run_id, phase) would allow."""
    conn = db.connect(str(tmp_path / "patrick.db"))
    db.upsert_snapshot(conn, "snap1", "hash1", None, None, None)
    db.create_run(conn, "run1", "^VIX", 5, "snap1", "{}", "cfg1", "sha", 42)

    db.record_phase_timing(conn, "run1", "tuning", started_at=2000.0, finished_at=2100.0)
    db.record_phase_timing(conn, "run1", "tuning", started_at=2200.0, finished_at=2260.0)

    count = conn.execute(
        "SELECT COUNT(*) FROM run_phase_timing WHERE run_id = 'run1' AND phase = 'tuning'"
    ).fetchone()[0]
    assert count == 2
    conn.close()


def test_record_phase_timing_rejects_unknown_phase(tmp_path):
    conn = db.connect(str(tmp_path / "patrick.db"))
    db.upsert_snapshot(conn, "snap1", "hash1", None, None, None)
    db.create_run(conn, "run1", "^VIX", 5, "snap1", "{}", "cfg1", "sha", 42)
    with pytest.raises(sqlite3.IntegrityError):
        db.record_phase_timing(conn, "run1", "not_a_real_phase", started_at=0.0, finished_at=1.0)
    conn.close()


def test_record_phase_timing_accepts_stability_holdout_diagnostic_and_export(tmp_path):
    """Migration 0017 : le bucket "non instrumenté" (824s/34% mesurés sur le
    run GSPC du 25/08) regroupait stabilité, diagnostic holdout et export --
    ces trois phases doivent être acceptées par la même contrainte CHECK que
    ingestion/pool_construction/scan/tuning, pas une table séparée."""
    conn = db.connect(str(tmp_path / "patrick.db"))
    db.upsert_snapshot(conn, "snap1", "hash1", None, None, None)
    db.create_run(conn, "run1", "^VIX", 5, "snap1", "{}", "cfg1", "sha", 42)
    for phase in ("stability", "holdout_diagnostic", "export"):
        db.record_phase_timing(conn, "run1", phase, started_at=0.0, finished_at=1.0)
    rows = conn.execute("SELECT phase FROM run_phase_timing ORDER BY phase").fetchall()
    assert [r[0] for r in rows] == ["export", "holdout_diagnostic", "stability"]
    conn.close()


def test_record_phase_timing_cascades_on_run_delete(tmp_path):
    conn = db.connect(str(tmp_path / "patrick.db"))
    db.upsert_snapshot(conn, "snap1", "hash1", None, None, None)
    db.create_run(conn, "run1", "^VIX", 5, "snap1", "{}", "cfg1", "sha", 42)
    db.record_phase_timing(conn, "run1", "scan", started_at=0.0, finished_at=1.0)

    with conn:
        conn.execute("DELETE FROM run WHERE run_id = 'run1'")

    assert conn.execute("SELECT count(*) FROM run_phase_timing").fetchone()[0] == 0
    conn.close()


def test_add_column_migration_is_skipped_when_the_column_exists(tmp_path):
    """A migration re-run on a partially migrated base (schema_version row
    lost) must not fail on `ALTER TABLE ... ADD COLUMN` -- same contract as
    the CREATE TABLE/INDEX skip. Found with migration 0022 (dm_result.sample)."""
    path = str(tmp_path / "p.db")
    conn = db.connect(path)
    with conn:
        conn.execute("DELETE FROM schema_version WHERE version >= 22")
    conn.close()
    conn = db.connect(path)
    cols = [r[1] for r in conn.execute("PRAGMA table_info(dm_result)")]
    assert cols.count("sample") == 1 and cols.count("n_obs") == 1
    assert 22 in {r[0] for r in conn.execute("SELECT version FROM schema_version")}


def test_migration_numbers_are_unique():
    """Deux sessions qui ajoutent chacune « la prochaine » migration produisent le même numéro : la base enregistre la
    première, la seconde est sautée ou fait échouer toutes les connexions (arrivé le 14/10 entre 0032_live_bar_final et
    le partage des fonds). On renumérote la dernière arrivée après `git pull --rebase`."""
    by_number: dict[int, list[str]] = {}
    for script in db.MIGRATIONS_DIR.glob("*.sql"):
        by_number.setdefault(int(script.name.split("_", 1)[0]), []).append(script.name)
    assert {n: names for n, names in by_number.items() if len(names) > 1} == {}


# -- statistiques du planificateur SQLite (le lot « runs conseillés » prenait 40 s par run, faute de sqlite_stat1) -----

def _prediction_rows(conn, n):
    conn.executemany("INSERT INTO prediction(trial_id, ts, split, y_pred, path_id) VALUES (1, ?, 'test', 0, ?)",
                     ((f"2020-01-01T{i}", i) for i in range(n)))


def test_small_database_keeps_no_planner_stats(tmp_path):
    path = str(tmp_path / "small.db")
    conn = db.connect(path)
    assert db.ensure_planner_stats(conn, path + "-x") is False
    assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'sqlite_stat1'").fetchone()
    conn.close()


def test_big_prediction_table_gets_planner_stats_once(tmp_path, monkeypatch):
    path = str(tmp_path / "big.db")
    conn = db.connect(path)
    conn.execute("PRAGMA foreign_keys = OFF")
    monkeypatch.setattr(db, "PLANNER_STATS_MIN_ROWS", 50)
    _prediction_rows(conn, 200)
    conn.commit()
    assert db.ensure_planner_stats(conn, path + "-big") is True
    assert conn.execute("SELECT 1 FROM sqlite_stat1 WHERE tbl = 'prediction' LIMIT 1").fetchone()
    assert db.ensure_planner_stats(conn, path + "-big") is False              # une seule fois par processus et par fichier
    assert db.ensure_planner_stats(conn, path + "-big2") is False             # déjà analysée : rien à refaire
    conn.close()


REAL_STATS = [("prediction", "idx_pred_path", "24695424 1001"), ("prediction", "idx_pred_split", "33119060 1001 30"),
              ("prediction", "sqlite_autoindex_prediction_1", "58124700 1001 1 1")]          # vraie base, 08/12/2026


def _plan(conn, sql):
    return " | ".join(r[3] for r in conn.execute("EXPLAIN QUERY PLAN " + sql))


def test_the_split_statistic_capped_by_sampling_is_made_realistic(tmp_path):
    path = str(tmp_path / "stats.db")
    conn = db.connect(path)
    conn.execute("ANALYZE sqlite_schema")
    conn.execute("DELETE FROM sqlite_stat1 WHERE tbl = 'prediction'")
    conn.executemany("INSERT INTO sqlite_stat1 (tbl, idx, stat) VALUES (?, ?, ?)", REAL_STATS)
    conn.commit()
    conn.execute("ANALYZE sqlite_schema")
    per_trial = "SELECT ts FROM prediction WHERE trial_id = 1 AND split = 'live'"
    assert "idx_pred_split" in _plan(conn, per_trial)                  # le mauvais plan, avec les statistiques échantillonnées
    assert db.realistic_split_stat(conn) is True
    stat = conn.execute("SELECT stat FROM sqlite_stat1 WHERE idx = 'idx_pred_split'").fetchone()[0]
    assert stat == f"33119060 {33119060 // db.SPLIT_VALUES_ESTIMATE} 30"
    for sql in (per_trial, "SELECT y_true, y_pred FROM prediction WHERE trial_id = 1 AND split = 'test' AND y_true IS NOT NULL",
                "SELECT MAX(ts) FROM prediction WHERE trial_id = 1 AND split = 'live'",
                "SELECT y_pred FROM prediction WHERE trial_id = 1 AND split = 'holdout' AND path_id = -1 ORDER BY ts"):
        assert "sqlite_autoindex_prediction_1" in _plan(conn, sql), sql
    assert "idx_pred_split" in _plan(conn, "SELECT COUNT(*) FROM prediction WHERE split = 'live'")   # `split` seul : l'index sert toujours
    assert db.realistic_split_stat(conn) is False                       # déjà réaliste : rien à changer
    conn.close()


def test_planner_stats_failure_is_silent(tmp_path, monkeypatch):
    path = str(tmp_path / "ro.db")
    conn = db.connect(path)
    conn.execute("PRAGMA foreign_keys = OFF")
    monkeypatch.setattr(db, "PLANNER_STATS_MIN_ROWS", 10)
    _prediction_rows(conn, 50)
    conn.commit()
    conn.close()
    ro = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    assert db.ensure_planner_stats(ro, path + "-ro") is False                 # base en lecture seule : pas d'exception
    ro.close()


def test_evaluation_sizes_reads_the_primary_key_index(tmp_path):
    """`+split` : sans lui, SQLite lit `idx_pred_split` (tous les essais) au lieu de `trial_id = ?`."""
    from patrick.tracking import history

    conn = db.connect(str(tmp_path / "plan.db"))
    conn.execute("PRAGMA foreign_keys = OFF")
    rows = [(1, f"2020-01-{i + 1:02d}", "test", 0.0, i) for i in range(5)] + [(1, "2021-01-01", "holdout", 0.0, 9), (2, "2020-01-01", "test", 0.0, 0)]
    conn.executemany("INSERT INTO prediction(trial_id, ts, split, y_pred, path_id) VALUES (?, ?, ?, ?, ?)", rows)
    sizes = history.evaluation_sizes(conn, 1, horizon=5)
    assert sizes["test"]["n"] == 5 and sizes["holdout"]["n"] == 1
    plan = " ".join(r[3] for r in conn.execute(
        "EXPLAIN QUERY PLAN SELECT split, COUNT(*) FROM prediction WHERE trial_id = 1 AND +split IN ('test', 'holdout') GROUP BY split"))
    assert "idx_pred_split" not in plan
    conn.close()


def test_missing_migration_column_is_recreated(tmp_path):
    """Base en version 50 sans `fund_strategy.updated_at` (migration 0033 jamais passée) : `connect` la recrée et reprend `created_at`."""
    path = str(tmp_path / "drift.db")
    conn = db.connect(path)
    conn.execute("INSERT INTO fund_strategy(strategy_id, name, wrapper, base_currency, initial_capital, opened_on, created_at) "
                 "VALUES ('s1', 'x', 'CTO', 'EUR', 1000, '2026-01-01', '2026-01-02')")
    conn.commit()
    conn.execute("ALTER TABLE fund_strategy DROP COLUMN updated_at")
    conn.commit()
    conn.close()

    db._DRIFT_CHECKED.discard(path)
    conn = db.connect(path)
    assert "updated_at" in [r[1] for r in conn.execute("PRAGMA table_info(fund_strategy)")]
    assert conn.execute("SELECT updated_at FROM fund_strategy").fetchone()[0] == "2026-01-02"
    assert db.repair_schema_drift(conn, path) == []                       # déjà contrôlée : rien à refaire
    conn.close()


def test_missing_migration_table_is_recreated(tmp_path):
    """Base en version 51 sans la table `fund_deleted` (migration 0033 jamais passée, numéro pris par une autre migration le 14/10) :
    `connect` la recrée, vide, et la suppression d'une stratégie y laisse sa trace."""
    path = str(tmp_path / "drift_table.db")
    conn = db.connect(path)
    conn.execute("DROP TABLE fund_deleted")
    conn.commit()
    assert conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0] >= 33      # la version dit pourtant « appliquée »
    conn.close()

    db._DRIFT_CHECKED.discard(path)
    conn = db.connect(path)
    assert [r[1] for r in conn.execute("PRAGMA table_info(fund_deleted)")] == ["strategy_id", "deleted_at"]
    assert conn.execute("SELECT COUNT(*) FROM fund_deleted").fetchone()[0] == 0
    conn.execute("INSERT INTO fund_deleted(strategy_id, deleted_at) VALUES ('s1', '2026-11-14')")
    conn.commit()
    assert db.repair_schema_drift(conn, path) == []                       # déjà contrôlée : rien à refaire
    conn.close()

    db._DRIFT_CHECKED.discard(path)
    conn = db.connect(path)                                               # base saine : la trace existante n'est pas touchée
    assert conn.execute("SELECT strategy_id FROM fund_deleted").fetchall() == [("s1",)]
    conn.close()


def test_dm_result_stores_the_one_sided_better_p_value_next_to_the_two_sided_one(tmp_path):
    conn = db.connect(str(tmp_path / "patrick.db"))
    db.upsert_snapshot(conn, "s", "h", None, None, None)
    db.create_run(conn, "r", "^VIX", 5, "s", "{}", "cfg", "sha", 42)
    db.save_dm_result(conn, "r", {"baseline": "persistence", "dm_stat": -2.0, "p_value": 0.04}, sample="holdout")
    db.save_dm_result(conn, "r", {"baseline": "persistence", "dm_stat": 2.0, "p_value": 0.04}, kind="common", sample="holdout")
    rows = dict(conn.execute("SELECT kind, p_value_better FROM dm_result WHERE run_id = 'r'").fetchall())
    assert rows == {"class_specific": 0.02, "common": 0.98}
    conn.close()
