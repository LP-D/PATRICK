"""SQLite persistence for runs (Phase 1) — one row per trial (`trial`), not
just the winner, to later allow computing statistical validity (Deflated
Sharpe, PBO — Phase 2) which needs to know how many configurations were
actually tested.

Local single-user project: no Redis/Postgres/service — SQLite (WAL, one
file) + numbered SQL migrations (no Alembic, this project does not go
through SQLAlchemy).
"""
from __future__ import annotations

import contextlib
import datetime
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
import zlib
from importlib import metadata as importlib_metadata
from pathlib import Path

from patrick.core import paths, request_timing
from patrick.core.numeric import finite_or_none, is_nan
from patrick.tracking.manifest import launch_manifest
from patrick.validation.diebold_mariano import one_sided_better_p

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"

_CREATE_TABLE_RE = re.compile(r"^\s*CREATE TABLE\s+(?:IF NOT EXISTS\s+)?[\"'`]?(\w+)[\"'`]?", re.IGNORECASE)
_CREATE_INDEX_RE = re.compile(
    r"^\s*CREATE\s+(?:UNIQUE\s+)?INDEX\s+(?:IF NOT EXISTS\s+)?[\"'`]?(\w+)[\"'`]?", re.IGNORECASE)
_ADD_COLUMN_RE = re.compile(r"^\s*ALTER\s+TABLE\s+[\"'`]?(\w+)[\"'`]?\s+ADD\s+COLUMN\s+[\"'`]?(\w+)", re.IGNORECASE)


def default_db_path() -> str:
    """Read from the environment on EVERY call (not a constant frozen at
    import time): `patrick worker`, launched as a separate process by
    `run_manager.ensure_worker_running`, must share the same database as the
    web process that spawned it (environment inheritance via
    `subprocess.Popen`) without needing to pass the path as a CLI argument
    — and tests must be able to isolate each run on a `tmp_path` by setting
    `PATRICK_DB_PATH` before calling `connect()`, which a parameter default
    (evaluated once at module import) would not allow."""
    return paths.db_path()


_TRACKED_LIBS = (
    "numpy", "pandas", "scikit-learn", "xgboost", "lightgbm", "catboost",
    "imbalanced-learn", "shap", "optuna", "pydantic", "arch", "pykalman", "hmmlearn",
)


def connect(path: str | None = None) -> sqlite3.Connection:
    path = path or default_db_path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    conn = sqlite3.connect(path, timeout=30.0, factory=request_timing.connection_class())
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA foreign_keys = ON")
    # 30s, not 5s: a writer holding the lock a few seconds (a second worker,
    # a manual cleanup, a backup) must delay a multi-hour run, not kill it
    # with "database is locked" (2026-09-27: GSPC_62 and HO_PA_1 lost that way).
    conn.execute("PRAGMA busy_timeout = 30000")
    # WAL + NORMAL: a power cut can lose the last commits but never corrupts the file, and the scan no longer pays an
    # fsync per commit. 64 MB of page cache (2 MB by default) and a 256 MB memory map for a ~30 GB database.
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA cache_size = -65536")
    conn.execute("PRAGMA mmap_size = 268435456")
    if not _schema_is_current(conn):
        migrate(conn)
    repair_schema_drift(conn, path)
    ensure_planner_stats(conn, path)
    return conn


# Colonnes que `schema_version` donne pour appliquées mais que certaines bases n'ont pas (constaté le 07/11/2026 sur la base réelle, version 50 :
# `fund_strategy.updated_at` de la migration 0033 absente, d'où `POST /api/fund/strategies` en 500 et le report des fonds de l'autre PC en échec).
# Chaque entrée : (table, colonne, instructions à rejouer, dans l'ordre, quand la colonne manque).
_COLUMN_REPAIRS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("fund_strategy", "updated_at", ("ALTER TABLE fund_strategy ADD COLUMN updated_at TEXT",
                                      "UPDATE fund_strategy SET updated_at = created_at WHERE updated_at IS NULL")),
    ("fund_strategy", "category", ("ALTER TABLE fund_strategy ADD COLUMN category TEXT NOT NULL DEFAULT 'quant'",)),
    ("fund_strategy", "fee_flat", ("ALTER TABLE fund_strategy ADD COLUMN fee_flat REAL",)),
    # Migration 0075 : jouée après une 0076 ou une 0077 (six branches ouvertes le 23/12/2026), elle serait sautée sans bruit.
    ("fund_strategy", "impact_coef", ("ALTER TABLE fund_strategy ADD COLUMN impact_coef REAL",)),
    ("fund_strategy", "study_json", ("ALTER TABLE fund_strategy ADD COLUMN study_json TEXT",)),
)
# Tables de la même migration 0033 (`fund_share`), absentes de la même façon (constaté le 14/11/2026 sur le 2e PC, version 51) : le 14/10 deux migrations
# portaient le numéro 0033 (`live_ref_price` est passée en 0034), et une base qui avait noté « 33 » pour l'ancienne n'a jamais joué `fund_share`.
# Sans `fund_deleted`, la fusion des fonds entre PC échoue à chaque passage (« no such table: fund_deleted »).
# Chaque entrée : (table, table qui doit exister pour que la réparation ait un sens, instruction de création).
_TABLE_REPAIRS: tuple[tuple[str, str, str], ...] = (
    ("fund_deleted", "fund_strategy", ("CREATE TABLE IF NOT EXISTS fund_deleted ("
                                        "strategy_id TEXT PRIMARY KEY, deleted_at TEXT NOT NULL)")),
    ("fund_request", "fund_strategy", (                                                     # migration 0075, même raison que ci-dessus
        "CREATE TABLE IF NOT EXISTS fund_request (strategy_id TEXT NOT NULL REFERENCES fund_strategy(strategy_id) ON DELETE CASCADE, "
        "request_key TEXT NOT NULL, digest TEXT NOT NULL, response_json TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT (datetime('now')), "
        "PRIMARY KEY (strategy_id, request_key))")),
    ("wealth_corporate_action", "wealth_account", (
        "CREATE TABLE IF NOT EXISTS wealth_corporate_action (uid TEXT PRIMARY KEY, "
        "account_id TEXT NOT NULL REFERENCES wealth_account(account_id) ON DELETE CASCADE, ts TEXT NOT NULL, "
        "kind TEXT NOT NULL CHECK (kind IN ('rename', 'merger', 'spinoff', 'split')), symbol TEXT NOT NULL, new_symbol TEXT, "
        "ratio REAL NOT NULL DEFAULT 1 CHECK (ratio > 0), cost_share REAL NOT NULL DEFAULT 0 CHECK (cost_share >= 0 AND cost_share <= 1), "
        "cash_per_share REAL NOT NULL DEFAULT 0 CHECK (cash_per_share >= 0), note TEXT, "
        "created_at TEXT NOT NULL DEFAULT (datetime('now')), updated_at TEXT NOT NULL)")),
)
_DRIFT_CHECKED: set[str] = set()


def repair_schema_drift(conn: sqlite3.Connection, path: str) -> list[str]:
    """Recrée les colonnes de `_COLUMN_REPAIRS` et les tables de `_TABLE_REPAIRS` absentes d'une base dont la version de schéma est pourtant à jour ;
    renvoie `table.colonne` (ou `table`) de celles qui ont été recréées. Une fois par processus et par fichier ; une base verrouillée ou en lecture seule
    est laissée telle quelle."""
    if path in _DRIFT_CHECKED:
        return []
    _DRIFT_CHECKED.add(path)
    repaired: list[str] = []
    try:
        for table, column, statements in _COLUMN_REPAIRS:
            columns = [row[1] for row in conn.execute(f"PRAGMA table_info({table})")]
            if columns and column not in columns:
                for statement in statements:
                    conn.execute(statement)
                repaired.append(f"{table}.{column}")
        for table, anchor, statement in _TABLE_REPAIRS:
            present = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name IN (?, ?)", (table, anchor))}
            if anchor in present and table not in present:
                conn.execute(statement)
                repaired.append(table)
        if repaired:
            conn.commit()
    except sqlite3.Error:
        conn.rollback()
        return []
    return repaired


_STATS_CHECKED: set[str] = set()
PLANNER_STATS_MIN_ROWS = 1_000_000


def ensure_planner_stats(conn: sqlite3.Connection, path: str) -> bool:
    """Donne à SQLite des statistiques (`sqlite_stat1`) sur une grosse base, une fois par processus et par fichier ; True si elles ont été calculées ici.

    Sans elles, toute requête `WHERE trial_id = ? AND split = '…'` sur `prediction` choisit `idx_pred_split` (toutes les lignes d'un échantillon pour
    tous les essais) au lieu de la clé primaire : 190 s mesurées le 07/11/2026 sur 71 Go (0,03 s avec l'autre index), et le lot « runs conseillés »
    n'en finissait plus. `ANALYZE` échantillonné (`analysis_limit`) prend moins d'une seconde. Les petites bases (tests, première utilisation) sont
    laissées telles quelles : le coût d'un mauvais plan y est nul, et elles ne gagnent pas une table `sqlite_stat1`."""
    if path in _STATS_CHECKED:
        return False
    _STATS_CHECKED.add(path)
    try:
        if conn.execute("SELECT COALESCE(MAX(rowid), 0) FROM prediction").fetchone()[0] < PLANNER_STATS_MIN_ROWS:
            return False
        try:
            if conn.execute("SELECT 1 FROM sqlite_stat1 WHERE tbl = 'prediction' LIMIT 1").fetchone():
                realistic_split_stat(conn)     # statistiques d'avant le correctif du 08/12 : corrigées une fois
                return False
        except sqlite3.OperationalError:       # pas de table sqlite_stat1 : jamais analysée
            pass
        conn.execute("PRAGMA analysis_limit = 1000")
        conn.execute("ANALYZE")
        conn.execute("PRAGMA analysis_limit = 0")
        conn.commit()
        realistic_split_stat(conn)
        return True
    except sqlite3.Error:                      # base verrouillée ou en lecture seule : les requêtes restent correctes, juste plus lentes
        return False


