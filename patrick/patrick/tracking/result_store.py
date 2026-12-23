"""Résultats d'analyse gardés sur disque (OP28 et RA29, lot J, 2026-12-23), à côté de la base, dans le dossier `views/` de `webapp/view_cache.py`.

Une page d'analyse refait environ 1,5 s de tirages au hasard à graine fixée (permutations, bootstrap) à chaque ouverture, pour retrouver les mêmes
nombres. Ici, un résultat est relu tant que ses ENTRÉES n'ont pas bougé : la clé est l'empreinte des données elles-mêmes (prédictions, cours,
paramètres) et du code qui calcule. Une prédiction de plus, un cours révisé ou une correction du code donnent une autre clé, donc un nouveau
calcul ; il n'y a ni délai d'expiration ni résultat périmé.

Des fichiers plutôt que la table `shap_explanation_cache` : ouvrir une page n'attend jamais le verrou d'écriture qu'un entraînement tient sur la base.
Rien n'est gardé quand la connexion n'est pas la base de l'application (script de mesure, base en mémoire). Une panne du disque se traduit par un
calcul, jamais par une erreur."""
from __future__ import annotations

import contextlib
import functools
import hashlib
import json
import logging
import os
import sqlite3
import tempfile
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pandas as pd

from patrick.tracking import db as trackdb

logger = logging.getLogger("patrick.result_store")
MAX_FILES = 600                     # ~75 runs ouverts ; les plus anciens partent d'abord
_PREFIX = "result--"


@functools.lru_cache(maxsize=1)
def code_fingerprint() -> str:
    """Empreinte du code qui calcule : tout `analysis/` et `validation/`, plus la détection des régimes (large exprès : mieux vaut recalculer une fois de trop)."""
    root = Path(__file__).resolve().parent.parent
    digest = hashlib.blake2s(f"{np.__version__}|{pd.__version__}".encode())
    sources = [p for folder in ("analysis", "validation") for p in sorted((root / folder).glob("*.py"))]
    for path in (*sources, root / "features" / "regime_detection.py"):              # la section « régimes » s'en sert
        digest.update(path.name.encode() + path.read_bytes())
    return digest.hexdigest()


def fingerprint(*parts: object) -> str:
    """Empreinte d'un ensemble de données : tables et séries pandas par leur contenu et leur index, le reste par son JSON."""
    digest = hashlib.blake2s()
    for part in parts:
        if isinstance(part, (pd.DataFrame, pd.Series)):
            names = list(part.columns) if isinstance(part, pd.DataFrame) else [part.name]
            digest.update(repr(names).encode())
            digest.update(pd.util.hash_pandas_object(part, index=True).to_numpy().tobytes())
        else:
            digest.update(json.dumps(part, sort_keys=True, default=str).encode())
        digest.update(b"\x00")
    return digest.hexdigest()


def folder(conn: sqlite3.Connection) -> Path | None:
    """Le dossier des résultats si `conn` est la base de l'application, sinon `None` (rien n'est gardé)."""
    path = next((row[2] for row in conn.execute("PRAGMA database_list") if row[1] == "main"), "")
    default = trackdb.default_db_path()
    if not path or not os.path.exists(default) or not os.path.samefile(path, default):
        return None
    return Path(default).parent / "views"


def cached(conn: sqlite3.Connection, name: str, key: str, compute: Callable[[], dict]) -> dict:
    """Le résultat JSON de `compute()` pour ces entrées (`key` = `fingerprint(...)`), relu du disque s'il y est."""
    base = folder(conn)
    if base is None:
        return compute()
    path = base / f"{_PREFIX}{name}--{fingerprint(key, code_fingerprint())[:32]}.json"
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        with contextlib.suppress(OSError):
            os.utime(path)                                     # la date sert au ménage : garder ce qui est lu
        return value
    except (OSError, ValueError):
        pass
    value = compute()
    try:
        _write(path, value)
    except (OSError, TypeError, ValueError):
        logger.warning("résultat %s non gardé", name, exc_info=True)
    return value


def _write(path: Path, value: dict) -> None:
    text = json.dumps(value, ensure_ascii=False)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=_PREFIX, suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    finally:
        with contextlib.suppress(OSError):
            os.remove(tmp)
    _prune(path.parent)


def _prune(base: Path) -> None:
    files = []
    for path in base.glob(f"{_PREFIX}*.json"):
        with contextlib.suppress(OSError):
            files.append((path.stat().st_mtime, path))
    for _mtime, path in sorted(files, key=lambda f: f[0])[:max(0, len(files) - MAX_FILES)]:
        with contextlib.suppress(OSError):
            path.unlink()
