"""Caches en mémoire d'un run, bornés en octets (A3 et A30 des 200 idées, 2026-12-09).

Deux caches du moteur gardaient tout ce qu'ils voyaient, sans borne :
- les pools de variables de chaque coupure de pli (`engine._FoldPoolBuilder`), une trame par coupure ;
- (nouveau, A3) les plis préparés (`engine._FoldContext.prepare`) : X/y d'entraînement et de test, mis à l'échelle, poids d'unicité.
  Le réglage Optuna, le diagnostic du holdout et la comparaison au repère redemandent des plis que le balayage a déjà préparés
  (même horizon, même pli, même régime) : ils sont relus au lieu d'être reconstruits.

`ByteLRU` évince le moins récemment lu dès que la somme des tailles dépasse son plafond. Un élément évincé est simplement recalculé
à la demande suivante : le calcul est déterministe (le pool relu du cache disque `features/pool_cache`, sans perte), donc le résultat
d'un run ne dépend ni du plafond ni des évictions -- seule la durée change (vérifié par les empreintes du benchmark).

Plafond : `PATRICK_RUN_CACHE_MB` (les deux caches d'un run se le partagent à parts égales) ; par défaut 15 % de la mémoire disponible
au démarrage du run, entre 256 Mo et 2 Go.
"""
from __future__ import annotations

import os
from collections import OrderedDict
from collections.abc import Callable, Hashable
from dataclasses import fields, is_dataclass
from typing import Any

import numpy as np
import pandas as pd

ENV_MB = "PATRICK_RUN_CACHE_MB"
DEFAULT_SHARE = 0.15
MIN_BYTES = 256 * 1024**2
MAX_BYTES = 2 * 1024**3
_MISSING = object()


def nbytes(value: Any) -> int:
    """Taille approximative en mémoire : tableaux numpy, trames et séries pandas, et les champs d'une dataclass (récursif)."""
    if value is None:
        return 0
    if isinstance(value, np.ndarray):
        return int(value.nbytes)
    if isinstance(value, pd.DataFrame):
        return int(value.memory_usage(index=True, deep=False).sum())
    if isinstance(value, pd.Series):
        return int(value.memory_usage(index=True, deep=False))
    if is_dataclass(value) and not isinstance(value, type):
        return sum(nbytes(getattr(value, f.name)) for f in fields(value)) + 64
    if isinstance(value, dict):
        return sum(nbytes(v) for v in value.values()) + 64 * len(value)
    if isinstance(value, (list, tuple)):
        return sum(nbytes(v) for v in value) if value and isinstance(value[0], (np.ndarray, pd.DataFrame)) else 8 * len(value) + 56
    return 64


def run_budget_bytes(available_bytes: int | None = None) -> int:
    """Plafond total des caches d'un run (voir l'en-tête du module)."""
    raw = os.environ.get(ENV_MB, "").strip()
    if raw:
        try:
            return max(0, int(float(raw) * 1024**2))
        except ValueError:
            pass
    if available_bytes is None:
        import psutil
        available_bytes = int(psutil.virtual_memory().available)
    return int(min(MAX_BYTES, max(MIN_BYTES, available_bytes * DEFAULT_SHARE)))


class ByteLRU:
    """Dictionnaire borné en octets, du moins récemment lu au plus récent. Un élément plus gros que le plafond n'est pas gardé."""

    def __init__(self, max_bytes: int, sizeof: Callable[[Any], int] = nbytes):
        self.max_bytes = max(0, int(max_bytes))
        self.sizeof = sizeof
        self._data: OrderedDict[Hashable, tuple[Any, int]] = OrderedDict()
        self.bytes = 0
        self.hits = 0
        self.misses = 0
        self.evictions = 0

    def __len__(self) -> int:
        return len(self._data)

    def __contains__(self, key: Hashable) -> bool:
        return key in self._data

    def get(self, key: Hashable, default: Any = None) -> Any:
        item = self._data.get(key, _MISSING)
        if item is _MISSING:
            self.misses += 1
            return default
        self._data.move_to_end(key)
        self.hits += 1
        return item[0]

    def put(self, key: Hashable, value: Any) -> None:
        size = self.sizeof(value)
        if key in self._data:
            self.bytes -= self._data.pop(key)[1]
        if size > self.max_bytes:
            return
        self._data[key] = (value, size)
        self.bytes += size
        while self.bytes > self.max_bytes and self._data:
            _, (_, old) = self._data.popitem(last=False)
            self.bytes -= old
            self.evictions += 1

    def get_or_compute(self, key: Hashable, compute: Callable[[], Any]) -> Any:
        item = self._data.get(key, _MISSING)
        if item is not _MISSING:
            self._data.move_to_end(key)
            self.hits += 1
            return item[0]
        self.misses += 1
        value = compute()
        self.put(key, value)
        return value

    def stats(self) -> dict:
        return {"entries": len(self._data), "mb": round(self.bytes / 1024**2, 1), "cap_mb": round(self.max_bytes / 1024**2, 1),
                "hits": self.hits, "misses": self.misses, "evictions": self.evictions}
