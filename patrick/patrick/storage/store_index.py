"""Rend leur ligne d'index aux fichiers de cours qui l'ont perdue (`patrick storage repair-store-index`).

Jusqu'au 13/12/2026 deux programmes qui enregistraient en même temps se volaient des lignes de `_index.json` (cf. `data.store.update_json`,
qui l'empêche depuis) : le fichier parquet restait sur le disque, sans ligne. Un run qui cite cette version se rabat alors sur la plus
récente et `patrick resume` échoue. La réparation relit ces fichiers et les réinscrit :

- la clé se retrouve parmi celles de l'index (le nom du fichier porte sa forme transformée : `^` devient `IDX_`, `/` devient `_`) ;
- l'empreinte vient du nom du fichier, jamais d'un recalcul : relu depuis le disque, un même tableau ne redonne pas toujours la sienne ;
- `pit_version` (règle de publication sous laquelle le tableau a été construit) n'est écrite nulle part dans le fichier : elle reste absente,
  donc cette version n'est jamais reprise pour prolonger une série (`history_repair`) ;
- la dernière ligne d'une clé, celle que lisent `latest_entry` et `load`, ne change jamais."""
from __future__ import annotations

import re
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

from patrick.data.store import DataStore, frame_span, snapshot_rel, update_json

_FILE_RE = re.compile(r"(?P<safe_key>.+)__(?P<hash>[0-9a-f]+)\.parquet")


@dataclass
class Repair:
    files: int = 0                                              # fichiers parquet présents
    added: list[str] = field(default_factory=list)              # versions réinscrites (ou à réinscrire, en essai à blanc)
    before_last: list[str] = field(default_factory=list)        # parmi elles, plus récentes que la dernière ligne de leur clé
    unreadable: list[str] = field(default_factory=list)         # fichiers coupés ou abîmés : pas de ligne, `load` échouerait
    unknown_key: list[str] = field(default_factory=list)        # aucune clé de l'index, ou plusieurs, ne correspond au nom
    backup: str | None = None                                   # copie de l'index d'avant


def _when(entry: dict) -> datetime:
    stamp = datetime.fromisoformat(entry.get("created_at") or entry["snapshot_id"].split("__", 1)[0])
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=UTC)


def _place(entries: list[dict], entry: dict) -> int:
    """Juste avant la première version plus récente : qui parcourt la liste et garde la dernière version d'avant une date ne tombe ainsi
    jamais sur celle-ci à la place d'une plus récente, même dans une liste qui n'est pas triée (un contenu confirmé part en fin de liste).
    Et jamais en dernier."""
    when = _when(entry)
    later = next((i for i, e in enumerate(entries) if _when(e) > when), len(entries))
    return max(0, min(later, len(entries) - 1))


def adopt(store: DataStore, remote: dict[str, dict]) -> int:
    """Ajoute à l'index les versions venues d'un autre PC (`{clé: {"snapshots": [...]}}`, chemins déjà locaux) dont le fichier est ici et la
    ligne absente ; rend leur nombre. Une clé connue ici garde sa dernière ligne : `latest_entry` et `load` ne reculent pas sur une version
    plus ancienne de l'autre PC. Une clé inconnue garde l'ordre reçu. Le verrou n'est pris que s'il y a une ligne à ajouter."""
    def known(index: dict, key: str) -> set[str]:
        return {e["snapshot_id"] for e in index.get(key, {}).get("snapshots", [])}

    before = store.info()                                        # fichiers contrôlés avant de prendre le verrou
    arrived = {key: [e for e in value["snapshots"] if e["snapshot_id"] not in known(before, key) and Path(e["path"]).exists()]
               for key, value in remote.items()}
    if not any(arrived.values()):
        return 0
    added = 0
    with update_json(store._index_path()) as index:
        for key, entries in arrived.items():
            seen = known(index, key)
            new = [e for e in entries if e["snapshot_id"] not in seen]
            if not new:
                continue
            here = index.setdefault(key, {**remote[key], "snapshots": []})["snapshots"]
            if here:
                for entry in sorted(new, key=_when):
                    here.insert(_place(here, entry), entry)
            else:
                here.extend(new)
            added += len(new)
    return added


def _created_at(path: Path, day: str) -> str:
    """Date d'écriture du fichier ; à défaut (fichier recopié plus tard depuis l'autre PC) la fin du jour porté par son dossier."""
    written = datetime.fromtimestamp(path.stat().st_mtime, UTC)
    return written.isoformat() if written.date().isoformat() == day else f"{day}T23:59:59+00:00"


