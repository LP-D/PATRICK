"""Où passe le temps d'une requête (RA21 et RA22 des 300 idées, 23/12/2026) : base, rendu, reste.

Un `Timing` est posé pour la durée d'une requête HTTP (`TimingMiddleware`) ou d'un calcul de vue (`measured`). `tracking.db.connect` ouvre alors
une connexion qui compte le temps passé dans SQLite, lignes lues comprises : l'essentiel d'une lecture se fait pendant le parcours du curseur, pas
pendant `execute`. Hors mesure (entraînement, commandes), la connexion est celle de `sqlite3`, sans aucun surcoût.

- La réponse porte l'en-tête `Server-Timing` (`db`, `render`, `calc`, `total`), lu par l'onglet Réseau du navigateur.
- Une requête SQL dont le total atteint `SLOW_SQL_S` est écrite au journal avec la route ou la vue qui l'a lancée ; son texte seulement, jamais
  les valeurs : elles peuvent venir du patrimoine."""
from __future__ import annotations

import contextlib
import logging
import re
import sqlite3
import time
from collections.abc import Iterator
from contextvars import ContextVar

logger = logging.getLogger("patrick.slow_sql")
SLOW_SQL_S = 1.0
_FETCH_BLOCK = 500                           # lignes lues d'un coup en parcourant un curseur : une mesure par bloc, pas par ligne

_current: ContextVar[Timing | None] = ContextVar("patrick_request_timing", default=None)


class Timing:
    def __init__(self) -> None:
        self.started = time.perf_counter()
        self.db_s = self.render_s = 0.0
        self.statements: dict[str, list] = {}               # texte SQL -> [exécutions, secondes]

    def add_sql(self, sql: str, seconds: float, runs: int = 0) -> None:
        self.db_s += seconds
        entry = self.statements.setdefault(sql, [0, 0.0])
        entry[0] += runs
        entry[1] += seconds

    def header(self) -> str:
        total = time.perf_counter() - self.started
        parts = {"db": self.db_s, "render": self.render_s, "calc": max(0.0, total - self.db_s - self.render_s), "total": total}
        return ", ".join(f"{name};dur={1000 * seconds:.1f}" for name, seconds in parts.items())

    def log_slow(self, label: str) -> None:
        for sql, (runs, seconds) in self.statements.items():
            if seconds >= SLOW_SQL_S:
                logger.warning("SQL lent : %.1f s en %d exécution(s), %s : %s", seconds, runs, label, public_sql(sql))


def public_sql(sql: str) -> str:
    """Le texte d'une requête sans ses valeurs : chaînes et nombres écrits en dur, listes de `?` et blancs réduits, 400 caractères au plus."""
    text = re.sub(r"'(?:[^']|'')*'", "'…'", " ".join(sql.split()))
    text = re.sub(r"\b\d+(?:\.\d+)?\b", "0", text)
    return re.sub(r"\?(?:\s*,\s*\?)+", "?, …", text)[:400]


class _TimedCursor(sqlite3.Cursor):
    _sql = ""

    def _timed(self, call, *args, runs: int = 0):
        started = time.perf_counter()
        try:
            return call(*args)
        finally:
            timing = _current.get()
            if timing is not None:
                timing.add_sql(self._sql, time.perf_counter() - started, runs)

    def execute(self, sql, *args):
        self._sql = sql
        return self._timed(super().execute, sql, *args, runs=1)

    def executemany(self, sql, *args):
        self._sql = sql
        return self._timed(super().executemany, sql, *args, runs=1)

    def fetchone(self):
        return self._timed(super().fetchone)

    def fetchmany(self, *args):
        return self._timed(super().fetchmany, *args)

    def fetchall(self):
        return self._timed(super().fetchall)

    def __iter__(self):
        while rows := self.fetchmany(_FETCH_BLOCK):
            yield from rows


class _TimedConnection(sqlite3.Connection):
    def cursor(self, factory=_TimedCursor):
        return super().cursor(factory)

    def execute(self, *args):                    # la version de `sqlite3` crée son curseur sans passer par `cursor()`
        return self.cursor().execute(*args)

    def executemany(self, *args):
        return self.cursor().executemany(*args)


def connection_class() -> type[sqlite3.Connection]:
    return _TimedConnection if _current.get() is not None else sqlite3.Connection


@contextlib.contextmanager
def rendering() -> Iterator[None]:
    """Temps de rendu d'un gabarit ; les lectures de la base faites pendant le rendu restent comptées dans `db`."""
    timing = _current.get()
    if timing is None:
        yield
        return
    started, db_before = time.perf_counter(), timing.db_s
    try:
        yield
    finally:
        timing.render_s += time.perf_counter() - started - (timing.db_s - db_before)


@contextlib.contextmanager
def measured(label: str) -> Iterator[Timing]:
    """Un calcul hors requête (vue recalculée en tâche de fond) : ses requêtes SQL lentes vont au journal sous `label`."""
    timing = Timing()
    token = _current.set(timing)
    try:
        yield timing
    finally:
        _current.reset(token)
        timing.log_slow(label)


class TimingMiddleware:
    """Middleware ASGI pur : il ne met jamais une réponse en attente (un flux `text/event-stream` part ligne à ligne)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"].startswith("/static/"):
            await self.app(scope, receive, send)
            return
        timing = Timing()

        async def send_timed(message):
            if message["type"] == "http.response.start":
                message = {**message, "headers": [*message.get("headers", ()), (b"server-timing", timing.header().encode())]}
            await send(message)

        token = _current.set(timing)
        try:
            await self.app(scope, receive, send_timed)
        finally:
            _current.reset(token)
            route = getattr(scope.get("route"), "path", None) or scope["path"]
            timing.log_slow(f"{scope['method']} {route}")
