"""Local Parquet data lake, partitioned by immutable snapshot -- replaces the
"latest known" cache (a file rewritten on every ingestion): yfinance/FRED
rewrite their own history (dividends, splits, revisions), so without a
content identity, two runs on different execution dates aren't comparable
even if "nothing changed". Every `save()` computes a content hash and writes
to a new `snapshot=<ingestion date>/` partition, never rewriting an existing
partition (Phase 0 anti-pattern: "overwrite an existing snapshot instead of
creating a new one") -- two ingestions on the same day with different
content produce two distinct files (different hash), two ingestions with
identical content resolve to the same snapshot_id (hash-based deduplication,
no useless duplicate on disk).

DuckDB (`query()`) reads the Parquet files directly with no import step --
useful for exploring/aggregating multiple snapshots via SQL without loading
them one by one into pandas memory.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading
import time
from datetime import UTC, datetime

import numpy as np
import pandas as pd

from patrick.core import paths
from patrick.core.clock import utc_today


def _default_store_dir() -> str:
    """See `tracking.db.default_db_path`: read from the environment on EVERY
    call (not frozen at import time) so the worker (separate process) shares
    the same data lake as the web process that launched it, and for test
    isolation (`PATRICK_STORE_ROOT` set before instantiating `DataStore()`).
    Resolution (component variable, then the data root): `patrick.core.paths.store_dir`."""
    return str(paths.store_dir())


_LOCK_RETRIES = 40
_LOCK_MAX_SLEEP_S = 0.5


def _retry_locked(action):
    """Rejoue `action` quand Windows refuse l'accès (`PermissionError`) : un fichier ouvert une fraction de seconde par un autre processus ne peut ni être lu ni
    être remplacé. Le 07/11/2026 ce refus, non rejoué, faisait échouer `POST /runs` en 500 (lecture de `_index.json` pendant que le worker le réécrivait).
    Attente cumulée d'environ 15 s (2 s avant le 01/12/2026) : le magasin est sur un disque mécanique (D:) que lisent en même temps le serveur, le worker et
    les prédictions du jour ; le journal du serveur comptait 8 remplacements de `_index.json` refusés au bout des 2 s en une journée."""
    for attempt in range(_LOCK_RETRIES):
        try:
            return action()
        except PermissionError:
            if attempt == _LOCK_RETRIES - 1:
                raise
            time.sleep(min(_LOCK_MAX_SLEEP_S, 0.03 * (attempt + 1)))


def _read_json(path: str) -> dict:
    def _load() -> dict:
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return {}
    return _retry_locked(_load)


_INDEX_CACHE: dict[str, tuple[tuple[int, int], dict]] = {}
_INDEX_CACHE_LOCK = threading.Lock()


def _content_hash(df: pd.DataFrame) -> str:
    """Deterministic hash of the CONTENT (values + index), not the write
    date -- two DataFrames with the same data produce the same hash
    regardless of when `save()` is called."""
    row_hashes = pd.util.hash_pandas_object(df, index=True).values
    return hashlib.sha256(row_hashes.tobytes()).hexdigest()[:12]


READJUST_TOLERANCE = 1e-6


def readjustment(previous: dict, df: pd.DataFrame, key: str) -> dict | None:
    """C24 (200 idées) : yfinance (`auto_adjust=True`) réajuste TOUT l'historique à chaque dividende ou division. Une photo reste
    immuable (un run rejoue la sienne), mais la suivante a un passé rééchelonné : les variables de NIVEAU (Kalman, régimes par niveau)
    d'un champion calculées en live sur la dernière photo s'écartent de celles de son entraînement. Rapport nouvelle / précédente sur les
    dates communes de la colonne de la clé (`raw_<symbole>` -> `<symbole>`) : `{column, min, max, n}` s'il s'écarte de 1, sinon None.
    Lecture d'une seule colonne de la photo précédente ; toute erreur rend None (mesure d'appoint, jamais un échec d'ingestion)."""
    column = key.removeprefix("raw_")
    if not isinstance(df, pd.DataFrame) or column not in df.columns or not previous.get("path"):
        return None
    try:
        old = pd.read_parquet(previous["path"], columns=[column])[column]
        new = df[column]
        common = old.index.intersection(new.index)
        ratio = (new.loc[common].astype(float) / old.loc[common].astype(float)).replace([np.inf, -np.inf], np.nan).dropna()
    except (OSError, ValueError, KeyError, TypeError):    # A44 : photo précédente illisible ou colonne absente / non numérique
        return None
    if ratio.empty or float((ratio - 1).abs().max()) <= READJUST_TOLERANCE:
        return None
    return {"column": column, "min": round(float(ratio.min()), 6), "max": round(float(ratio.max()), 6), "n": len(ratio),
            "previous": previous.get("snapshot_id")}