SPLIT_VALUES_ESTIMATE = 8          # test, holdout, live, test_path, scan, shadow... : ordre de grandeur des valeurs distinctes de `split`


def realistic_split_stat(conn: sqlite3.Connection) -> bool:
    """Corrige la ligne de `idx_pred_split` dans `sqlite_stat1` ; True si elle a été changée.

    `ANALYZE` échantillonné (`analysis_limit`) plafonne à ~1 000 le nombre de lignes par valeur de `split` : la vraie base disait
    « 33 119 060 lignes, 1 001 par échantillon » (08/12/2026), soit autant qu'un essai par la clé primaire. Sur une égalité, le moindre
    changement du schéma (4 colonnes de probabilités, migration 0066) faisait basculer SQLite vers `idx_pred_split` pour une dizaine
    de requêtes `WHERE trial_id = ? AND split = ...` : tout un échantillon parcouru au lieu des lignes d'un essai. On remet au moins
    `lignes / SPLIT_VALUES_ESTIMATE` par valeur (le vrai ordre de grandeur), puis on recharge les statistiques ; une requête sur
    `split` seul garde cet index, il reste bien plus sélectif qu'un parcours complet."""
    try:
        row = conn.execute("SELECT stat FROM sqlite_stat1 WHERE tbl = 'prediction' AND idx = 'idx_pred_split'").fetchone()
        if row is None:
            return False
        parts = str(row[0]).split()
        if len(parts) < 2 or not (parts[0].isdigit() and parts[1].isdigit()):
            return False
        floor = int(parts[0]) // SPLIT_VALUES_ESTIMATE
        if int(parts[1]) >= floor:
            return False
        parts[1] = str(floor)
        conn.execute("UPDATE sqlite_stat1 SET stat = ? WHERE tbl = 'prediction' AND idx = 'idx_pred_split'", (" ".join(parts),))
        conn.commit()
        conn.execute("ANALYZE sqlite_schema")          # recharge les statistiques dans la connexion
        return True
    except sqlite3.Error:
        return False


def _latest_migration_version() -> int:
    return max((int(script.name.split("_", 1)[0]) for script in MIGRATIONS_DIR.glob("*.sql")), default=0)


# Des lots menés en parallèle réservent leurs numéros d'avance (0075, 0076, 0077) et arrivent dans `main` dans le désordre. Au-dessus de ce
# numéro, une migration absente de `schema_version` est jouée même si une plus récente l'a déjà été ; avant, elle était sautée pour toujours.
_ORDERED_UP_TO = 74


def _pending_versions(conn: sqlite3.Connection, versions: list[int]) -> list[int]:
    applied = {v for (v,) in conn.execute("SELECT version FROM schema_version")}
    current = max(applied, default=0)
    return [v for v in versions if v > current or (v > _ORDERED_UP_TO and v not in applied)]


def _migration_versions() -> list[int]:
    return sorted(int(script.name.split("_", 1)[0]) for script in MIGRATIONS_DIR.glob("*.sql"))


def _schema_is_current(conn: sqlite3.Connection) -> bool:
    """True when `schema_version` already holds every migration. A plain read in WAL: it never takes the write
    lock, whereas `migrate()` opens with `BEGIN IMMEDIATE` -- every page of the web app (79 `connect()` calls) used to
    queue behind a running worker's write transaction for up to `busy_timeout`. `migrate()` itself is unchanged and
    still serialises the connections that really have something to apply."""
    try:
        return not _pending_versions(conn, _migration_versions())
    except sqlite3.OperationalError:               # no schema_version table yet: a brand new database
        return False


def _split_statements(sql: str) -> list[str]:
    """Split a migration script into individual statements. Migrations here
    are plain DDL/DML with no semicolons inside string literals (verified
    across all current scripts), so a split on ';' is enough once `--` line
    comments are stripped first -- otherwise a semicolon inside a French
    comment (this project's migration headers are prose, not just code)
    could be mistaken for a statement terminator."""
    stripped_lines = []
    for line in sql.splitlines():
        comment_at = line.find("--")
        stripped_lines.append(line[:comment_at] if comment_at != -1 else line)
    return [s.strip() for s in "\n".join(stripped_lines).split(";") if s.strip()]


def _ddl_target_already_exists(conn: sqlite3.Connection, statement: str) -> bool:
    """True if `statement` is a bare `CREATE TABLE`/`CREATE INDEX` (no
    `IF NOT EXISTS`) whose target already exists in the database -- the
    only two DDL forms in these migrations that raise `OperationalError` on
    a repeat run. Checked per statement at execution time rather than
    classifying a whole script upfront as "safe to skip entirely": a real
    incident (`0011_phase9_tracking.sql`, renumbered from 0010 after a
    collision with this project's own `0010_dm_result_kind.sql`) showed
    that decision is only as reliable as whatever inspects the script's
    content, and a per-statement check needs no such inspection to be
    correct -- it just asks SQLite whether the object is already there.
    Anything else (INSERT/DROP/RENAME/ALTER, or a statement that already
    spells out IF NOT EXISTS) runs unconditionally; a migration that isn't
    naturally safe to partially re-run this way (like 0010/0012's table
    rebuild) is excluded upstream via `_CUSTOM_IDEMPOTENCY_CHECKS` instead."""
    for pattern, obj_type in ((_CREATE_TABLE_RE, "table"), (_CREATE_INDEX_RE, "index")):
        m = pattern.match(statement)
        if m and "IF NOT EXISTS" not in statement[:m.end()].upper():
            row = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = ? AND name = ?",
                (obj_type, m.group(1)),
            ).fetchone()
            return row is not None
    m = _ADD_COLUMN_RE.match(statement)
    if m:
        # ALTER TABLE ... ADD COLUMN is not idempotent in SQLite either: a
        # re-run on a partially migrated base (the case this runner exists
        # for) must skip a column that is already there.
        columns = {row[1] for row in conn.execute(f"PRAGMA table_info({m.group(1)})")}
        return m.group(2) in columns
    return False


def _run_migration_script(conn: sqlite3.Connection, sql: str) -> None:
    """Runs a migration script statement by statement (instead of a single
    `executescript()` call) so a `CREATE TABLE`/`CREATE INDEX` whose target
    already exists is skipped individually, without needing to decide
    upfront whether the whole script is "safe" to skip."""
    for statement in _split_statements(sql):
        if _ddl_target_already_exists(conn, statement):
            continue
        conn.execute(statement)


def _dm_result_already_has_kind(conn: sqlite3.Connection) -> bool:
    """True if `dm_result` already has its `kind` column. Guards migration
    0012 (`0012_dm_result_kind_repair.sql`, a byte-for-byte replay of
    `0010_dm_result_kind.sql`'s table rebuild) against re-running on a
    database where 0010 already applied normally -- unlike
    `_ddl_target_already_exists`'s per-statement check, "does dm_result_new
    exist" would not work here, since that table is transient (renamed away
    within the same script) and never lingers on disk either way."""
    cols = {row[1] for row in conn.execute("PRAGMA table_info(dm_result)")}
    return "kind" in cols


# Per-version idempotency overrides for migrations whose real effect isn't
# expressible as "each individual CREATE TABLE/INDEX target already exists"
# (`_ddl_target_already_exists`, checked per statement in
# `_run_migration_script`) -- e.g. an ALTER-equivalent table rebuild, where
# skipping only some of its statements would leave the table half-migrated.
# Keyed by version so it stays opt-in per migration rather than a guess
# applied to every script.
_CUSTOM_IDEMPOTENCY_CHECKS = {12: _dm_result_already_has_kind}