def repair(store: DataStore, *, dry_run: bool = False, progress: Callable[[int, int], None] | None = None) -> Repair:
    """Réinscrit les fichiers présents sans ligne. Les fichiers sont relus hors du verrou de l'index, les lignes ajoutées à une lecture fraîche
    sous le verrou, après copie de l'index d'avant. `dry_run` : lit et compte, n'écrit rien."""
    out = Repair()
    index = store.info()
    listed = {e["snapshot_id"] for v in index.values() for e in v.get("snapshots", [])}
    keys: dict[str, list[str]] = {}
    for key in index:
        keys.setdefault(store._safe_key(key), []).append(key)

    orphans = []
    for path in sorted(Path(store.root).glob("snapshot=*/*.parquet")):
        out.files += 1
        day = path.parent.name.removeprefix("snapshot=")
        if f"{day}__{path.stem}" not in listed:
            orphans.append((path, day))

    found: list[tuple[str, dict]] = []
    for n, (path, day) in enumerate(orphans, 1):
        snapshot_id = f"{day}__{path.stem}"
        m = _FILE_RE.fullmatch(path.name)
        candidates = keys.get(m["safe_key"], []) if m else []
        if m is None or len(candidates) != 1:
            out.unknown_key.append(snapshot_id)
            continue
        try:
            span = frame_span(pd.read_parquet(path))
        except (OSError, ValueError):                            # disque plein du 14/11/2026 et avant : fichier coupé
            out.unreadable.append(snapshot_id)
            continue
        found.append((candidates[0], {"snapshot_id": snapshot_id, "content_hash": m["hash"], "path": str(path), **span,
                                      "created_at": _created_at(path, day), "recovered_at": datetime.now(UTC).isoformat()}))
        if progress:
            progress(n, len(orphans))
    found.sort(key=lambda f: _when(f[1]))

    if dry_run or not found:
        _insert(index, found, out)
        return out
    index_path = Path(store._index_path())
    with update_json(str(index_path)) as fresh:
        backup = index_path.with_name(f"_index.avant-reparation-{datetime.now(UTC):%Y%m%dT%H%M%SZ}.json")
        shutil.copy2(index_path, backup)
        out.backup = str(backup)
        _insert(fresh, found, out)
    return out


def _insert(index: dict, found: list[tuple[str, dict]], out: Repair) -> None:
    for key, entry in found:
        entries = index[key]["snapshots"]
        if any(e["snapshot_id"] == entry["snapshot_id"] for e in entries):
            continue                                             # inscrite entre-temps par le programme qui venait d'écrire le fichier
        if entries and _when(entry) > _when(entries[-1]):
            out.before_last.append(entry["snapshot_id"])
        entries.insert(_place(entries, entry), entry)
        out.added.append(entry["snapshot_id"])


UNREAD_DAYS = 90


def access_dates_kept() -> bool | None:
    """Windows note-t-il la date de lecture des fichiers ? None : inconnu (autre système, réglage absent)."""
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\FileSystem") as key:
            value = winreg.QueryValueEx(key, "NtfsDisableLastAccessUpdate")[0]
    except (ImportError, OSError):
        return None
    return not value & 1                                         # 0 et 2 : dates tenues ; 1 et 3 : coupées (bit haut : réglé par le système)


def unread(store: DataStore, days: int = UNREAD_DAYS, now: datetime | None = None) -> list[dict]:
    """OP26 : versions de cours ni écrites ni lues depuis `days` jours, par série : `[{"key", "files", "bytes", "last_read"}]`, les plus lourdes
    d'abord. La date de lecture est celle de Windows : une sauvegarde, un antivirus ou l'envoi au partage qui ouvre le fichier compte aussi,
    donc la liste oublie des fichiers mais n'en accuse aucun à tort. Rien n'est supprimé ni même ouvert."""
    limit = (now or datetime.now(UTC)).timestamp() - days * 86400
    out: dict[str, dict] = {}
    for key, value in store.info().items():
        for entry in value.get("snapshots", []):
            try:
                st = Path(store.root, snapshot_rel(entry["snapshot_id"])).stat()
            except OSError:
                continue
            read = max(st.st_atime, st.st_mtime)
            if read >= limit:
                continue
            row = out.setdefault(key, {"key": key, "files": 0, "bytes": 0, "last_read": read})
            row["files"] += 1
            row["bytes"] += st.st_size
            row["last_read"] = max(row["last_read"], read)
    return sorted(out.values(), key=lambda r: (-r["bytes"], r["key"]))
