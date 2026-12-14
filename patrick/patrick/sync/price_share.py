"""Cours du dossier partagé dont plus aucun run n'a besoin (`patrick storage prune-share`, ADR 0041).

Jusqu'au 14/12/2026 une publication complète copiait tout le magasin : 116 414 fichiers, 231 Go, pour 6 Go cités. Elle ne publie plus que
les versions citées, et un envoi n'efface jamais rien : les anciens fichiers restent là tant que cette commande ne les retire pas.

Gardés : les versions que citent la base du partage, les lots (`packets`) et la base de ce PC, et les fichiers des `price_history.KEEP_DAYS`
derniers jours (un run de l'autre PC peut en citer un sans être encore arrivé ici). Rien n'est supprimé tant que le manifeste annonce encore
un de ces fichiers : l'autre PC vérifie la présence de chaque fichier annoncé, et sa fusion s'arrêterait."""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from patrick.data.store import snapshot_rel
from patrick.storage import price_history
from patrick.sync import core, packets
from patrick.sync import tree as sync_tree
from patrick.tracking import db as trackdb


@dataclass
class SharePlan:
    files: int = 0
    bytes: int = 0
    drop: dict[str, int] = field(default_factory=dict)              # `snapshot=<jour>/<fichier>.parquet` -> octets
    announced: int = 0                                              # fichiers à retirer que le manifeste annonce encore

    @property
    def drop_bytes(self) -> int:
        return sum(self.drop.values())


def _share_cited(root: Path) -> set[str]:
    db = root / sync_tree.DB_REL
    if not db.is_file():
        raise core.SyncError(f"Pas de base dans le dossier partagé ({db}) : rien ne dit quels cours ses runs citent.")
    conn = sqlite3.connect(db.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
    try:
        return trackdb.cited_snapshots(conn)
    except sqlite3.Error as exc:
        raise core.SyncError(f"La base du partage est illisible pour l'instant ({exc}) : réessaie quand Google Drive aura fini.") from exc
    finally:
        conn.close()


def _packet_files(root: Path) -> set[str]:
    """Cours annoncés par les lots de tous les PC. Un lot illisible arrête tout : ses fichiers passeraient pour inutiles."""
    out: set[str] = set()
    for path in sorted((root / packets.DIR).glob("*/*.json")):
        try:
            out.update(rel.removeprefix("store/") for rel in json.loads(path.read_text(encoding="utf-8"))["tree"])
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise core.SyncError(f"Lot illisible : {path.parent.name}/{path.name} ({exc}). Réessaie quand Google Drive aura fini.") from exc
    return out


def plan(folder: str, conn: sqlite3.Connection, *, now: datetime | None = None) -> SharePlan:
    """Ce qui partirait du dossier partagé. Lecture seule. `conn` : la base de ce PC."""
    root = Path(folder)
    if not (root / core.MANIFEST).is_file():
        raise core.SyncError(f"Pas de partage PATRICK dans ce dossier : {folder}")
    manifest = core._read_manifest(root / core.MANIFEST)
    if not sync_tree.is_tree(manifest):
        raise core.SyncError("Le partage est encore à l'ancien format (archives) : fais d'abord une publication complète.")
    keep = {snapshot_rel(s) for s in _share_cited(root) | trackdb.cited_snapshots(conn)} | _packet_files(root)
    first_day = ((now or datetime.now(UTC)) - timedelta(days=price_history.KEEP_DAYS)).date().isoformat()
    sizes = price_history.files_on_disk(root / "store")
    out = SharePlan(len(sizes), sum(sizes.values()))
    out.drop = {rel: size for rel, size in sizes.items() if rel not in keep and rel.removeprefix("snapshot=") < first_day}
    out.announced = sum(f"store/{rel}" in manifest["tree"] for rel in out.drop)
    return out


def apply(folder: str, conn: sqlite3.Connection, *, now: datetime | None = None,
          progress: Callable[[int, int], None] | None = None) -> price_history.Done:
    """Retire du dossier partagé les fichiers de `plan`, refait juste avant. Reprenable : relancer continue."""
    done = price_history.Done()
    with core.exchange_lock():
        todo = plan(folder, conn, now=now)
        if todo.announced:
            raise core.SyncError(f"Le partage annonce encore {todo.announced} de ces fichiers : fais d'abord une publication complète "
                                 "(`patrick sync push`) avec cette version de PATRICK, sinon la fusion de l'autre PC échouerait.")
        price_history.unlink_all(Path(folder) / "store", list(todo.drop), done, progress)
    return done