def migrate(conn: sqlite3.Connection) -> None:
    """Two connections (e.g. the web process and the `patrick worker`
    subprocess it spawns, sharing one `PATRICK_DB_PATH` -- see
    `default_db_path`'s docstring) can call this around the same time on a
    brand new db. A plain `SELECT MAX(version)` before applying anything
    would let both read `current = 0` before either has committed, so both
    replay the same migrations -- several of which (0002, 0007, 0008, 0010,
    0012, 0013, 0017) contain non-idempotent ALTER/DROP/RENAME/INSERT
    statements, not just re-runnable `CREATE TABLE IF NOT EXISTS`. `BEGIN
    IMMEDIATE` acquires the write lock up front (instead of only once a
    write statement is reached), so a racing connection blocks here --
    `busy_timeout` (set by `connect()` before calling this) makes it wait
    rather than error -- and re-reads `current` already caught up once
    unblocked, rather than redoing what the first connection just applied.
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_version ("
        "version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT (datetime('now')))"
    )
    conn.execute("BEGIN IMMEDIATE")
    try:
        pending = set(_pending_versions(conn, _migration_versions()))

        scripts = sorted(MIGRATIONS_DIR.glob("*.sql"))
        for script in scripts:
            version = int(script.name.split("_", 1)[0])
            if version not in pending:
                continue
            custom_check = _CUSTOM_IDEMPOTENCY_CHECKS.get(version)
            if custom_check is not None and custom_check(conn):
                conn.execute("INSERT INTO schema_version (version) VALUES (?)", (version,))
                continue
            _run_migration_script(conn, script.read_text())
            conn.execute("INSERT INTO schema_version (version) VALUES (?)", (version,))
    except BaseException:
        conn.rollback()
        raise
    else:
        conn.commit()


def library_versions() -> str:
    """JSON {lib: version} of the main dependencies — see Phase 1.6
    (reproducibility). `importlib.metadata` (stdlib): no dependency added
    just for this."""
    versions = {"python": sys.version.split()[0]}
    for lib in _TRACKED_LIBS:
        try:
            versions[lib] = importlib_metadata.version(lib)
        except importlib_metadata.PackageNotFoundError:
            pass
    return json.dumps(versions, sort_keys=True)


def current_git_sha(cwd: str | None = None) -> str:
    """Git SHA of the current HEAD — "unknown" (no exception) if the run runs
    outside a git repo or with no git binary available: reproducibility
    suffers but this must never crash a run."""
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=cwd, capture_output=True,
            text=True, timeout=5, check=True,
        )
        return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"


# ---------------------------------------------------------------------------
# CRUD — one function per write table, all idempotent/explicit about their
# parameters rather than taking untyped dicts.
# ---------------------------------------------------------------------------

def upsert_snapshot(conn: sqlite3.Connection, snapshot_id: str, data_hash: str,
                     n_tickers: int | None, n_fred_series: int | None,
                     fred_source: str | None) -> None:
    with conn:
        conn.execute(
            "INSERT INTO snapshot (snapshot_id, created_at, data_hash, n_tickers, "
            "n_fred_series, fred_source) VALUES (?, datetime('now'), ?, ?, ?, ?) "
            "ON CONFLICT(snapshot_id) DO NOTHING",
            (snapshot_id, data_hash, n_tickers, n_fred_series, fred_source),
        )


def exclude_symbol(conn: sqlite3.Connection, symbol: str, reason: str) -> None:
    """M1: persist a symbol as confirmed unavailable at the data source
    (see migration 0013). `ON CONFLICT DO NOTHING`, not DO UPDATE: the
    first-confirmed reason/date is the historical record of when this was
    established, not something a later call should silently overwrite."""
    with conn:
        conn.execute(
            "INSERT INTO excluded_symbol (symbol, reason) VALUES (?, ?) "
            "ON CONFLICT(symbol) DO NOTHING",
            (symbol, reason),
        )


def get_cached_selection(conn: sqlite3.Connection, target: str, horizon: int, snapshot_id: str,
                          data_hash: str, selector_config_hash: str) -> list[int] | None:
    """S4: returns the cached feature-selection column indices for this
    exact key, or None on a miss. No TTL/expiration check (see migration
    0014's docstring): a snapshot is immutable once created, so a hit here
    is never stale -- the only invalidation is a change in one of the five
    key fields."""
    row = conn.execute(
        "SELECT selected_columns FROM shap_selection_cache WHERE "
        "target = ? AND horizon = ? AND snapshot_id = ? AND data_hash = ? AND selector_config_hash = ?",
        (target, horizon, snapshot_id, data_hash, selector_config_hash),
    ).fetchone()
    return json.loads(row[0]) if row else None


def save_cached_selection(conn: sqlite3.Connection, target: str, horizon: int, snapshot_id: str,
                           data_hash: str, selector_config_hash: str, columns: list[int]) -> None:
    with conn:
        conn.execute(
            "INSERT INTO shap_selection_cache "
            "(target, horizon, snapshot_id, data_hash, selector_config_hash, selected_columns) "
            "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
            (target, horizon, snapshot_id, data_hash, selector_config_hash, json.dumps(columns)),
        )


def encode_cached_json(value) -> bytes:
    """JSON compressé (zlib) d'une entrée de cache : exactement les mêmes flottants au retour (la représentation JSON d'un float se relit
    à l'identique), environ 2,3 fois moins d'octets. `vol_model_cache` pèse ~26 Go sur 31 (219 000 séries de ~6 600 valeurs)."""
    return zlib.compress(json.dumps(value).encode(), 6)


def decode_cached_json(stored):
    """Relit une entrée de cache : compressée (octets) ou en clair (texte, lignes d'avant la compression)."""
    if isinstance(stored, bytes | bytearray | memoryview):
        return json.loads(zlib.decompress(bytes(stored)).decode())
    return json.loads(stored)


def get_cached_vol_model(conn: sqlite3.Connection, snapshot_id: str, ticker: str, model: str,
                          fit_end_idx: int, test_end_idx: int, data_hash: str) -> list[float | None] | None:
    """Cache for parametric volatility-model computations (EGARCH/Kalman/HMM/
    AR/MA/ARMA/ARIMA -- see migration 0015). `fit_end_idx`/`test_end_idx` use
    -1 as the "not provided" sentinel (see migration 0015's docstring), never
    NULL -- SQLite does not dedupe NULLs against each other in a composite
    PRIMARY KEY. No TTL: same reasoning as `get_cached_selection`, a snapshot
    never changes once created."""
    row = conn.execute(
        "SELECT result_json FROM vol_model_cache WHERE snapshot_id = ? AND ticker = ? AND model = ? "
        "AND fit_end_idx = ? AND test_end_idx = ? AND data_hash = ?",
        (snapshot_id, ticker, model, fit_end_idx, test_end_idx, data_hash),
    ).fetchone()
    return decode_cached_json(row[0]) if row else None


def save_cached_vol_model(conn: sqlite3.Connection, snapshot_id: str, ticker: str, model: str,
                           fit_end_idx: int, test_end_idx: int, data_hash: str,
                           values: list[float | None]) -> None:
    with conn:
        conn.execute(
            "INSERT INTO vol_model_cache "
            "(snapshot_id, ticker, model, fit_end_idx, test_end_idx, data_hash, result_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
            (snapshot_id, ticker, model, fit_end_idx, test_end_idx, data_hash, encode_cached_json(values)),
        )


def save_drift_reference(conn: sqlite3.Connection, symbol: str, horizon: int, feature: str,
                          reference: dict) -> None:
    """Persists (migration 0018) a `validation.drift.decile_reference(...)`
    result for (symbol, horizon, feature) -- REPLACED, not accumulated, at
    each re-fit (`tracking.export.export_best_model`): a feature's
    reference distribution is only meaningful as of the LATEST training
    window, an older one would silently keep comparing against stale
    data."""
    with conn:
        conn.execute(
            "INSERT INTO drift_feature_reference (symbol, horizon, feature, reference_json, computed_at) "
            "VALUES (?, ?, ?, ?, datetime('now')) "
            "ON CONFLICT(symbol, horizon, feature) DO UPDATE SET "
            "reference_json = excluded.reference_json, computed_at = excluded.computed_at",
            (symbol, horizon, feature, json.dumps(reference)),
        )


def get_drift_reference(conn: sqlite3.Connection, symbol: str, horizon: int,
                         feature: str) -> dict | None:
    row = conn.execute(
        "SELECT reference_json FROM drift_feature_reference "
        "WHERE symbol = ? AND horizon = ? AND feature = ?",
        (symbol, horizon, feature),
    ).fetchone()
    return json.loads(row[0]) if row else None


def get_drift_references(conn: sqlite3.Connection, symbol: str, horizon: int) -> list[tuple]:
    """Every stored reference of (symbol, horizon), verbatim:
    (feature, reference_json, computed_at). What `replace_drift_references`
    puts back."""
    return conn.execute(
        "SELECT feature, reference_json, computed_at FROM drift_feature_reference "
        "WHERE symbol = ? AND horizon = ? ORDER BY feature", (symbol, horizon)).fetchall()


def replace_drift_references(conn: sqlite3.Connection, symbol: str, horizon: int, rows: list[tuple]) -> None:
    """Puts (symbol, horizon) back to exactly `rows` (from
    `get_drift_references`): any other feature is dropped. One transaction.
    The champion/challenger duel uses it when a challenger is rejected -- its
    export had replaced the reference of the model that stays in title."""
    with conn:
        conn.execute("DELETE FROM drift_feature_reference WHERE symbol = ? AND horizon = ?", (symbol, horizon))
        conn.executemany(
            "INSERT INTO drift_feature_reference (symbol, horizon, feature, reference_json, computed_at) "
            "VALUES (?, ?, ?, ?, ?)", [(symbol, horizon, *row) for row in rows])


def record_drift_psi(conn: sqlite3.Connection, symbol: str, horizon: int, feature: str,
                      psi: float) -> None:
    """Appends one row to the PSI history -- the one legitimate
    accumulating time series in this module's drift-monitoring tables
    (`drift_feature_reference` above is a point-in-time reference,
    replaced not accumulated). Written only on an on-demand computation
    (`explain.compute_drift_for_ticker_horizon`), never a periodic job."""
    record_drift_psi_batch(conn, symbol, horizon, {feature: psi})


def record_drift_psi_batch(conn: sqlite3.Connection, symbol: str, horizon: int,
                           feature_psi: dict[str, float], thresholds: dict[str, float | None] | None = None) -> None:
    """Append one on-demand PSI measurement for all selected features.

    `thresholds` (A29, migration 0067) : seuil propre de chaque variable (`drift.psi_null_threshold`) ; absent = NULL.

    Rows in one measurement share an exact timestamp; the dashboard uses that
    timestamp to distinguish the latest feature batch from prior measurements.
    """
    if not feature_psi:
        return
    computed_at = datetime.datetime.now(datetime.UTC).replace(tzinfo=None)
    conn.execute("BEGIN IMMEDIATE")
    try:
        latest = conn.execute(
            "SELECT MAX(computed_at) FROM drift_psi_history WHERE symbol = ? AND horizon = ?",
            (symbol, horizon),
        ).fetchone()[0]
        if latest is not None:
            latest_at = datetime.datetime.fromisoformat(latest)
            if computed_at <= latest_at:
                computed_at = latest_at + datetime.timedelta(microseconds=1)
        timestamp = computed_at.strftime("%Y-%m-%d %H:%M:%S.%f")
        conn.executemany(
            "INSERT INTO drift_psi_history (symbol, horizon, feature, computed_at, psi, threshold) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            [(symbol, horizon, feature, timestamp, psi, (thresholds or {}).get(feature)) for feature, psi in feature_psi.items()],
        )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise


def record_drift_break(conn: sqlite3.Connection, symbol: str, horizon: int, found: dict) -> None:
    """I22 (migration 0067) : dernière recherche de rupture de la cellule (`drift_policy.structural_break`), remplace la précédente."""
    with conn:
        conn.execute(
            "INSERT INTO drift_break (symbol, horizon, computed_at, trained_until, break_date, after_training, level_before, level_after, "
            "n_breaks) VALUES (?, ?, datetime('now'), ?, ?, ?, ?, ?, ?) ON CONFLICT(symbol, horizon) DO UPDATE SET "
            "computed_at = excluded.computed_at, trained_until = excluded.trained_until, break_date = excluded.break_date, "
            "after_training = excluded.after_training, level_before = excluded.level_before, level_after = excluded.level_after, "
            "n_breaks = excluded.n_breaks",
            (symbol, int(horizon), found.get("trained_until"), found.get("break_date"), int(bool(found.get("after_training"))),
             found.get("level_before"), found.get("level_after"), int(found.get("n_breaks") or 0)))


def list_drift_psi_history(conn: sqlite3.Connection, symbol: str, horizon: int,
                            feature: str | None = None, limit: int = 100) -> list[dict]:
    if feature is not None:
        rows = conn.execute(
            "SELECT feature, computed_at, psi FROM drift_psi_history "
            "WHERE symbol = ? AND horizon = ? AND feature = ? "
            "ORDER BY computed_at DESC LIMIT ?",
            (symbol, horizon, feature, limit),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT feature, computed_at, psi FROM drift_psi_history "
            "WHERE symbol = ? AND horizon = ? ORDER BY computed_at DESC LIMIT ?",
            (symbol, horizon, limit),
        ).fetchall()
    return [{"feature": f, "computed_at": ts, "psi": psi} for f, ts, psi in rows]


def list_excluded_symbols(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        "SELECT symbol, reason, excluded_at FROM excluded_symbol ORDER BY excluded_at"
    ).fetchall()
    return [dict(zip(("symbol", "reason", "excluded_at"), row, strict=False)) for row in rows]


def add_data_quality_issues(conn: sqlite3.Connection, snapshot_id: str, issues: list[dict]) -> None:
    """Phase 6.5 (P6.5). Idempotent per snapshot: if this `snapshot_id`
    already has rows (same content already ingested via a repeated
    `force=True`), nothing is duplicated -- the snapshot itself is already
    deduplicated by content hash (`data/store.py`), so the exclusion reasons
    that produced it are too, by construction."""
    if not issues:
        return
    with conn:
        existing = conn.execute(
            "SELECT 1 FROM data_quality_issue WHERE snapshot_id = ? LIMIT 1", (snapshot_id,)).fetchone()
        if existing:
            return
        conn.executemany(
            "INSERT INTO data_quality_issue (snapshot_id, series, reason, detail) VALUES (?, ?, ?, ?)",
            [(snapshot_id, i["series"], i["reason"], i["detail"]) for i in issues],
        )


ALIGNMENT_REASON = "alignement_temporel"


def add_alignment_issues(conn: sqlite3.Connection, snapshot_id: str, issues: list[dict]) -> None:
    """Décalages décidés par la garde anti-fuite (`data/alignment.py`), rattachés au snapshot du run. Séparé de
    `add_data_quality_issues` : celui-ci ne réécrit rien dès qu'un snapshot a déjà des lignes, alors que ces décisions
    sont propres à une cible. Idempotent : une colonne déjà consignée pour ce snapshot n'est pas dupliquée."""
    if not issues:
        return
    with conn:
        known = {r[0] for r in conn.execute(
            "SELECT series FROM data_quality_issue WHERE snapshot_id = ? AND reason = ?",
            (snapshot_id, ALIGNMENT_REASON))}
        conn.executemany(
            "INSERT INTO data_quality_issue (snapshot_id, series, reason, detail) VALUES (?, ?, ?, ?)",
            [(snapshot_id, i["series"], i["reason"], i["detail"]) for i in issues if i["series"] not in known])


def add_notice_issues(conn: sqlite3.Connection, snapshot_id: str, issues: list[dict]) -> None:
    """Avis rattachés au snapshot d'un run (série CONSERVÉE : contrat à terme continu non ajusté...), à côté des
    exclusions de `add_data_quality_issues` qu'ils ne masquent jamais. Idempotent par (série, raison)."""
    if not issues:
        return
    with conn:
        known = {(r[0], r[1]) for r in conn.execute(
            "SELECT series, reason FROM data_quality_issue WHERE snapshot_id = ?", (snapshot_id,))}
        conn.executemany(
            "INSERT INTO data_quality_issue (snapshot_id, series, reason, detail) VALUES (?, ?, ?, ?)",
            [(snapshot_id, i["series"], i["reason"], i["detail"]) for i in issues
             if (i["series"], i["reason"]) not in known])


def list_data_quality_issues(conn: sqlite3.Connection, snapshot_id: str) -> list[dict]:
    rows = conn.execute(
        "SELECT series, reason, detail FROM data_quality_issue WHERE snapshot_id = ? ORDER BY id",
        (snapshot_id,)).fetchall()
    return [dict(zip(("series", "reason", "detail"), row, strict=False)) for row in rows]


def save_phase9_snapshot(conn: sqlite3.Connection, snapshot_name: str, state: dict) -> int:
    """Persist one snapshot of the Phase 9 workspace for later review."""
    payload = json.dumps(state, sort_keys=True, default=str)
    with conn:
        cursor = conn.execute(
            "INSERT INTO phase9_snapshot (snapshot_name, payload_json, created_at) VALUES (?, ?, datetime('now'))",
            (snapshot_name, payload),
        )
    return int(cursor.lastrowid)


def list_phase9_snapshots(conn: sqlite3.Connection, limit: int = 20) -> list[dict]:
    rows = conn.execute(
        "SELECT snapshot_name, payload_json, created_at FROM phase9_snapshot ORDER BY id DESC LIMIT ?",
        (limit,),
    ).fetchall()
    return [
        {
            "snapshot_name": snapshot_name,
            "payload": json.loads(payload_json) if payload_json else {},
            "created_at": created_at,
        }
        for snapshot_name, payload_json, created_at in rows
    ]


def save_phase9_journal_entry(conn: sqlite3.Connection, action: str, actor: str, before: object | None, after: object | None, reason: str) -> dict:
    """Persist a decision or operator action for the Phase 9 tracking layer."""
    payload_before = json.dumps(before, sort_keys=True, default=str)
    payload_after = json.dumps(after, sort_keys=True, default=str)
    with conn:
        cursor = conn.execute(
            "INSERT INTO phase9_journal (action, actor, before_json, after_json, reason, created_at) VALUES (?, ?, ?, ?, ?, datetime('now'))",
            (action, actor, payload_before, payload_after, reason),
        )
    row = conn.execute(
        "SELECT id, action, actor, before_json, after_json, reason, created_at FROM phase9_journal WHERE id = ?",
        (int(cursor.lastrowid),),
    ).fetchone()
    return {
        "id": row[0],
        "action": row[1],
        "actor": row[2],
        "before": json.loads(row[3]) if row[3] else None,
        "after": json.loads(row[4]) if row[4] else None,
        "reason": row[5],
        "created_at": row[6],
    }


def list_phase9_journal_entries(conn: sqlite3.Connection, limit: int = 50) -> list[dict]:
    rows = conn.execute(
        "SELECT id, action, actor, before_json, after_json, reason, created_at FROM phase9_journal ORDER BY id DESC LIMIT ?",
        (limit,),
    ).fetchall()
    return [
        {
            "id": row[0],
            "action": row[1],
            "actor": row[2],
            "before": json.loads(row[3]) if row[3] else None,
            "after": json.loads(row[4]) if row[4] else None,
            "reason": row[5],
            "created_at": row[6],
        }
        for row in rows
    ]


def save_feature_stability(conn: sqlite3.Connection, run_id: str, mean_jaccard: float,
                            n_folds: int, selection_freq: dict[str, float], pairwise: dict | None = None) -> None:
    """Phase 6.3 (P6.3). `mean_jaccard` can be NaN (fewer than 2 usable
    folds) -- converted to SQL NULL before storage (nullable column, see
    migration 0006; sqlite3/the Python driver does not guarantee a Python
    NaN survives `REAL` binding), the report displays it as "not
    computable", never as a misleading number."""
    mean_jaccard_sql = None if is_nan(mean_jaccard) else mean_jaccard
    with conn:
        conn.execute(
            "INSERT INTO run_feature_stability (run_id, mean_jaccard, n_folds, pairwise_json) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(run_id) DO UPDATE SET mean_jaccard = excluded.mean_jaccard, "
            "n_folds = excluded.n_folds, pairwise_json = excluded.pairwise_json",
            (run_id, mean_jaccard_sql, n_folds, json.dumps(pairwise) if pairwise else None),
        )
        conn.execute("DELETE FROM feature_stability WHERE run_id = ?", (run_id,))
        if selection_freq:
            conn.executemany(
                "INSERT INTO feature_stability (run_id, feature, selection_freq) VALUES (?, ?, ?)",
                [(run_id, feat, freq) for feat, freq in selection_freq.items()],
            )


def get_feature_stability(conn: sqlite3.Connection, run_id: str) -> dict | None:
    """`mean_jaccard` comes back as NaN (not `None`) when not computable --
    SQL NULL only at persistence time (see `save_feature_stability`), NaN on
    the Python side so existing numeric comparisons (`mj == mj`) remain
    valid without handling `None` separately everywhere."""
    row = conn.execute(
        "SELECT mean_jaccard, n_folds, pairwise_json FROM run_feature_stability WHERE run_id = ?", (run_id,)).fetchone()
    if row is None:
        return None
    pairwise = None
    if row[2]:
        with contextlib.suppress(TypeError, ValueError):
            pairwise = json.loads(row[2])
    mean_jaccard = row[0] if row[0] is not None else float("nan")
    freq_rows = conn.execute(
        "SELECT feature, selection_freq FROM feature_stability WHERE run_id = ? "
        "ORDER BY selection_freq DESC, feature", (run_id,)).fetchall()
    return {"mean_jaccard": mean_jaccard, "n_folds": row[1], "pairwise": pairwise,
            "selection_freq": [{"feature": f, "selection_freq": freq} for f, freq in freq_rows]}


DM_SAMPLES = ("holdout", "last_wf_fold")
DM_LOSSES = ("class4", "direction")


def save_dm_result(conn: sqlite3.Connection, run_id: str, dm_result: dict,
                    kind: str = "class_specific", *, sample: str, loss: str = "class4") -> None:
    """Phase 6.4 (P6.4). Persists THIS run's Diebold-Mariano result (Phase
    2.5) so it is queryable across the whole history (see migration 0009)
    -- `dm_result` comes from `validation.diebold_mariano.diebold_mariano()`
    with an extra `baseline` field (added by
    `pipeline/engine.py::_evaluate_diebold_mariano`).

    `kind` (Phase X5, migration 0010): `"class_specific"` (baseline specific
    to the target's asset class, see `validation.baseline_by_asset_class`)
    or `"common"` (class-agnostic persistence, fixed reference across
    classes) -- two distinct rows per run, PRIMARY KEY (run_id, kind).

    `sample` (F08, migration 0022) is mandatory: `"holdout"` (terminal
    holdout, never used to choose -- the only evidence) or `"last_wf_fold"`
    (selection data, biased towards significance).

    `loss` (migration 0046, ADR 0008): `"class4"` (0/1 sur les 4 classes, méthode 1) ou `"direction"` (0/1 sur le sens, méthode 2).

    `p_value_better` (migration 0063) : la p-value unilatérale « le modèle fait mieux », écrite à côté de la bilatérale."""
    if loss not in DM_LOSSES:
        raise ValueError(f"unknown DM loss {loss!r} (expected one of {DM_LOSSES})")
    if sample not in DM_SAMPLES:
        raise ValueError(f"unknown DM sample {sample!r} (expected one of {DM_SAMPLES})")
    n_obs = dm_result.get("n_obs")
    gw = dm_result.get("gw") or {}              # I6 : Giacomini-White sur les mêmes pertes (migration 0068)
    with conn:
        conn.execute(
            "INSERT INTO dm_result (run_id, kind, baseline, dm_stat, p_value, sample, n_obs, loss, p_value_better, gw_stat, gw_p_value, "
            "gw_slope) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(run_id, kind) DO UPDATE SET baseline = excluded.baseline, "
            "dm_stat = excluded.dm_stat, p_value = excluded.p_value, sample = excluded.sample, "
            "n_obs = excluded.n_obs, loss = excluded.loss, p_value_better = excluded.p_value_better, gw_stat = excluded.gw_stat, "
            "gw_p_value = excluded.gw_p_value, gw_slope = excluded.gw_slope, computed_at = datetime('now')",
            (run_id, kind, dm_result["baseline"], dm_result.get("dm_stat"), dm_result["p_value"],
             sample, int(n_obs) if n_obs is not None else None, loss,
             one_sided_better_p(dm_result["p_value"], dm_result.get("dm_stat")),
             finite_or_none(gw.get("gw_stat")), finite_or_none(gw.get("p_value")), finite_or_none(gw.get("slope"))),
        )


def create_run(conn: sqlite3.Connection, run_id: str, target: str, horizon: int,
                snapshot_id: str, config_json: str, config_hash: str,
                git_sha: str, seed: int, job_id: str | None = None) -> None:
    with conn:
        conn.execute(
            "INSERT INTO run (run_id, started_at, status, target, horizon, snapshot_id, "
            "config_json, config_hash, git_sha, seed, lib_versions, job_id, manifest_json) "
            "VALUES (?, datetime('now'), 'running', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (run_id, target, horizon, snapshot_id, config_json, config_hash,
             git_sha, seed, library_versions(), job_id, launch_manifest()),
        )


def finish_run(conn: sqlite3.Connection, run_id: str, status: str,
                n_trials: int | None = None, error: str | None = None) -> None:
    with conn:
        conn.execute(
            "UPDATE run SET status = ?, finished_at = datetime('now'), n_trials = ?, "
            "error = ? WHERE run_id = ?",
            (status, n_trials, error, run_id),
        )


def record_compute_cost(conn: sqlite3.Connection, run_id: str, cpu_s: float | None, peak_rss_mb: float | None) -> None:
    """D48 (migration 0069) : temps CPU et mémoire de pointe d'un run terminé."""
    with conn:
        conn.execute("UPDATE run SET cpu_s = ?, peak_rss_mb = ? WHERE run_id = ?",
                     (None if cpu_s is None else round(float(cpu_s), 1), peak_rss_mb, run_id))


def record_phase_timing(conn: sqlite3.Connection, run_id: str, phase: str,
                         started_at: float, finished_at: float) -> None:
    """Phase-timing instrumentation (migration 0016). `started_at`/
    `finished_at` are `time.time()` epoch floats -- the same clock
    `pipeline/engine.py` already uses for its own `t0`/duration prints --
    converted here to the UTC 'YYYY-MM-DD HH:MM:SS' string format
    `datetime('now')` produces elsewhere in this schema, so this table's
    timestamps stay directly comparable to `run.started_at`/`finished_at`.

    One row per phase OCCURRENCE, not one row per (run_id, phase): see the
    migration's header for why (ingestion/pool_construction happen once
    per pipeline invocation and get recorded once per horizon's run_id;
    tuning can occur more than once per run_id, once per top-config)."""
    started_str = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(started_at))
    finished_str = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(finished_at))
    with conn:
        conn.execute(
            "INSERT INTO run_phase_timing (run_id, phase, started_at, finished_at) VALUES (?, ?, ?, ?)",
            (run_id, phase, started_str, finished_str),
        )


