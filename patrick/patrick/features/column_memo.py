"""Mémoire, le temps d'une passe de prédictions, des variables calculées colonne par colonne.

Une passe prédit avec tous les champions, cible par cible : les 6 à 10 horizons d'une cible reconstruisent chacun leur pool de
variables (`pipeline.engine.build_full_feature_pool`) sur les séries dont ils ont besoin (`restrict_to_required_series`). Leurs
jeux de séries diffèrent presque toujours un peu, donc le cache disque (`features/pool_cache.py`, une clé par cadre brut entier)
ne se partage pas entre eux, et la plupart des séries étaient recalculées à chaque horizon -- les modèles paramétriques
(EGARCH, Kalman, HMM, ARIMA, filtre particulaire) refaisaient le même ajustement sur la même série jusqu'à dix fois.

Or les variables d'une série ne dépendent que de cette série et des réglages de variables : techniques, pics, vol, cycles longs,
modèles paramétriques. Cette mémoire garde, pour chaque série déjà vue pendant la passe, les morceaux de pool qu'elle a donnés.
La clé contient les OCTETS EXACTS de la série (valeurs, index, type, fréquence), son nom, l'étape et tout ce qui règle le calcul
(variables du run, bornes d'ajustement, calcul dans le processus ou dans des workers) : un morceau relu est celui que le calcul
aurait redonné, au bit près. Les variables qui croisent plusieurs séries (macro, Guida, contexte actions, texte, OHLC de la
cible) sont toujours recalculées.

Hors d'une passe (entraînement, explications), rien n'est actif : `active()` vaut `None` et le code calcule comme avant. La
mémoire est bornée en octets et oublie d'abord ce qui a servi le moins récemment (les cibles se suivent dans l'ordre).
Le cache disque n'est pas touché : même clé, même contenu (`FEATURE_CODE_HASH` ne lit pas ce fichier).
"""
from __future__ import annotations

import hashlib
import os
from collections import OrderedDict
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar

import numpy as np
import pandas as pd

ENV_MAX_MB = "PATRICK_PREDICT_MEMO_MB"
DEFAULT_MAX_MB = 1024.0

Parts = list[pd.DataFrame]


def series_digest(s: pd.Series) -> str:
    """Empreinte des octets exacts d'une série : valeurs, index, types, fréquence, nom."""
    h = hashlib.blake2b(digest_size=20)
    values = s.to_numpy()
    h.update(f"{s.name!r}|{values.dtype.str}|{len(values)}|{s.index.dtype}|{getattr(s.index, 'freqstr', None)}|".encode())
    if values.dtype == object:
        h.update(pd.util.hash_pandas_object(s, index=False).to_numpy().tobytes())
    else:
        h.update(np.ascontiguousarray(values).tobytes())
    index_values = s.index.to_numpy()
    if index_values.dtype == object:
        h.update(pd.util.hash_pandas_object(s.index, index=False).to_numpy().tobytes())
    else:
        h.update(np.ascontiguousarray(index_values).tobytes())
    return h.hexdigest()


def _nbytes(parts: Parts) -> int:
    return int(sum(p.memory_usage(index=True, deep=False).sum() for p in parts))


class ColumnMemo:
    """Morceaux de pool par (étape, série, réglages), bornés à `max_bytes` (le moins récemment servi part d'abord)."""

    def __init__(self, max_bytes: int | None = None):
        if max_bytes is None:
            try:
                max_bytes = int(float(os.environ.get(ENV_MAX_MB, DEFAULT_MAX_MB)) * 1024 * 1024)
            except ValueError:
                max_bytes = int(DEFAULT_MAX_MB * 1024 * 1024)
        self.max_bytes = max(0, int(max_bytes))
        self._entries: OrderedDict[tuple, tuple[Parts, int]] = OrderedDict()
        self.bytes = 0
        self.hits = 0
        self.misses = 0

    def __len__(self) -> int:
        return len(self._entries)

    def get(self, key: tuple) -> Parts | None:
        entry = self._entries.get(key)
        if entry is None:
            self.misses += 1
            return None
        self._entries.move_to_end(key)
        self.hits += 1
        return list(entry[0])

    def put(self, key: tuple, parts: Parts) -> None:
        size = _nbytes(parts)
        if size > self.max_bytes:
            return
        old = self._entries.pop(key, None)
        if old is not None:
            self.bytes -= old[1]
        self._entries[key] = (list(parts), size)
        self.bytes += size
        while self.bytes > self.max_bytes and self._entries:
            _, (_, freed) = self._entries.popitem(last=False)
            self.bytes -= freed

    def parts(self, key: tuple, compute: Callable[[], Parts]) -> Parts:
        found = self.get(key)
        if found is not None:
            return found
        parts = compute()
        self.put(key, parts)
        return parts

    def stats(self) -> dict:
        return {"hits": self.hits, "misses": self.misses, "entries": len(self._entries), "mb": round(self.bytes / 1e6, 1)}


_ACTIVE: ContextVar[ColumnMemo | None] = ContextVar("patrick_column_memo", default=None)


def active() -> ColumnMemo | None:
    return _ACTIVE.get()


@contextmanager
def activate(memo: ColumnMemo | None = None) -> Iterator[ColumnMemo]:
    """Active une mémoire (neuve par défaut) pour le bloc ; la précédente revient à la sortie."""
    memo = memo if memo is not None else ColumnMemo()
    token = _ACTIVE.set(memo)
    try:
        yield memo
    finally:
        _ACTIVE.reset(token)
