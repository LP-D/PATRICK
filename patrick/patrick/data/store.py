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

import contextlib
import hashlib
import json
import os
import tempfile
import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime

import numpy as np
import pandas as pd

from patrick.config.target_label import ALPHA_SEP
from patrick.core import paths
from patrick.core.clock import parse_utc, utc_today
from patrick.data import requested_series, revisions
from patrick.system.interprocess_lock import file_lock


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


def _write_json(path: str, data: dict, *, sort_keys: bool = False) -> None:
    """Atomic write (worker process and web process both touch `_index.json`, see module docstring / `_default_store_dir`): writes to a
    temp file in the SAME directory, then `os.replace()` -- an atomic rename on both Windows and Unix, unlike writing the target path
    directly, which a concurrent reader could observe half-written.

    `json.dumps` puis `write`, jamais `json.dump(f)` : ce dernier passe par l'encodeur en Python pur, 4,4 s au lieu de 0,8 s pour le même
    contenu (index de 44 Mo, 13/12/2026), et tout ce temps compte dans l'attente des autres programmes."""
    stem, ext = os.path.splitext(os.path.basename(path))
    text = json.dumps(data, indent=1, sort_keys=sort_keys)
    fd, tmp_path = tempfile.mkstemp(prefix=f"{stem}.", suffix=f"{ext}.tmp", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
        _retry_locked(lambda: os.replace(tmp_path, path))
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(tmp_path)
        raise


_UPDATE_TIMEOUT_S = 300.0


@contextlib.contextmanager
def update_json(path: str, *, sort_keys: bool = False) -> Iterator[dict]:
    """Lecture, modification puis écriture de `_index.json` ou `_series_observations.json` par UN programme à la fois : le bloc reçoit le
    contenu relu sous le verrou et le modifie sur place, il est écrit à la sortie du bloc (rien si une erreur l'interrompt).

    Sans ce verrou, le serveur, le worker et les prédictions de la nuit se volaient des lignes : chacun réécrit le fichier entier, donc le
    dernier effaçait ce que les autres avaient ajouté depuis sa lecture. Mesuré le 13/12/2026 : 3 092 fichiers de cours sur 105 928 sans
    ligne, suivis d'un autre enregistrement au bout de 2 s en médiane (37 s pour une ligne gardée). À garder court : le bloc fait attendre
    tous les autres programmes (jamais d'écriture de parquet dedans), et il n'est pas réentrant."""
    with file_lock(f"{path}.lock", timeout_s=_UPDATE_TIMEOUT_S, poll_s=0.05):
        data = _read_json(path)
        yield data
        _write_json(path, data, sort_keys=sort_keys)


_INDEX_CACHE: dict[str, tuple[tuple[int, int], dict]] = {}
_INDEX_CACHE_LOCK = threading.Lock()


def _content_hash(df: pd.DataFrame) -> str:
    """Deterministic hash of the CONTENT (values + index), not the write
    date -- two DataFrames with the same data produce the same hash
    regardless of when `save()` is called."""
    row_hashes = pd.util.hash_pandas_object(df, index=True).values
    return hashlib.sha256(row_hashes.tobytes()).hexdigest()[:12]


def frame_span(df: pd.DataFrame) -> dict:
    """Ce que la ligne d'index dit d'une version sans ouvrir son fichier : taille et dates couvertes."""
    return {"rows": len(df), "cols": int(df.shape[1]) if df.ndim == 2 else 1,
            "date_min": str(df.index.min()) if len(df) else None, "date_max": str(df.index.max()) if len(df) else None}


# Écart relatif sous lequel deux cours sont le même. Mesuré sur 60 cibles du 05 au 14/12/2026 : d'un téléchargement à l'autre, Yahoo rend les
# mêmes cours ajustés avec un bruit de 1e-7 à 3e-6 ; la plus petite vraie révision était de 1,8e-5 (PIB de la zone euro), un dividende 1e-3.
NOISE_RTOL = 5e-6
READJUST_TOLERANCE = NOISE_RTOL


def only_noise_apart(stored: pd.DataFrame, fresh: pd.DataFrame) -> bool:
    """Mêmes dates, mêmes colonnes dans le même ordre, mêmes types, mêmes cases vides, et aucun nombre à plus de `NOISE_RTOL` de l'autre."""
    if not stored.index.equals(fresh.index) or list(stored.columns) != list(fresh.columns) or list(stored.dtypes) != list(fresh.dtypes):
        return False
    for i, dtype in enumerate(stored.dtypes):
        a, b = stored.iloc[:, i], fresh.iloc[:, i]
        if not pd.api.types.is_float_dtype(dtype):
            if not a.equals(b):
                return False
            continue
        x, y = a.to_numpy(dtype=float), b.to_numpy(dtype=float)
        with np.errstate(invalid="ignore"):
            gap = np.abs(x - y)
            same = (x == y) | (np.isnan(x) & np.isnan(y)) | (np.isfinite(gap) & (gap <= NOISE_RTOL * np.minimum(np.abs(x), np.abs(y))))
        if not same.all():
            return False
    return True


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


def snapshot_rel(snapshot_id: str) -> str:
    """Fichier d'une version, depuis la racine du magasin : `<jour>__<reste>` -> `snapshot=<jour>/<reste>.parquet`."""
    day, _, rest = snapshot_id.partition("__")
    return f"snapshot={day}/{rest}.parquet"


def earliest_covering(entries: list[dict], ts: str | pd.Timestamp, created_from: datetime | None = None) -> dict | None:
    """La première version dont les données vont jusqu'à `ts` : l'état le plus proche de ce qu'a vu une prédiction faite ce jour-là
    (`live.explain` la relit, `storage.price_history` la garde).

    `created_from` : la première version prise à partir de ce moment (la clôture de `ts`, pour un signal calculé après elle : une version du
    matin porte à cette date un cours en séance) ; s'il n'y en a pas, la première tout court."""
    covering = [e for e in entries if e.get("date_max") and pd.Timestamp(e["date_max"]) >= pd.Timestamp(ts)]
    if created_from is not None:
        covering = [e for e in covering if e.get("created_at") and parse_utc(e["created_at"]) >= created_from] or covering
    return min(covering, key=lambda e: (pd.Timestamp(e["date_max"]), e.get("created_at", ""))) if covering else None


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
        (`save` modifie une lecture fraîche, `update_json`)."""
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

    @staticmethod
    def _write_parquet(df: pd.DataFrame, path: str) -> None:
        """Atomic like `_write_json`: the Parquet file goes to a temporary file of the SAME directory, then `os.replace()`. Written
        straight to its final name, a full disk left `raw_FCX__a09f723cf153.parquet` cut at 986 828 bytes (14/11/2026) -- a truncated
        file under the name of a real snapshot. The temporary name does not end in `.parquet` (`query()` globs `snapshot=*/*.parquet`)
        and is removed on any failure."""
        fd, tmp_path = tempfile.mkstemp(prefix=os.path.basename(path) + ".", suffix=".tmp", dir=os.path.dirname(path))
        os.close(fd)
        try:
            df.to_parquet(tmp_path, compression="zstd")       # sans perte ; 24 % plus petit que le réglage par défaut, aussi vite relu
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

    def load(self, key: str, snapshot_id: str | None = None, columns: list[str] | None = None) -> pd.DataFrame:
        """`columns` : seulement ces colonnes, sans décoder les autres (OP12 : 12,6 ms → 4,6 ms pour une colonne sur les vrais tableaux)."""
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
        df = pd.read_parquet(entry["path"], columns=columns)
        df.attrs["snapshot_id"] = entry["snapshot_id"]
        df.attrs["data_hash"] = entry["content_hash"]
        return df

    def load_price(self, symbol: str) -> pd.Series:
        """Les cours de `raw_<symbol>` lus seuls : la colonne du symbole, sinon `Close`, sinon la première."""
        import pyarrow.parquet as pq

        from patrick.data.sources.yfinance_source import clean_symbol

        key = f"raw_{symbol}"
        entry = self.latest_entry(key)
        if entry is None:
            raise FileNotFoundError(f"Aucun snapshot pour la clé '{key}'.")
        names = pq.read_schema(entry["path"]).names
        column = next((c for c in (clean_symbol(symbol), "Close") if c in names), names[0])
        return self.load(key, entry["snapshot_id"], columns=[column])[column].dropna()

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
        the end of the list: "latest" means "last produced".

        Tout ce qui est long (empreinte, comparaison à la version précédente, écriture du parquet) se fait hors du verrou de l'index ; la
        ligne est ajoutée à une lecture fraîche, faite sous le verrou (`update_json`)."""
        content_hash = _content_hash(df)
        entries = self._read_index_shared().get(key, {}).get("snapshots", [])
        known = self._same_content(entries, content_hash)
        if known is not None and not meta:
            return self._stamp(df, known)
        entry = known or self._write_snapshot(key, df, content_hash, entries[-1] if entries else None)

        with update_json(self._index_path()) as idx:
            entries = idx.setdefault(key, {}).setdefault("snapshots", [])
            existing = self._same_content(entries, content_hash)
            if existing is not None:
                entry = existing
                if meta:
                    self._confirm(entries, existing, meta)
            elif known is None:
                entries.append({**entry, **(meta or {})})
        if existing is None and known is not None:           # la purge vient de retirer la version retrouvée : on en écrit une neuve
            return self.save(key, df, meta)
        return self._stamp(df, entry)

    def save_or_reuse(self, key: str, df: pd.DataFrame, meta: dict | None = None) -> pd.DataFrame:
        """Enregistre `df` et renvoie le tableau À UTILISER ensuite : `df`, ou celui de la version déjà là quand seul le bruit du fournisseur
        les sépare (`only_noise_apart`). Rien n'est alors écrit, et l'appelant doit continuer avec le tableau rendu : un run entraîné sur
        `df` citerait une version dont les valeurs ne sont pas tout à fait les siennes, et ne se rejouerait plus à l'identique."""
        twin = self._noise_twin(key, df, meta)
        if twin is not None:
            entry, stored = twin
            with update_json(self._index_path()) as idx:
                entries = idx.get(key, {}).get("snapshots", [])
                existing = next((e for e in entries if e["snapshot_id"] == entry["snapshot_id"]), None)
                if existing is not None:
                    self._confirm(entries, existing, meta or {})
            if existing is not None:                         # sinon retirée entre-temps (purge) : `df` est enregistré
                self._stamp(stored, existing)
                return stored
        self.save(key, df, meta)
        return df

    def _noise_twin(self, key: str, df: pd.DataFrame, meta: dict | None) -> tuple[dict, pd.DataFrame] | None:
        """La dernière version de mêmes colonnes et de mêmes dates, construite sous la même règle, si seul le bruit la sépare de `df`. Une
        cible est téléchargée sous plusieurs univers dans la même passe : ce n'est pas toujours la toute dernière."""
        span, pit = frame_span(df), (meta or {}).get("pit_version")
        for entry in reversed(self._read_index_shared().get(key, {}).get("snapshots", [])):
            if entry.get("pit_version") != pit or any(entry.get(k) != v for k, v in span.items()):
                continue
            try:
                stored = pd.read_parquet(entry["path"])
            except (OSError, ValueError):                    # fichier absent ou coupé
                continue
            if list(stored.columns) == list(df.columns):
                return (entry, stored) if only_noise_apart(stored, df) else None
        return None

    @staticmethod
    def _confirm(entries: list[dict], entry: dict, meta: dict) -> None:
        """Un contenu déjà là vient d'être produit de nouveau : il prend les champs du jour et redevient la dernière version. `confirmed_at`
        dit à la purge qu'un run en cours va peut-être citer cette version, si ancienne soit-elle."""
        known = entry.get(requested_series.META)
        entry.update(meta, confirmed_at=datetime.now(UTC).isoformat())
        if meta.get(requested_series.META):                  # deux univers, un même contenu : l'entrée se souvient des deux
            entry[requested_series.META] = requested_series.merged(known, meta[requested_series.META])
        entries.remove(entry)
        entries.append(entry)

    @staticmethod
    def _same_content(entries: list[dict], content_hash: str) -> dict | None:
        """La version la plus récente de ce contenu : le même contenu peut être inscrit sous deux jours (fusion avec l'autre PC, réparation)."""
        return next((e for e in reversed(entries) if e["content_hash"] == content_hash), None)

    @staticmethod
    def _stamp(df: pd.DataFrame, entry: dict) -> str:
        df.attrs["snapshot_id"] = entry["snapshot_id"]
        df.attrs["data_hash"] = entry["content_hash"]
        return entry["snapshot_id"]

    def _write_snapshot(self, key: str, df: pd.DataFrame, content_hash: str, previous: dict | None) -> dict:
        """Écrit le parquet d'une nouvelle version et renvoie sa ligne d'index, pas encore inscrite."""
        readjust = readjustment(previous, df, key) if previous else None
        revised = self._revision(previous, df, key) if previous else None
        snapshot_date = utc_today().isoformat()
        path = self._snapshot_path(key, snapshot_date, content_hash)
        os.makedirs(self._partition_dir(snapshot_date), exist_ok=True)
        self._write_parquet(df, path)
        if revised:
            with contextlib.suppress(OSError, TimeoutError):          # journal d'appoint : il n'empêche jamais un enregistrement
                revisions.record(self, key, revised, previous.get("snapshot_id"), f"{snapshot_date}__{self._safe_key(key)}__{content_hash}")
        return {
            "snapshot_id": f"{snapshot_date}__{self._safe_key(key)}__{content_hash}",
            "content_hash": content_hash,
            "path": path,
            **frame_span(df),
            "created_at": datetime.now(UTC).isoformat(),
            **({"readjusted_vs_previous": readjust} if readjust else {}),
        }

    @staticmethod
    def _revision(previous: dict, df: pd.DataFrame, key: str) -> dict | None:
        """Barres de la cible réécrites par le fournisseur depuis la version précédente (`data/revisions.py`)."""
        symbol = key.removeprefix("raw_").partition(ALPHA_SEP)[0]
        column = next((c for c in (symbol, symbol.replace("^", "IDX_").replace("-", "_")) if c in df.columns), None)
        if not key.startswith("raw_") or column is None or not previous.get("path"):
            return None
        try:
            return revisions.compare(pd.read_parquet(previous["path"], columns=[column])[column], df[column], NOISE_RTOL)
        except (OSError, ValueError, KeyError, TypeError):
            return None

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
        now = datetime.now(UTC).isoformat()
        with update_json(self._series_index_path(), sort_keys=True) as idx:
            for symbol, date_max in last_dates.items():
                if not date_max:
                    continue
                date_max = str(pd.Timestamp(date_max).date())
                entry = idx.get(symbol)
                if entry is None or entry.get("date_max", "") < date_max:
                    entry = {"date_max": date_max, "source": source, "recorded_at": now}
                idx[symbol] = {**entry, "checked_at": now}

    def series_observation(self, symbol: str) -> dict | None:
        return self._read_series_index().get(symbol)

    def _provider_bars_path(self) -> str:
        return os.path.join(self.root, "_provider_bars.json")

    def provider_bars(self, symbol: str) -> pd.Series:
        """Les barres enregistrées d'une série que le fournisseur tronque (`data/history_repair.py`), par date ; vide si aucune."""
        bars = _read_json(self._provider_bars_path()).get(symbol) or {}
        return pd.Series(list(bars.values()), index=pd.DatetimeIndex(list(bars)), dtype=float).sort_index()

    def record_provider_bars(self, symbol: str, bars: pd.Series) -> None:
        """Ajoute `bars` à celles de la série : pour une même date, la dernière captée gagne (la barre du jour bouge jusqu'à la clôture).
        Au plus `history_repair.KEEP_BARS` par série."""
        from patrick.data.history_repair import KEEP_BARS

        with update_json(self._provider_bars_path(), sort_keys=True) as idx:
            merged = {**(idx.get(symbol) or {}), **{str(d.date()): float(v) for d, v in bars.items()}}
            idx[symbol] = {day: merged[day] for day in sorted(merged)[-KEEP_BARS:]}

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