def reap_orphaned_runs(conn: sqlite3.Connection, max_age_s: float = 3600.0) -> int:
    """Runs left 'running' beyond `max_age_s` -> their worker died before
    calling `finish_run` (kill -9, crash, a container-level swap -- see
    docs/historique/audits-2026-09.md for a real example), or -- a distinct, more
    common gap this also closes -- `worker.py::_run_one_job` catches a
    normal pipeline exception and marks `job.status='error'`, but never
    touches the `run` row itself, so a plain caught exception mid-run also
    left it stuck on 'running' forever until now.

    Age-gated exactly like `jobs.dead_running_jobs`, not "any running
    row at worker startup is orphaned": `run_manager.ensure_worker_running`
    documents that two workers can briefly, legitimately overlap (no
    distributed lock), so a run genuinely in progress under a live worker
    -- itself possibly just started -- must not be reaped out from under it.
    The age alone is not enough either: a run whose job is still 'running'
    (its worker alive, see `jobs.dead_running_jobs`, called just
    before) is never reaped, however long it has been going (2026-09-27,
    GSPC_62: a live 2h reference run marked 'failed').
    Called once at `run_worker_loop` startup, never during an ongoing
    execution."""
    with conn:
        # Un run rattaché à un job qui n'est plus « running » (terminé, en erreur, remis en file) ne peut pas être en cours : refermé tout de
        # suite, sans attendre une heure -- sinon un run interrompu par l'arrêt du PC restait « running » et indélébile (« Cannot delete a
        # running run »). Seul un run sans job (lancé en ligne de commande) garde le délai : on ne sait pas lui trouver de processus.
        cur = conn.execute(
            "UPDATE run SET status = 'failed', finished_at = datetime('now'), "
            "error = 'orphaned: no matching process at worker startup' "
            "WHERE status = 'running' AND ("
            "(job_id IS NOT NULL AND job_id NOT IN (SELECT job_id FROM job WHERE status = 'running')) OR "
            "(job_id IS NULL AND (julianday('now') - julianday(started_at)) * 86400 > ?))",
            (max_age_s,),
        )
    return cur.rowcount


