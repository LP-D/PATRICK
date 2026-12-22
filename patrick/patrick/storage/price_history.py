"""Historique des cours : quelles versions du magasin garder, lesquelles retirer (`patrick storage prune-prices`, ADR 0041).

Chaque passe de prédictions retélécharge chaque cible et en écrit une version complète (2 Mo), presque toujours différente de la précédente :
le cours du jour a bougé. Le 14/12/2026 le magasin comptait 117 121 versions (233 Go) dont 3 077 citées par un run (6 Go).

Sont gardées :
- toute version citée par un run ou par un modèle archivé (`tracking.db.cited_snapshots`) ;
- la dernière de chaque série, et celle aux données les plus récentes (`data.freshness`) ;
- toutes celles des `keep_days` derniers jours. Ce délai dépasse celui pendant lequel `data.history_repair` recolle une série que Yahoo ne
  sert plus (`MAX_GAP_DAYS`), et couvre le temps entre l'écriture d'une version et l'inscription du run qui la cite ;
- la dernière de chaque configuration (règle de publication, nombre de colonnes) vue depuis `CONFIG_DAYS` jours ;
- celle que `live.explain` relit pour expliquer le dernier signal réel de chaque modèle exporté ;
- la dernière de chaque mois, pour comparer les révisions dans `/donnees` ;
- toute série importée à la main. Un fichier sans ligne d'index n'est jamais touché."""
from __future__ import annotations

import contextlib
import json
import os
import shutil
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from patrick.config.target_label import split_run_label
from patrick.core import settings
from patrick.data.history_repair import MAX_GAP_DAYS
from patrick.data.session_calendar import signal_ready_utc
from patrick.data.store import DataStore, earliest_covering, snapshot_rel, update_json
from patrick.storage.store_index import _when
from patrick.sync import core as sync
from patrick.tracking import db as trackdb

KEEP_DAYS = MAX_GAP_DAYS + 1
CONFIG_DAYS = 30
KEY_NIGHTLY = "prune_prices_nightly"            # réglage de ce PC : la tâche de nuit applique la règle
JOURNAL = "_purge_en_cours.json"
BACKUPS = 3                                     # copies de l'index d'avant gardées

CITED, LATEST, RECENT, CONFIG, EXPLAIN, MONTH, OTHER = (
    "citées par un run ou un modèle archivé", "dernière de chaque série", "des derniers jours", "dernière de chaque configuration",
    "relues pour expliquer un signal réel", "repère de chaque mois", "séries importées à la main")


@dataclass
class Plan:
    keep_days: int
    kept: dict[str, list[int]] = field(default_factory=dict)        # raison -> [versions, octets] ; une version compte à la première qui la garde
    drop: dict[str, int] = field(default_factory=dict)              # version à retirer -> octets
    unlisted: list[int] = field(default_factory=lambda: [0, 0])     # fichiers sans ligne d'index, laissés : [nombre, octets]

    @property
    def kept_total(self) -> tuple[int, int]:
        return sum(n for n, _ in self.kept.values()), sum(size for _, size in self.kept.values())

    @property
    def drop_bytes(self) -> int:
        return sum(self.drop.values())


@dataclass
class Done:
    removed: int = 0
    bytes: int = 0
    failed: list[str] = field(default_factory=list)                 # fichiers qu'un autre programme tenait : repris au passage suivant
    backup: str | None = None


def files_on_disk(root: str | Path) -> dict[str, int]:
    """`{snapshot=<jour>/<fichier>.parquet: octets}`."""
    out: dict[str, int] = {}
    for day in os.scandir(root) if os.path.isdir(root) else ():
        if day.is_dir() and day.name.startswith("snapshot="):
            out.update({f"{day.name}/{f.name}": f.stat().st_size for f in os.scandir(day.path) if f.name.endswith(".parquet")})
    return out


def _last_use(entry: dict) -> datetime:
    """Date d'écriture, ou celle du dernier téléchargement qui a retrouvé ce contenu (`DataStore._confirm`)."""
    confirmed = entry.get("confirmed_at")
    return max(_when(entry), datetime.fromisoformat(confirmed)) if confirmed else _when(entry)


def _reasons(key: str, entries: list[dict], cited: set[str], signals: set[str], keep_days: int, now: datetime) -> dict[str, str]:
    """`{version: raison}` des versions à garder d'une série."""
    out: dict[str, str] = {}

    def keep(entry: dict | None, reason: str) -> None:
        if entry is not None:
            out.setdefault(entry["snapshot_id"], reason)

    for e in entries:
        if not key.startswith("raw_"):
            keep(e, OTHER)
        elif e["snapshot_id"] in cited:
            keep(e, CITED)
    keep(entries[-1], LATEST)
    keep(max(entries, key=lambda e: (e.get("date_max") or "", _when(e))), LATEST)
    by_age = sorted(entries, key=_last_use)
    for e in by_age:
        if _last_use(e) >= now - timedelta(days=keep_days):
            keep(e, RECENT)
    configs = {(e.get("pit_version"), e.get("cols")): e for e in by_age if _last_use(e) >= now - timedelta(days=CONFIG_DAYS)}
    for e in configs.values():
        keep(e, CONFIG)
    symbol = split_run_label(key.removeprefix("raw_"))[0]
    for ts in signals:
        keep(earliest_covering(entries, ts), EXPLAIN)                                       # signal écrit pendant la séance (avant l'ADR 0049)
        keep(earliest_covering(entries, ts, signal_ready_utc(symbol, "yfinance", datetime.fromisoformat(str(ts)[:10]).date())), EXPLAIN)
    for e in {_when(e).strftime("%Y-%m"): e for e in by_age}.values():
        keep(e, MONTH)
    return out


