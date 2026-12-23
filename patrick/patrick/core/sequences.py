"""Découpage de listes, partagé par tout le paquet (une requête SQLite n'accepte qu'un nombre limité de paramètres)."""
from __future__ import annotations

from collections.abc import Iterator, Sequence
from typing import TypeVar

T = TypeVar("T")
SQL_CHUNK = 500


def chunked(items: Sequence[T], size: int = SQL_CHUNK) -> Iterator[list[T]]:
    """Tranches successives d'au plus `size` éléments, dans l'ordre."""
    for start in range(0, len(items), size):
        yield list(items[start:start + size])
