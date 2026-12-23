"""Entraînement suspendu pendant que quelqu'un se sert du PC (OP16, 23/12/2026). DÉSACTIVÉ tant que ce n'est pas réglé.

Réglage de ce PC `training_quiet_minutes` (page Santé) : N minutes sans clavier ni souris avant que l'entraînement tourne. Tant que la dernière
frappe est plus récente, le run en cours s'arrête à son prochain point de pause -- les mêmes que le bouton « Pause » -- et reprend tout seul.

Seul le worker d'entraînement le lit (`worker._pause_gate`, `_ProgressCapture`). Les passes de prédictions, de nuit ou de l'application, ne le
consultent jamais : un signal du jour ne se reporte pas. L'attente est inscrite dans `machine_idle`, donc hors de la durée du run."""
from __future__ import annotations

import ctypes
import logging
import sqlite3
import sys
import time
from collections.abc import Callable

from patrick.core import settings

logger = logging.getLogger(__name__)

KEY = "training_quiet_minutes"
MAX_MINUTES = 240
CHECK_S = 5.0


class _LastInput(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]


def quiet_minutes() -> int:
    """Minutes de calme demandées ; 0 = désactivé (réglage absent ou inutilisable)."""
    try:
        value = int(settings.load().get(KEY) or 0)
    except (TypeError, ValueError):
        return 0
    return value if 0 < value <= MAX_MINUTES else 0


def set_quiet_minutes(value) -> int:
    settings.save({KEY: value or None})
    kept = quiet_minutes()
    settings.save({KEY: kept or None})
    return kept


def idle_seconds() -> float | None:
    """Secondes depuis la dernière frappe ou le dernier mouvement de souris de la session Windows ; None ailleurs, ou si Windows refuse."""
    if sys.platform != "win32":
        return None
    try:
        info = _LastInput(cbSize=ctypes.sizeof(_LastInput))
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
            return None
        return ((ctypes.windll.kernel32.GetTickCount() & 0xFFFFFFFF) - info.dwTime) % 2**32 / 1000      # le compteur repart de zéro tous les 49 jours
    except (AttributeError, OSError):
        return None


def active() -> bool:
    """Le réglage est actif et le PC a servi il y a moins de N minutes."""
    minutes = quiet_minutes()
    if not minutes:
        return False
    idle = idle_seconds()
    return idle is not None and idle < minutes * 60


def wait_until_quiet(conn: sqlite3.Connection, job_id: str, sleep: Callable[[float], None] = time.sleep) -> None:
    """Attend la fin de l'activité ; l'attente finie est notée (raison `user`) pour ne pas compter dans la durée du run."""
    if not active():
        return
    begun = conn.execute("SELECT datetime('now')").fetchone()[0]
    while True:
        sleep(CHECK_S)
        if not active():
            break
    try:
        with conn:
            conn.execute("INSERT INTO machine_idle (started_at, ended_at, reason, job_id) VALUES (?, datetime('now'), 'user', ?)", (begun, job_id))
    except sqlite3.Error as exc:
        logger.warning("suspension non consignée : %s", exc)
