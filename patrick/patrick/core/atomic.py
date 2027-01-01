"""Écrire un fichier sans jamais en laisser un à moitié écrit : tout part dans un fichier provisoire, puis un renommage le met en place (DN19).

Trois précautions, réécrites jusque-là de mémoire dans chaque module : un nom provisoire propre à l'écrivain (deux programmes qui écrivent le même
fichier ne se coupent pas la parole), le fichier provisoire retiré après un échec, et la reprise du renommage (sous Windows, un fichier qu'un
autre programme lit à cet instant refuse d'être remplacé)."""
from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Callable
from pathlib import Path

ATTEMPTS = 10


def replace(tmp: Path | str, path: Path | str) -> None:
    """`os.replace` repris pendant environ deux secondes si `path` est ouvert ailleurs."""
    for attempt in range(ATTEMPTS):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == ATTEMPTS - 1:
                raise
            time.sleep(0.05 * (attempt + 1))


def write(path: Path | str, fill: Callable[[Path], object]) -> None:
    """`fill(provisoire)` écrit le contenu ; `path` ne change qu'une fois le fichier complet. Le dossier est créé s'il manque."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}-{threading.get_ident()}.tmp")
    try:
        fill(tmp)
        replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def write_bytes(path: Path | str, data: bytes) -> None:
    write(path, lambda tmp: tmp.write_bytes(data))


def write_text(path: Path | str, text: str) -> None:
    """UTF-8, fins de ligne telles quelles sur tout système."""
    write_bytes(path, text.encode("utf-8"))


def write_json(path: Path | str, value, **options) -> None:
    """`options` : celles de `json.dumps` (accents gardés par défaut)."""
    write_text(path, json.dumps(value, **{"ensure_ascii": False, **options}))