def cleanup_legacy_ticker_runs(conn: sqlite3.Connection) -> int:
    """Runs left 'running'/'pending' whose `target` is no longer part of the
    current reduced universe (`config.defaults.DEFAULT_TARGET_CHOICES`, since
    commit 3cc303f which cut ~550 tickers down to 67 -- commodity futures +
    FRED macro series + 4 kept assets) can never complete: no feature/config
    wiring exists any more for a ticker outside that set, so a worker will
    never pick them back up nor drive them to 'done'/'failed' on its own --
    they are orphaned the moment the universe changed under them, not after
    some timeout.

    Distinct from `reap_orphaned_runs` above: that one is age-gated and
    target-agnostic (any run stuck 'running' too long, regardless of
    ticker); this one is target-gated and age-agnostic (a 'running'/'pending'
    row on a legacy ticker is invalid immediately, no need to wait one out).
    The two catch different orphans and neither should touch the other's:
    this function leaves alone
    - 'running'/'pending' rows on a still-valid target (a different,
      unrelated orphan -- `reap_orphaned_runs`'s concern, not this one's);
    - already-finished ('done'/'failed') rows on a legacy target -- those
      are legitimate historical results from when that ticker was still in
      scope, not orphans, and must never be rewritten.

    Same manual remediation this codifies as a repeatable, tested function:
    the ad hoc `GSPC_1_detail_h*` cleanup done directly against the DB
    before this existed."""
    from patrick.config.defaults import DEFAULT_TARGET_CHOICES

    valid_targets = {symbol for symbol, _label, _source in DEFAULT_TARGET_CHOICES}

    rows = conn.execute(
        "SELECT run_id, target FROM run WHERE status IN ('running', 'pending')"
    ).fetchall()

    count = 0
    for run_id, target in rows:
        if target not in valid_targets:
            finish_run(conn, run_id, status="failed",
                       error="ticker hors univers reduit, run abandonne")
            count += 1
    return count