class DataStore:
    def __init__(self, root: str | None = None):
        self.root = root or _default_store_dir()
        os.makedirs(self.root, exist_ok=True)

    def _safe_key(self, key: str) -> str:
        return key.replace("/", "_").replace("^", "IDX_")

    def _index_path(self) -> str:
        return os.path.join(self.root, "_index.json")

    def _partition_dir(self, snapshot_date: str) -> str:
        return os.path.join(self.root, f"snapshot={snapshot_date}")

    def _snapshot_path(self, key: str, snapshot_date: str, content_hash: str) -> str:
        return os.path.join(self._partition_dir(snapshot_date),
                             f"{self._safe_key(key)}__{content_hash}.parquet")

    def _read_index(self) -> dict:
        return _read_json(self._index_path())

    def _read_index_shared(self) -> dict:
        """L'index pour LIRE (`exists`, `latest_snapshot_id`, `load`, `latest_entry`) : relu seulement quand le fichier a changé (date de modification et taille),
        sinon le dict déjà décodé. `_index.json` pèse 21 Mo sur la vraie base et le décoder coûte 0,13 s : `exists` et `load` l'ont relu à chaque appel, soit
        400 s sur les 655 s du lot « runs conseillés » (17/11/2026, `refit` de 465 cibles = 3 000 lectures). Le dict renvoyé est partagé : ne jamais le modifier
        (`save` repart d'une lecture fraîche, `_read_index`)."""
        path = self._index_path()
        try:
            stat = _retry_locked(lambda: os.stat(path))
        except FileNotFoundError:
            return {}
        stamp = (stat.st_mtime_ns, stat.st_size)
        hit = _INDEX_CACHE.get(path)
        if hit is not None and hit[0] == stamp:
            return hit[1]
        idx = _read_json(path)
        with _INDEX_CACHE_LOCK:
            _INDEX_CACHE[path] = (stamp, idx)       # lu après le `stat` : au pire un fichier plus récent que son cachet, relu au prochain appel
        return idx

    def _write_index(self, idx: dict) -> None:
        """Atomic write (worker process and web process both touch
        `_index.json`, see module docstring / `_default_store_dir`): writes
        to a temp file in the SAME directory, then `os.replace()` -- an
        atomic rename on both Windows and Unix, unlike writing the target
        path directly, which a concurrent reader could observe half-written
        or which a second concurrent writer could interleave with."""
        fd, tmp_path = tempfile.mkstemp(
            prefix="_index.", suffix=".json.tmp", dir=self.root)
        try:
            with os.fdopen(fd, "w") as f:
                json.dump(idx, f, indent=1)
            _retry_locked(lambda: os.replace(tmp_path, self._index_path()))
        except BaseException:
            try:
                os.remove(tmp_path)
            except OSError:
                pass
            raise

    @staticmethod
    def _write_parquet(df: pd.DataFrame, path: str) -> None:
        """Atomic like `_write_index`: the Parquet file goes to a temporary file of the SAME directory, then `os.replace()`. Written
        straight to its final name, a full disk left `raw_FCX__a09f723cf153.parquet` cut at 986 828 bytes (14/11/2026) -- a truncated
        file under the name of a real snapshot. The temporary name does not end in `.parquet` (`query()` globs `snapshot=*/*.parquet`)
        and is removed on any failure."""
        fd, tmp_path = tempfile.mkstemp(prefix=os.path.basename(path) + ".", suffix=".tmp", dir=os.path.dirname(path))
        os.close(fd)
        try:
            df.to_parquet(tmp_path)
            _retry_locked(lambda: os.replace(tmp_path, path))
        except BaseException:
            try:
                os.remove(tmp_path)
            except OSError:
                pass
            raise

    def exists(self, key: str) -> bool:
        return bool(self._read_index_shared().get(key, {}).get("snapshots"))

    def latest_snapshot_id(self, key: str) -> str | None:
        entries = self._read_index_shared().get(key, {}).get("snapshots", [])
        return entries[-1]["snapshot_id"] if entries else None

    def load(self, key: str, snapshot_id: str | None = None) -> pd.DataFrame:
        entries = self._read_index_shared().get(key, {}).get("snapshots", [])
        # Kept in French: these messages are interpolated verbatim into
        # webapp/app.py's French HTTPException detail (f"Données de la
        # cible introuvables : {exc}") -- an English message here would
        # produce a mixed-language error string in the French web UI.
        if not entries:
            raise FileNotFoundError(f"Aucun snapshot pour la clé '{key}'.")
        entry = entries[-1] if snapshot_id is None else next(
            (e for e in entries if e["snapshot_id"] == snapshot_id), None)
        if entry is None:
            raise FileNotFoundError(f"Snapshot '{snapshot_id}' introuvable pour la clé '{key}'.")
        df = pd.read_parquet(entry["path"])
        df.attrs["snapshot_id"] = entry["snapshot_id"]
        df.attrs["data_hash"] = entry["content_hash"]
        return df

    def history_span(self, key: str) -> tuple[int, pd.Timestamp | None] | None:
        """`(nombre de lignes, première date)` de la dernière version de `key`, ou `None` si elle n'existe pas : lus dans l'index (`rows`, `date_min`, notés à
        l'enregistrement) au lieu de charger tout le parquet. Les contrôles de faisabilité et d'historique minimal ne veulent que ces deux chiffres, et les
        refaisaient pour chaque cible d'un lot (0,16 s la lecture, 1 000 lectures pour le lot « runs conseillés »). Une entrée sans ces champs
        (ancien index) retombe sur la lecture du fichier."""
        entry = self.latest_entry(key)
        if entry is None:
            return None
        rows, first = entry.get("rows"), entry.get("date_min")
        if isinstance(rows, int) and (first or rows == 0):
            return rows, (pd.Timestamp(first) if first and first != "None" else None)
        df = self.load(key)
        return len(df), (df.index.min() if len(df) else None)

    def latest_entry(self, key: str) -> dict | None:
        entries = self._read_index_shared().get(key, {}).get("snapshots", [])
        return dict(entries[-1]) if entries else None

    def save(self, key: str, df: pd.DataFrame, meta: dict | None = None) -> str:
        """Writes `df` to a new immutable partition (deduplicates by content
        hash: if an identical snapshot already exists for this key, reuses
        it rather than creating a new one). Returns the snapshot_id.

        `meta` (F01): extra fields recorded on the index entry -- e.g. the
        point-in-time alignment version the frame was built under. Merged
        into an existing identical-content entry (the data is the same, the
        rule that produced it is recorded), which also moves that entry to
        the end of the list: "latest" means "last produced"."""
        content_hash = _content_hash(df)
        idx = self._read_index()
        entries = idx.setdefault(key, {}).setdefault("snapshots", [])

        existing = next((e for e in entries if e["content_hash"] == content_hash), None)
        if existing is not None:
            if meta:
                existing.update(meta)
                entries.remove(existing)
                entries.append(existing)
                self._write_index(idx)
            df.attrs["snapshot_id"] = existing["snapshot_id"]
            df.attrs["data_hash"] = content_hash
            return existing["snapshot_id"]

        readjust = readjustment(entries[-1], df, key) if entries else None
        snapshot_date = utc_today().isoformat()
        snapshot_id = f"{snapshot_date}__{self._safe_key(key)}__{content_hash}"
        path = self._snapshot_path(key, snapshot_date, content_hash)
        os.makedirs(self._partition_dir(snapshot_date), exist_ok=True)
        self._write_parquet(df, path)

        entries.append({
            "snapshot_id": snapshot_id,
            "content_hash": content_hash,
            "path": path,
            "rows": len(df),
            "cols": int(df.shape[1]) if df.ndim == 2 else 1,
            "date_min": str(df.index.min()) if len(df) else None,
            "date_max": str(df.index.max()) if len(df) else None,
            "created_at": datetime.now(UTC).isoformat(),
            **({"readjusted_vs_previous": readjust} if readjust else {}),
            **(meta or {}),
        })
        self._write_index(idx)
        df.attrs["snapshot_id"] = snapshot_id
        df.attrs["data_hash"] = content_hash
        return snapshot_id

    # -- per-series last REAL observation (freshness) ----------------------
    # `ingest` joins the whole universe under `raw_<target>` and forward-fills
    # it: the date of each feature series' last genuinely published value is
    # lost there. It is recorded here instead, per series, at every
    # ingestion -- the only way the freshness dashboard can observe a series
    # that was never itself a target.

    def _series_index_path(self) -> str:
        return os.path.join(self.root, "_series_observations.json")

    def _read_series_index(self) -> dict:
        return _read_json(self._series_index_path())

    def record_series_observations(self, last_dates: dict[str, str], source: str) -> None:
        """`last_dates`: {original symbol / FRED id: ISO date of its last
        published observation}. Keeps the latest date ever seen per series
        (an ingestion from an older start date or a stale cache never moves
        it backwards). Atomic write, like `_index.json`.

        `checked_at` moves on EVERY call, `recorded_at` only when `date_max` advances: a series that stopped quoting keeps an old
        `date_max` while `checked_at` keeps moving -- the gap between the two is what flags it (`tracking/data_health.stale_targets`).
        Without it, a target that is simply not re-downloaded would look as dead as one that is."""
        if not last_dates:
            return
        idx = self._read_series_index()
        now = datetime.now(UTC).isoformat()
        for symbol, date_max in last_dates.items():
            if not date_max:
                continue
            date_max = str(pd.Timestamp(date_max).date())
            entry = idx.get(symbol)
            if entry is None or entry.get("date_max", "") < date_max:
                entry = {"date_max": date_max, "source": source, "recorded_at": now}
            idx[symbol] = {**entry, "checked_at": now}
        fd, tmp_path = tempfile.mkstemp(prefix="_series_observations.", suffix=".json.tmp", dir=self.root)
        try:
            with os.fdopen(fd, "w") as f:
                json.dump(idx, f, indent=1, sort_keys=True)
            _retry_locked(lambda: os.replace(tmp_path, self._series_index_path()))
        except BaseException:
            try:
                os.remove(tmp_path)
            except OSError:
                pass
            raise

    def series_observation(self, symbol: str) -> dict | None:
        return self._read_series_index().get(symbol)

    def info(self) -> dict:
        return self._read_index()

    def query(self, sql: str) -> pd.DataFrame:
        """Executes `sql` via DuckDB (reads the Parquet files directly,
        without first reloading them into pandas) -- e.g. `store.query("SELECT * FROM "
        "read_parquet('~/.patrick/store/snapshot=*/*.parquet', "
        "hive_partitioning=true) LIMIT 10")`."""
        import duckdb

        return duckdb.sql(sql).df()

    def glob_pattern(self, key: str | None = None) -> str:
        """DuckDB glob pattern (`hive_partitioning=true`) covering all
        snapshots for a key (or all keys if `key` is omitted)."""
        pattern = f"{self._safe_key(key)}__*" if key else "*"
        return os.path.join(self.root, "snapshot=*", f"{pattern}.parquet")

    def list_snapshots(self, key: str | None = None) -> list[dict]:
        idx = self._read_index()
        if key is not None:
            return list(idx.get(key, {}).get("snapshots", []))
        out = []
        for k, v in idx.items():
            for e in v.get("snapshots", []):
                out.append({"key": k, **e})
        return out