def plan(store: DataStore, conn: sqlite3.Connection, *, keep_days: int = KEEP_DAYS, now: datetime | None = None) -> Plan:
    """Ce que la règle garde et retire. Lecture seule : ni verrou, ni écriture, aucun fichier de cours ouvert."""
    if keep_days < KEEP_DAYS:
        raise ValueError(f"{keep_days} jours : il en faut au moins {KEEP_DAYS}, une série que Yahoo ne sert plus se recolle jusqu'à "
                         f"{MAX_GAP_DAYS} jours après sa dernière cotation")
    now = now or datetime.now(UTC)
    cited = trackdb.cited_snapshots(conn)
    signals = trackdb.latest_live_signals(conn)
    sizes = files_on_disk(store.root)
    out = Plan(keep_days)
    listed: set[str] = set()
    kept_ids: set[str] = set()
    for key, value in store.info().items():
        entries = value.get("snapshots", [])
        if not entries:
            continue
        reasons = _reasons(key, entries, cited, signals.get(key.removeprefix("raw_"), set()), keep_days, now)
        for e in entries:
            rel = snapshot_rel(e["snapshot_id"])
            listed.add(rel)
            reason = reasons.get(e["snapshot_id"])
            if reason is None:
                out.drop[e["snapshot_id"]] = sizes.get(rel, 0)
            else:
                kept_ids.add(e["snapshot_id"])
                total = out.kept.setdefault(reason, [0, 0])
                total[0] += 1
                total[1] += sizes.get(rel, 0)
    for snapshot_id in out.drop.keys() & kept_ids:                  # deux séries de même nom de fichier (`^VIX`, `IDX_VIX`)
        del out.drop[snapshot_id]
    for rel in sizes.keys() - listed:
        out.unlisted[0] += 1
        out.unlisted[1] += sizes[rel]
    return out


def apply(store: DataStore, conn: sqlite3.Connection, *, keep_days: int = KEEP_DAYS, now: datetime | None = None,
          progress: Callable[[int, int], None] | None = None) -> Done:
    """Retire les versions que la règle ne garde pas : leurs lignes d'index d'abord, les fichiers ensuite. Dans l'autre ordre, un
    enregistrement au même moment retrouverait la ligne d'un contenu identique et citerait un fichier déjà supprimé.

    La liste des fichiers est écrite avant l'index : une purge coupée se termine au passage suivant. Lève `SyncError` si un échange avec
    l'autre PC est en cours : un run reçu pendant la purge pourrait citer une version qu'elle vient de retirer."""
    with sync.exchange_lock():
        return _apply(store, conn, keep_days, now, progress)


def _apply(store: DataStore, conn: sqlite3.Connection, keep_days: int, now: datetime | None,
           progress: Callable[[int, int], None] | None) -> Done:
    done = Done()
    root = Path(store.root)
    _delete_listed(store, done, progress)                           # reste d'une purge coupée
    drop = plan(store, conn, keep_days=keep_days, now=now).drop
    if not drop:
        return done
    index_path = Path(store._index_path())
    with update_json(str(index_path)) as index:
        gone: list[str] = []
        for value in index.values():
            entries = value.get("snapshots", [])
            kept = [e for i, e in enumerate(entries) if e["snapshot_id"] not in drop or i == len(entries) - 1]
            stay = {e["snapshot_id"] for e in kept}
            gone += [e["snapshot_id"] for e in entries if e["snapshot_id"] not in stay]
            value["snapshots"] = kept
        backup = index_path.with_name(f"_index.avant-purge-{datetime.now(UTC):%Y%m%dT%H%M%SZ}.json")
        shutil.copy2(index_path, backup)
        done.backup = str(backup)
        waiting = [snapshot_rel(s) for s in gone] + _journal(root)
        (root / JOURNAL).write_text(json.dumps(waiting), encoding="utf-8")
    for old in sorted(root.glob("_index.avant-purge-*.json"))[:-BACKUPS]:
        old.unlink()
    done.failed.clear()
    _delete_listed(store, done, progress)
    return done


def _journal(root: Path) -> list[str]:
    try:
        return json.loads((root / JOURNAL).read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):                         # rien en cours ; coupé pendant son écriture : l'index n'a pas encore changé
        return []


def unlink_all(root: Path, rels: list[str], done: Done, progress: Callable[[int, int], None] | None = None) -> None:
    """Supprime ces fichiers puis les dossiers de jour restés vides, et tient le compte dans `done`."""
    for n, rel in enumerate(rels, 1):
        path = root / rel
        try:
            size = path.stat().st_size
            path.unlink()
        except FileNotFoundError:
            continue
        except OSError:
            done.failed.append(rel)
            continue
        done.removed += 1
        done.bytes += size
        if progress:
            progress(n, len(rels))
    for day in {(root / rel).parent for rel in rels}:
        with contextlib.suppress(OSError):                          # pas vide, déjà parti, ou ouvert dans l'Explorateur
            day.rmdir()


def _delete_listed(store: DataStore, done: Done, progress: Callable[[int, int], None] | None) -> None:
    """Supprime les fichiers du journal qui n'ont plus de ligne d'index. Ceux qu'un autre programme tient ouverts y restent."""
    root = Path(store.root)
    waiting = _journal(root)
    if waiting:
        listed = {snapshot_rel(e["snapshot_id"]) for value in store.info().values() for e in value.get("snapshots", [])}
        waiting = [rel for rel in waiting if rel not in listed]     # index jamais réécrit, ou version revenue entre-temps
    unlink_all(root, waiting, done, progress)
    if done.failed:
        (root / JOURNAL).write_text(json.dumps(done.failed), encoding="utf-8")
    else:
        (root / JOURNAL).unlink(missing_ok=True)


def nightly_enabled() -> bool:
    return bool(settings.load().get(KEY_NIGHTLY))