def list_legacy_ticker_runs(conn: sqlite3.Connection) -> list[dict]:
    """Read-only preview of every `run` row -- ANY status, unlike
    `cleanup_legacy_ticker_runs` above -- whose `target` is outside the
    current reduced universe (`config.defaults.DEFAULT_TARGET_CHOICES`).
    Deliberately makes no distinction between 'running'/'pending' (orphans)
    and 'done'/'failed' (legitimate historical results, per this module's
    own documented policy above): deciding whether/how to act on the
    'done'/'failed' rows is a separate, harder call than this cleanup's --
    this only surfaces what exists so that call can be made deliberately,
    on real counts, rather than blind."""
    from patrick.config.defaults import DEFAULT_TARGET_CHOICES

    valid_targets = {symbol for symbol, _label, _source in DEFAULT_TARGET_CHOICES}

    rows = conn.execute(
        "SELECT run_id, target, status, started_at, finished_at FROM run"
    ).fetchall()
    return [
        {"run_id": run_id, "target": target, "status": status,
         "started_at": started_at, "finished_at": finished_at}
        for run_id, target, status, started_at, finished_at in rows
        if target not in valid_targets
    ]


def archive_legacy_ticker_runs(conn: sqlite3.Connection) -> int:
    """Archives (`is_archived = 1`, migration 0018) -- NEVER deletes --
    every `run` row (any status) referencing a ticker outside the current
    reduced universe. Chosen over a hard DELETE: on the real production
    DB, every single one of these rows is `done`/`failed`, which this
    module's own documented policy (`cleanup_legacy_ticker_runs`'s
    docstring, `test_cleanup_leaves_finished_legacy_target_runs_untouched`)
    already treats as legitimate historical results that must never be
    rewritten. Archiving hides them from the default-view listings
    (`list_all_runs`/`list_done_runs`) without touching status/error/any
    other column, and leaves the FK-cascade chain (trial/fold_metric/
    prediction/...) completely untouched -- reversible, unlike a DELETE.
    Idempotent: only rows not already archived are counted/touched."""
    from patrick.config.defaults import DEFAULT_TARGET_CHOICES

    valid_targets = {symbol for symbol, _label, _source in DEFAULT_TARGET_CHOICES}

    rows = conn.execute("SELECT run_id, target FROM run WHERE is_archived = 0").fetchall()
    to_archive = [run_id for run_id, target in rows if target not in valid_targets]
    if not to_archive:
        return 0
    with conn:
        conn.executemany(
            "UPDATE run SET is_archived = 1 WHERE run_id = ?",
            [(run_id,) for run_id in to_archive],
        )
    return len(to_archive)


_RUN_COLUMNS = ["run_id", "target", "horizon", "snapshot_id", "config_json", "config_hash",
                "git_sha", "seed", "lib_versions", "status", "started_at", "finished_at",
                "n_trials", "error", "job_id"]


def get_run(conn: sqlite3.Connection, run_id: str) -> dict | None:
    row = conn.execute(
        f"SELECT {', '.join(_RUN_COLUMNS)} FROM run WHERE run_id = ?", (run_id,)
    ).fetchone()
    return dict(zip(_RUN_COLUMNS, row, strict=False)) if row else None


def rename_run(conn: sqlite3.Connection, run_id: str, name: str) -> None:
    """Change a run's display name without touching its config hash or outputs."""
    name = name.strip()
    if not name or len(name) > 120:
        raise ValueError("Le nom doit contenir entre 1 et 120 caractères.")
    run = get_run(conn, run_id)
    if run is None:
        raise KeyError(run_id)
    try:
        config = json.loads(run["config_json"]) if run["config_json"] else {}
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Configuration du run illisible: {run_id}") from exc
    if not isinstance(config, dict):
        raise TypeError(f"Configuration du run invalide: {run_id}")
    config["name"] = name
    with conn:
        conn.execute("UPDATE run SET config_json = ? WHERE run_id = ?",
                     (json.dumps(config, ensure_ascii=False), run_id))


MAX_TAGS, MAX_TAG_LENGTH = 12, 40


def parse_tags(text: str) -> list[str]:
    """Étiquettes saisies séparées par des virgules : espaces resserrés, doublons retirés sans tenir compte de la casse."""
    tags: dict[str, str] = {}
    for raw in text.split(","):
        tag = " ".join(raw.split())
        if tag:
            tags.setdefault(tag.casefold(), tag)
    if len(tags) > MAX_TAGS or any(len(tag) > MAX_TAG_LENGTH for tag in tags.values()):
        raise ValueError(f"{MAX_TAGS} étiquettes au plus, de {MAX_TAG_LENGTH} caractères chacune.")
    return list(tags.values())


def set_run_tags(conn: sqlite3.Connection, run_id: str, tags: list[str]) -> None:
    """IM27 : remplace les étiquettes d'un run (liste vide = aucune)."""
    if conn.execute("SELECT 1 FROM run WHERE run_id = ?", (run_id,)).fetchone() is None:
        raise KeyError(run_id)
    with conn:
        conn.execute("DELETE FROM run_tag WHERE run_id = ?", (run_id,))
        conn.executemany("INSERT INTO run_tag (run_id, tag) VALUES (?, ?)", [(run_id, tag) for tag in tags])


def run_tags(conn: sqlite3.Connection) -> dict[str, list[str]]:
    """`{run_id: [étiquettes]}` de tous les runs étiquetés, par ordre alphabétique."""
    out: dict[str, list[str]] = {}
    for run_id, tag in conn.execute("SELECT run_id, tag FROM run_tag ORDER BY tag COLLATE NOCASE"):
        out.setdefault(run_id, []).append(tag)
    return out


def record_screening_decisions(conn: sqlite3.Connection, run_id: str, regime: str,
                               decisions: list[dict]) -> None:
    """Persist first-fold screening results for every candidate in a group."""
    with conn:
        conn.executemany(
            "INSERT OR REPLACE INTO screening_decision "
            "(run_id, horizon, regime, n_features, sampler, algo, score, rank, decision, reason) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(run_id, int(item["horizon"]), regime, int(item["N"]), item["sampler"], item["algo"],
              item.get("score"), item.get("rank"), item["decision"], item["reason"])
             for item in decisions],
        )


def list_screening_decisions(conn: sqlite3.Connection, run_id: str) -> list[dict]:
    cursor = conn.execute(
        "SELECT horizon, regime, n_features, sampler, algo, score, rank, decision, reason "
        "FROM screening_decision WHERE run_id = ? ORDER BY rank IS NULL, rank, n_features, algo",
        (run_id,),
    )
    keys = ("horizon", "regime", "n_features", "sampler", "algo", "score", "rank", "decision", "reason")
    return [dict(zip(keys, row, strict=False)) for row in cursor.fetchall()]


USER_STOPPED_ERROR = "Stopped by user."        # `run.error` d'un run arrêté à la main (`jobs.finish_user_stopped_job`)
# I35 : `run.error` d'un challenger gardé en ombre. `run.status` ne connaît que queued/running/done/failed : comme un arrêt à la main,
# l'ombre est « failed » + ce marqueur, ce qui la retire de toutes les sélections du « dernier run terminé » d'une cellule.
SHADOW_ERROR = "Shadow challenger."


def status_label(status: str | None, error: str | None) -> str | None:
    """Statut affiché d'un run : « stopped » pour un run arrêté à la main (`run.status` est contraint à queued/running/done/failed, et un
    arrêt est « failed » + `USER_STOPPED_ERROR` : une migration sur la table `run` de plusieurs Go n'en vaut pas la peine), sinon le statut."""
    if status == "failed" and isinstance(error, str) and error.startswith(USER_STOPPED_ERROR):
        return "stopped"
    if status == "failed" and isinstance(error, str) and error.startswith(SHADOW_ERROR):
        return "shadow"
    return status


def register_trials(conn: sqlite3.Connection, target: str, horizon: int | None, source: str,
                    n_trials: int, run_id: str | None = None, detail: str | None = None) -> None:
    """F03 -- appends one event to `trial_registry` (migration 0021): `n_trials`
    configurations evaluated for `target`. Append-only, never updated or
    deleted -- see the migration header."""
    with conn:
        conn.execute(
            "INSERT INTO trial_registry (target, horizon, source, run_id, n_trials, detail) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (target, horizon, source, run_id, int(n_trials), detail),
        )


