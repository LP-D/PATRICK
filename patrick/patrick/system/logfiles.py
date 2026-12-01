"""Journaux qui ne grossissent plus sans fin.

Les journaux de PATRICK sont ouverts en ajout par des processus lancés à part (tâches planifiées, serveur, worker) et jamais tournés :
au 30/11/2026, `serve-stable.log` pesait 272 Mo, `serve-stable.log.err` 93 Mo (95 000 avertissements de `arch`) et `backups/backup.log`
710 Mo. La rotation se fait à l'OUVERTURE, par le processus qui va écrire, avant qu'il ne tienne le fichier : sous Windows on ne renomme
pas un fichier qu'un autre processus garde ouvert (un `RotatingFileHandler` échouerait au milieu d'une nuit). Si le renommage échoue
quand même (fichier tenu par un autre processus), on n'insiste pas : on écrit à la suite, la rotation se fera à la prochaine ouverture.
"""
from __future__ import annotations

import contextlib
import os
from pathlib import Path

DEFAULT_MAX_BYTES = 20 * 1024 * 1024


def rotate_if_large(path: str | os.PathLike, max_bytes: int = DEFAULT_MAX_BYTES) -> bool:
    """Si `path` dépasse `max_bytes`, il devient `<path>.1` (l'ancien `.1` est remplacé). Vrai si la rotation a eu lieu."""
    target = Path(path)
    try:
        if target.stat().st_size <= max_bytes:
            return False
    except OSError:
        return False                                   # pas encore de journal
    try:
        os.replace(target, target.with_name(target.name + ".1"))
    except OSError:
        return False
    return True


def tail_text(path: str | os.PathLike, lines: int = 8, max_bytes: int = 64 * 1024) -> str:
    """Les `lines` dernières lignes d'un journal en ne lisant que sa fin (au lieu de tout le fichier)."""
    with contextlib.suppress(OSError), open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        f.seek(max(0, f.tell() - max_bytes))
        return "\n".join(f.read().decode("utf-8", errors="replace").splitlines()[-lines:])
    return ""
