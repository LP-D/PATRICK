"""Arrêt d'une étude (CO13) : limite de temps et arrêt demandé par l'utilisateur.

Un fil d'exécution Python ne peut pas être tué de l'extérieur : c'est le calcul lui-même qui s'interrompt, en appelant `checkpoint()` dans ses
boucles longues (chaque séance du backtest, chaque réglage, chaque tirage). Hors d'un `guard`, `checkpoint()` ne fait rien. Limite connue : un
téléchargement déjà parti n'est pas coupé, l'arrêt prend effet quand il répond.
"""
from __future__ import annotations

import contextlib
import threading
import time
from collections.abc import Iterator


class StudyStopped(Exception):
    """Étude interrompue. Volontairement hors de la famille `ValueError` : une grille prend celle-ci pour un réglage impossible et continue."""


_local = threading.local()


@contextlib.contextmanager
def guard(deadline: float | None = None, stop: threading.Event | None = None, message: str = "Étude arrêtée : limite de temps dépassée.") -> Iterator[None]:
    """`deadline` : instant de `time.monotonic()` après lequel le calcul du fil courant s'arrête ; `stop` : arrêt demandé."""
    before = getattr(_local, "watch", None)
    _local.watch = (deadline, stop, message)
    try:
        yield
    finally:
        _local.watch = before


def checkpoint() -> None:
    watch = getattr(_local, "watch", None)
    if watch is None:
        return
    deadline, stop, message = watch
    if stop is not None and stop.is_set():
        raise StudyStopped("Étude arrêtée à votre demande.")
    if deadline is not None and time.monotonic() > deadline:
        raise StudyStopped(message)