def save_dm_brier(conn: sqlite3.Connection, run_id: str, result: dict) -> None:
    """Résultat du DM sur le Brier de P(hausse) contre le taux de hausse de l'entraînement (migration 0048, ADR 0010)."""
    with conn:
        conn.execute(
            "INSERT INTO dm_brier_result (run_id, baseline, brier_model, brier_baseline, dm_stat, p_value, n_obs) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(run_id) DO UPDATE SET baseline = excluded.baseline, "
            "brier_model = excluded.brier_model, brier_baseline = excluded.brier_baseline, dm_stat = excluded.dm_stat, "
            "p_value = excluded.p_value, n_obs = excluded.n_obs, computed_at = datetime('now')",
            (run_id, result["baseline"], result["brier_model"], result["brier_baseline"],
             None if is_nan(result.get("dm_stat")) else result.get("dm_stat"),
             None if is_nan(result.get("p_value")) else result.get("p_value"), result.get("n_obs")))


def get_dm_brier(conn: sqlite3.Connection, run_id: str) -> dict | None:
    row = conn.execute("SELECT baseline, brier_model, brier_baseline, dm_stat, p_value, n_obs FROM dm_brier_result WHERE run_id = ?",
                       (run_id,)).fetchone()
    return None if row is None else dict(zip(("baseline", "brier_model", "brier_baseline", "dm_stat", "p_value", "n_obs"), row, strict=True))


def save_dm_logloss(conn: sqlite3.Connection, run_id: str, result: dict) -> None:
    """Résultat du DM sur la log-loss de P(hausse) contre le taux de hausse de l'entraînement (migration 0057)."""
    with conn:
        conn.execute(
            "INSERT INTO dm_logloss_result (run_id, baseline, logloss_model, logloss_baseline, dm_stat, p_value, n_obs) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(run_id) DO UPDATE SET baseline = excluded.baseline, "
            "logloss_model = excluded.logloss_model, logloss_baseline = excluded.logloss_baseline, dm_stat = excluded.dm_stat, "
            "p_value = excluded.p_value, n_obs = excluded.n_obs, computed_at = datetime('now')",
            (run_id, result["baseline"], result["logloss_model"], result["logloss_baseline"],
             None if is_nan(result.get("dm_stat")) else result.get("dm_stat"),
             None if is_nan(result.get("p_value")) else result.get("p_value"), result.get("n_obs")))


def get_dm_logloss(conn: sqlite3.Connection, run_id: str) -> dict | None:
    row = conn.execute("SELECT baseline, logloss_model, logloss_baseline, dm_stat, p_value, n_obs FROM dm_logloss_result WHERE run_id = ?",
                       (run_id,)).fetchone()
    keys = ("baseline", "logloss_model", "logloss_baseline", "dm_stat", "p_value", "n_obs")
    return None if row is None else dict(zip(keys, row, strict=True))


PLACEBO_VARIANTS = ("real", "lag1")
PLACEBO_METRICS = ("AUC_ovr_4cls", "F1_dir", "Acc_dir", "MCC_4cls")


def save_placebo(conn: sqlite3.Connection, run_id: str, variant: str, metrics: dict) -> None:
    """Écrit les métriques de holdout d'une variante du placebo de décalage (migration 0047)."""
    if variant not in PLACEBO_VARIANTS:
        raise ValueError(f"unknown placebo variant {variant!r} (expected one of {PLACEBO_VARIANTS})")
    rows = [(run_id, variant, m, float(metrics[m])) for m in PLACEBO_METRICS
            if metrics.get(m) is not None and not is_nan(metrics[m])]
    with conn:
        conn.executemany("INSERT OR REPLACE INTO run_placebo (run_id, variant, metric, value) VALUES (?, ?, ?, ?)", rows)


def get_placebo(conn: sqlite3.Connection, run_id: str) -> dict[str, dict[str, float]]:
    """`{variante: {métrique: valeur}}` du placebo d'un run (vide si le run n'en a pas)."""
    out: dict[str, dict[str, float]] = {}
    for variant, metric, value in conn.execute("SELECT variant, metric, value FROM run_placebo WHERE run_id = ?", (run_id,)):
        out.setdefault(variant, {})[metric] = value
    return out


HOLDOUT_PURPOSES = ("final_eval", "diagnostic", "champion_duel_challenger", "champion_duel_champion",
                    "champion_duel_reuse", "simulation")
# Les lectures qui servent à CHOISIR un modèle (`trackstats.holdout_reads`, `analysis.guardrails`).
SELECTING_HOLDOUT_PURPOSES = ("champion_duel_challenger", "champion_duel_champion", "champion_duel_reuse")


def record_holdout_access(conn: sqlite3.Connection, target: str, horizon: int, purpose: str, *,
                          run_id: str | None = None, holdout_start: str | None = None,
                          holdout_end: str | None = None, n_rows: int | None = None,
                          detail: str | None = None) -> None:
    """Appends one read of the terminal holdout to `holdout_access` (migration 0038). Append-only, never updated or
    deleted -- see the headers of migrations 0038 and 0064. `purpose` is one of `HOLDOUT_PURPOSES` (refused by the table otherwise)."""
    with conn:
        conn.execute(
            "INSERT INTO holdout_access (target, horizon, purpose, run_id, holdout_start, holdout_end, n_rows, detail) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (target, int(horizon), purpose, run_id, holdout_start, holdout_end,
             None if n_rows is None else int(n_rows), detail),
        )


class TrialRecorder:
    """Optuna callback (`study.optimize(callbacks=[...])`) registering every
    finished Optuna trial -- complete, pruned or failed: each one is an
    evaluated configuration. Recorded as it finishes, so trials evaluated
    before an interruption stay counted (`patrick resume` then only records
    the remaining ones)."""

    def __init__(self, conn: sqlite3.Connection, target: str, horizon: int | None,
                 run_id: str | None = None, detail: str | None = None):
        self.conn, self.target, self.horizon = conn, target, horizon
        self.run_id, self.detail = run_id, detail

    def __call__(self, study, trial) -> None:
        register_trials(self.conn, self.target, self.horizon, "optuna", 1,
                        run_id=self.run_id, detail=self.detail or study.study_name)


def create_trial(conn: sqlite3.Connection, run_id: str, regime: str, algo: str,
                  sampler: str, n_features: int, selector: str,
                  params_json: str = "{}", category: str = "global") -> int:
    """`category` (migration 0020, default 'global'): a leftover of the
    three-category comparison removed on 2026-11-02 (the column stays: it cannot
    be dropped from an existing database). Every call site never passes it, so
    every trial stays tagged 'global'.

    F03: an untuned trial (`params_json == "{}"`) is a newly evaluated
    configuration and is registered in `trial_registry`. A tuned trial is
    the re-evaluation of the best Optuna configuration, already registered
    by `TrialRecorder` -- not counted twice."""
    with conn:
        cur = conn.execute(
            "INSERT INTO trial (run_id, regime, algo, sampler, n_features, selector, "
            "params_json, category) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (run_id, regime, algo, sampler, n_features, selector, params_json, category),
        )
        trial_id = cur.lastrowid
    if params_json in ("{}", "", None):
        row = conn.execute("SELECT target, horizon FROM run WHERE run_id = ?", (run_id,)).fetchone()
        if row is not None:
            register_trials(conn, row[0], row[1], "scan" if category == "global" else "category", 1,
                            run_id=run_id)
    return trial_id


def mark_best_trial(conn: sqlite3.Connection, trial_id: int, artifact_path: str | None = None) -> None:
    with conn:
        conn.execute("UPDATE trial SET is_best = 1, artifact_path = ? WHERE trial_id = ?",
                      (artifact_path, trial_id))


def add_fold_metrics(conn: sqlite3.Connection, trial_id: int, fold_index: int,
                      split: str, metrics: dict) -> None:
    rows = [(trial_id, fold_index, split, name, float(value))
            for name, value in metrics.items() if value is not None and not is_nan(value)]
    with conn:
        conn.executemany(
            "INSERT OR REPLACE INTO fold_metric (trial_id, fold_index, split, metric, value) "
            "VALUES (?, ?, ?, ?, ?)",
            rows,
        )


def add_baseline_metrics(conn: sqlite3.Connection, run_id: str, baseline: str,
                          split: str, metrics: dict) -> None:
    rows = [(run_id, baseline, split, name, float(value))
            for name, value in metrics.items() if value is not None and not is_nan(value)]
    with conn:
        conn.executemany(
            "INSERT OR REPLACE INTO baseline_metric (run_id, baseline, split, metric, value) "
            "VALUES (?, ?, ?, ?, ?)",
            rows,
        )


