"""Progression d'un run poussée au navigateur (Server-Sent Events) au lieu d'être interrogée (A18 des 200 idées, 2026-12-09).

Avant : la page d'un run demandait `/runs/{id}/status` toutes les 1,5 s, chaque appel relisant le job et réécrivant tout son journal,
même quand rien n'avait bougé. Maintenant `GET /api/runs/{id}/status/stream` garde une connexion ouverte :
- chaque seconde, une seule lecture presque gratuite, `PRAGMA data_version` sur une connexion gardée ouverte : le nombre ne change que
  si un autre processus a écrit dans la base ; tant qu'il ne bouge pas, le job n'est pas relu (une relecture toutes les 5 s quand même :
  le temps écoulé et l'estimation du reste avancent sans écriture) ;
- l'état n'est envoyé que s'il a changé ; un commentaire toutes les 15 s garde la connexion ouverte à travers les proxys ;
- le flux se ferme à la fin du run (terminé, en erreur) ou quand l'onglet part. Le navigateur sans `EventSource`, ou dont le flux tombe,
  revient à l'interrogation d'avant (`static/app.js`).
"""
from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
import time
from collections.abc import AsyncIterator, Callable

TICK_S = 1.0
REFRESH_S = 5.0
PING_S = 15.0
FINAL_STATUSES = ("done", "error", "failed", "stopped")


class DataVersion:
    """`PRAGMA data_version` d'une connexion en lecture seule gardée ouverte (une par processus, protégée par un verrou)."""

    def __init__(self, db_path: str):
        self.db_path = db_path
        self._conn: sqlite3.Connection | None = None
        self._lock = threading.Lock()

    def read(self) -> int | None:
        with self._lock:
            try:
                if self._conn is None:
                    self._conn = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True, check_same_thread=False, timeout=1.0)
                return int(self._conn.execute("PRAGMA data_version").fetchone()[0])
            except sqlite3.Error:
                self._conn = None
                return None                                   # base inaccessible un instant : on relira le job


_versions: dict[str, DataVersion] = {}
_versions_lock = threading.Lock()


def data_version(db_path: str) -> DataVersion:
    with _versions_lock:
        if db_path not in _versions:
            _versions[db_path] = DataVersion(db_path)
        return _versions[db_path]


def sse(payload: dict) -> str:
    return "data: " + json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str) + "\n\n"


async def status_events(build: Callable[[], dict | None], version: Callable[[], int | None], is_disconnected: Callable,
                        tick_s: float = TICK_S, refresh_s: float = REFRESH_S, ping_s: float = PING_S,
                        max_s: float | None = None) -> AsyncIterator[str]:
    """Le flux : `build()` (lecture du job, dans un fil) seulement quand `version()` change ou toutes les `refresh_s` secondes ;
    un événement seulement quand l'état change. Fin : run terminé, `build()` vide (run disparu), client parti, ou `max_s`."""
    last_payload: str | None = None
    last_version: object = object()
    last_build = last_sent = 0.0
    started = time.monotonic()
    while True:
        if await is_disconnected():
            return
        now = time.monotonic()
        v = await asyncio.to_thread(version)
        if v is None or v != last_version or now - last_build >= refresh_s:
            last_version, last_build = v, now
            state = await asyncio.to_thread(build)
            if state is None:
                return
            text = sse(state)
            if text != last_payload:
                last_payload, last_sent = text, now
                yield text
            if state.get("status") in FINAL_STATUSES:
                return
        if now - last_sent >= ping_s:
            last_sent = now
            yield ": ping\n\n"
        if max_s is not None and now - started >= max_s:
            return
        await asyncio.sleep(tick_s)
