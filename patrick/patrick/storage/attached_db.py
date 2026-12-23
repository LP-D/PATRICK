"""Échange de tables entre deux bases SQLite, le fichier de l'autre PC étant attaché sous `src`.

Socle commun du partage des fonds (`fund/share.py`) et du patrimoine (`wealth/share.py`) : mêmes connexions, même copie limitée aux colonnes
que les deux versions connaissent, même contrôle des versions de schéma. Les règles de fusion, elles, restent dans chaque module.
"""
from __future__ import annotations

import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path


def uri(path: str | Path, mode: str) -> str:
    return Path(path).resolve().as_uri() + f"?mode={mode}"


def columns(conn: sqlite3.Connection, schema: str, table: str) -> list[str]:
    return [r[1] for r in conn.execute(f'PRAGMA {schema}.table_info("{table}")')]


def shared_columns(conn: sqlite3.Connection, table: str, *, skip: tuple[str, ...] = ()) -> list[str]:
    """Colonnes de `main.table` que `src.table` a aussi, dans l'ordre de `main`."""
    src = set(columns(conn, "src", table))
    return [c for c in columns(conn, "main", table) if c in src and c not in skip]


def csv(cols: list[str]) -> str:
    return ", ".join(f'"{c}"' for c in cols)


def copy_tables(conn: sqlite3.Connection, tables: Sequence[str]) -> None:
    """Recopie chaque table de `src` dans `main` (colonnes communes)."""
    for table in tables:
        cols = csv(shared_columns(conn, table))
        conn.execute(f'INSERT INTO main."{table}" ({cols}) SELECT {cols} FROM src."{table}"')


@contextmanager
def exported(db_path: str, dest: Path, tables: Sequence[str]) -> Iterator[sqlite3.Connection]:
    """Remplit `dest`, base déjà migrée et vide, avec les `tables` de `db_path` (ouverte en lecture seule) ; donne la connexion à `dest`."""
    conn = sqlite3.connect(uri(dest, "rwc"), uri=True, isolation_level=None)
    try:
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("PRAGMA journal_mode = DELETE")
        conn.execute("ATTACH DATABASE ? AS src", (uri(db_path, "ro"),))
        conn.execute("BEGIN")
        copy_tables(conn, tables)
        conn.execute("COMMIT")
        yield conn
        conn.execute("DETACH DATABASE src")
    finally:
        conn.close()


def schema_versions(conn: sqlite3.Connection) -> tuple[int, int]:
    """Versions de schéma (`main`, `src`)."""
    mine, theirs = (conn.execute(f"SELECT COALESCE(MAX(version), 0) FROM {schema}.schema_version").fetchone()[0] for schema in ("main", "src"))
    return mine, theirs