def add_predictions(conn: sqlite3.Connection, trial_id: int, fold_index: int, split: str,
                     ts: list[str], y_true, y_pred, y_proba=None, path_id: int = -1, p_up=None,
                     p_up_calibrated: bool | None = None, y_value=None, proba4=None) -> None:
    """`y_true` can contain `None` (Phase 4.6, `split='live'`: the prediction
    is written BEFORE the outcome is known) -- stored as NULL rather than
    crashing on `float(None)`, backfilled later by
    `update_prediction_outcome`.

    `path_id` (Phase 6.1, P6.1): `-1` (default) = not applicable
    (walk-forward, unchanged behavior); under CPCV, a distinct backtest path
    (`validation/cpcv.py::path_assignment`) -- the same date can then appear
    in several `prediction` rows (one per path that covers it),
    (trial_id, ts, path_id) distinguishes them.

    `p_up` (roadmap bloc 3, migration 0024): P(slight up) + P(strong up),
    calibrated when the run calibrates -- optional, NULL otherwise.
    `p_up_calibrated` (migration 0037): True only for a live row whose `p_up` went through the export-time calibrator;
    None (NULL) everywhere else -- a raw score must never pass for a calibrated probability.
    `proba4` (migration 0066, I3) : (n, 4) probabilités des classes 0..3 (`align_proba`) -> `p_cls0`..`p_cls3` ; None les laisse NULL."""
    proba = y_proba if y_proba is not None else [None] * len(ts)
    ups = p_up if p_up is not None else [None] * len(ts)

    def _f(v):
        return float(v) if v is not None and not is_nan(v) else None

    flag = None if p_up_calibrated is None else int(bool(p_up_calibrated))
    rows = [(trial_id, str(t), fold_index, split, float(yt) if yt is not None else None, float(yp),
              _f(yp_proba), path_id, _f(up), flag)
            for t, yt, yp, yp_proba, up in zip(ts, y_true, y_pred, proba, ups, strict=True)]
    with conn:
        conn.executemany(
            "INSERT OR REPLACE INTO prediction (trial_id, ts, fold_index, split, y_true, "
            "y_pred, y_proba, path_id, p_up, p_up_calibrated) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
        if y_value is not None:
            # Valeur exacte (migration 0055) : rendement prédit, écrit à part pour laisser l'insertion commune inchangée.
            conn.executemany("UPDATE prediction SET y_value = ? WHERE trial_id = ? AND ts = ? AND path_id = ?",
                             [(_f(v), trial_id, str(t), path_id) for t, v in zip(ts, y_value, strict=True)])
        if proba4 is not None and len(proba4) == len(ts):
            # Les 4 probabilités (migration 0066), écrites à part comme `y_value`.
            conn.executemany("UPDATE prediction SET p_cls0 = ?, p_cls1 = ?, p_cls2 = ?, p_cls3 = ? "
                             "WHERE trial_id = ? AND ts = ? AND path_id = ?",
                             [(*(_f(v) for v in row), trial_id, str(t), path_id) for t, row in zip(ts, proba4, strict=True)])
    if split == "live":
        # Journal chaîné (migration 0040) : le signal est scellé AVANT son issue, le premier écrit gagne. Une erreur du journal n'empêche pas la prédiction.
        from patrick.tracking import journal
        journal.safe(journal.record_signals, conn, trial_id, list(ts), list(y_pred), None if p_up is None else list(p_up))
        for t, yt in zip(ts, y_true, strict=True):
            if yt is not None:
                journal.safe(journal.record_outcome, conn, trial_id, str(t), yt)


def list_pending_live_predictions(conn: sqlite3.Connection, trial_id: int,
                                  recheck_since: str | None = None, split: str = "live") -> list[dict]:
    """`split='live'` predictions whose outcome is not yet known (Phase 4.6)
    -- candidates for `update_prediction_outcome` once their horizon has
    elapsed. `thr_lo`/`thr_hi`: causal 4-class thresholds stored at signal
    time (migration 0028), `None` for rows written before it.

    `recheck_since` (date `YYYY-MM-DD`): also returns the rows ALREADY judged whose signal date is on or after it, with
    their stored `y_true`/`y_class` -- so a verdict taken on a bad quote (frozen price, partial last bar) can be
    redone once the source has been corrected."""
    rows = conn.execute(
        "SELECT ts, live_thr_lo, live_thr_hi, y_pred, y_true, y_class FROM prediction "
        "WHERE trial_id = ? AND split = ? AND (y_true IS NULL OR ts >= ?)",
        (trial_id, split, recheck_since if recheck_since is not None else "￿"),
    ).fetchall()
    return [{"ts": r[0], "thr_lo": r[1], "thr_hi": r[2], "y_pred": r[3], "y_true": r[4], "y_class": r[5]}
            for r in rows]


def clear_prediction_outcome(conn: sqlite3.Connection, trial_id: int, ts: str, split: str = "live") -> None:
    """Puts a judged `split='live'` (or `'shadow'`, I35) prediction back to « waiting for the outcome » (`y_true`/`y_class` NULL)."""
    with conn:
        conn.execute("UPDATE prediction SET y_true = NULL, y_class = NULL "
                     "WHERE trial_id = ? AND ts = ? AND split = ?", (trial_id, ts, split))


def update_prediction_outcome(conn: sqlite3.Connection, trial_id: int, ts: str, y_true: float,
                              y_class: int | None = None, split: str = "live") -> None:
    """`y_class` (migration 0028): realized 4-class index (0..3), `None`
    when the signal-time thresholds are unknown. `split` : `'shadow'` pour un challenger en ombre (I35), jamais au journal."""
    with conn:
        conn.execute(
            "UPDATE prediction SET y_true = ?, y_class = ? WHERE trial_id = ? AND ts = ? AND split = ?",
            (float(y_true), None if y_class is None else int(y_class), trial_id, ts, split),
        )
    if split == "live":
        from patrick.tracking import journal
        journal.safe(journal.record_outcome, conn, trial_id, str(ts), float(y_true))


def live_prediction_timestamps(conn: sqlite3.Connection, trial_id: int, split: str = "live") -> set[str]:
    """Every `ts` already recorded as `split='live'` (or `'shadow'`) for this trial -- a
    second app launch on a closed-market day must not rewrite the signal of
    the same session."""
    return {r[0] for r in conn.execute(
        "SELECT ts FROM prediction WHERE trial_id = ? AND split = ?", (trial_id, split))}


def set_live_signal_context(conn: sqlite3.Connection, trial_id: int, ts: str,
                            thr_lo: float | None, thr_hi: float | None, backfill: bool,
                            bar_final: bool | None = None, ref_price: float | None = None, split: str = "live",
                            extrapolation: float | None = None, conformal: str | None = None) -> None:
    """Stores, on an already-written live row, the causal 4-class thresholds
    of the signal day and whether it was reconstituted after the fact
    (`add_predictions` is `INSERT OR REPLACE` and does not carry these).

    `bar_final` (migration 0032): the day's bar was already the session's close when the signal was computed (True) or
    still a price in the making (False) -- what the predicted move starts from; `None` = unknown.
    `ref_price` (migration 0034): that price, as the model saw it; `None` = unknown.
    `extrapolation` (I24) et `conformal` (I48), migration 0067 : voir `live/extrapolation.py` et `validation/conformal.py::live_set`."""
    with conn:
        conn.execute(
            "UPDATE prediction SET live_thr_lo = ?, live_thr_hi = ?, live_backfill = ?, live_bar_final = ?, "
            "live_ref_price = ?, live_extrapolation = ?, live_conformal = ? WHERE trial_id = ? AND ts = ? AND split = ?",
            (thr_lo, thr_hi, 1 if backfill else 0, None if bar_final is None else int(bar_final), ref_price,
             extrapolation, conformal, trial_id, ts, split),
        )


def upsert_asset_last_value(conn: sqlite3.Connection, target: str, session_date: str, value: float,
                            bar_final: bool, updated_at: str) -> None:
    """Last price seen for `target` (migration 0035). Never moves back to an older session: two models of the same asset
    refresh in turn, the later of the two sessions wins."""
    with conn:
        conn.execute(
            "INSERT INTO asset_last_value (target, session_date, value, bar_final, updated_at) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(target) DO UPDATE SET session_date = excluded.session_date, value = excluded.value, "
            "bar_final = excluded.bar_final, updated_at = excluded.updated_at "
            "WHERE excluded.session_date >= asset_last_value.session_date",
            (target, session_date, float(value), int(bar_final), updated_at),
        )


def asset_last_values(conn: sqlite3.Connection, targets: list[str]) -> dict[str, dict]:
    """`{target: {session_date, value, bar_final, updated_at}}` for the targets that have one."""
    if not targets:
        return {}
    placeholders = ",".join("?" for _ in targets)
    rows = conn.execute(
        f"SELECT target, session_date, value, bar_final, updated_at FROM asset_last_value WHERE target IN ({placeholders})",
        tuple(targets)).fetchall()
    return {t: {"session_date": d, "value": v, "bar_final": bool(f), "updated_at": u} for t, d, v, f, u in rows}


def latest_prediction_for_trial(conn: sqlite3.Connection, trial_id: int) -> dict | None:
    """Phase 7 (SHAP waterfall) -- the most recent `prediction` row recorded
    for a trial, whatever its `split` (holdout/test/test_path/live). Used to
    pick a real, already-persisted prediction to explain rather than
    triggering a fresh live inference (`predict.py`'s job, not this one) --
    `ts` strings are lexicographically sortable ISO-like dates, so `ORDER BY
    ts DESC` is correct here."""
    row = conn.execute(
        "SELECT ts, split, fold_index, y_true, y_pred, y_proba, live_bar_final FROM prediction "
        "WHERE trial_id = ? ORDER BY ts DESC LIMIT 1",
        (trial_id,),
    ).fetchone()
    if row is None:
        return None
    ts, split, fold_index, y_true, y_pred, y_proba, bar_final = row
    return {"ts": ts, "split": split, "fold_index": fold_index, "y_true": y_true,
            "y_pred": int(y_pred), "y_proba": y_proba, "bar_final": None if bar_final is None else bool(bar_final)}


# B8 : les lectures groupées des runs vivent dans `run_queries` (lecture seule) ; réexportées ici, en fin de module (import circulaire).
from patrick.tracking.run_queries import (  # noqa: F401
    BENCHMARK_BASELINE,
    HEADLINE_METRICS,
    alignment_reasons,
    batch_baseline_f1_dir,
    batch_baseline_metric,
    batch_best_f1_dir,
    batch_best_metrics,
    batch_dm_results,
    batch_fold_series,
    best_trials,
    cited_snapshots,
    enrich_runs,
    fx_model_features,
    latest_live_signals,
    legacy_alignment_champions,
    list_all_runs,
    list_done_runs,
    list_run_index,
    list_trials_for_run,
    partial_best_trials,
    run_family,
    run_rows,
)
