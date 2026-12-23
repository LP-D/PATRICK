"""Journal des révisions du fournisseur (IM19 des 300 idées) : à chaque nouvelle version d'une cible, quelles barres déjà connues ont changé,
de combien, et quand on l'a vu.

Seule la colonne de la cible est comparée : c'est la seule relue dans la version précédente à chaque enregistrement (`store.readjustment`), et
la plupart des séries de l'univers sont elles-mêmes des cibles. La dernière barre de l'ancienne version n'est jamais comptée : prise en séance,
elle bouge jusqu'à la clôture. Un dividende ou une division réajuste tout le passé du même facteur : un seul événement, pas des milliers de barres."""
from __future__ import annotations

import os
from datetime import UTC, datetime

import numpy as np
import pandas as pd

FILE = "_revisions.json"
MAX_EVENTS = 50                         # par série, les plus récents
MAX_BARS = 20                           # détail d'un événement ; le compte est toujours complet


def compare(old: pd.Series, new: pd.Series, tolerance: float) -> dict | None:
    """Ce qui a changé entre deux versions d'une même série, ou None. `kind` : `reajustement` (tout le passé au même facteur jusqu'à `last`)
    ou `barres` (des cours isolés réécrits)."""
    old, new = old.dropna().astype(float), new.dropna().astype(float)
    old = old.iloc[:-1]                                      # barre provisoire
    common = old.index.intersection(new.index)
    a, b = old.loc[common].to_numpy(), new.loc[common].to_numpy()
    changed = np.abs(b - a) > tolerance * np.maximum(np.minimum(np.abs(a), np.abs(b)), 1e-12)
    if not changed.any():
        return None
    days, a, b = common[changed], a[changed], b[changed]
    with np.errstate(divide="ignore", invalid="ignore"):
        ratio = b / a
    event = {"n": int(changed.sum()), "first": str(days[0].date()), "last": str(days[-1].date())}
    start = int(np.flatnonzero(changed)[-1]) + 1             # tout ce qui précède la dernière barre changée a-t-il bougé du même facteur ?
    if start >= 10 and changed[:start].all() and np.isfinite(ratio).all() and np.ptp(ratio) <= 1e-3 * abs(np.median(ratio)):
        return {"kind": "reajustement", "factor": round(float(np.median(ratio)), 6), **event}
    finite = np.abs(ratio - 1)[np.isfinite(ratio)]
    return {"kind": "barres", "max_rel": float(finite.max()) if len(finite) else None, **event,
            "bars": [[str(d.date()), float(x), float(y)] for d, x, y in zip(days[-MAX_BARS:], a[-MAX_BARS:], b[-MAX_BARS:], strict=True)]}


def record(store, key: str, event: dict, previous: str | None, snapshot: str) -> None:
    from patrick.data.store import update_json

    with update_json(os.path.join(store.root, FILE)) as journal:
        events = journal.setdefault(key, [])
        events.append({"seen_at": datetime.now(UTC).isoformat(), "previous": previous, "snapshot": snapshot, **event})
        del events[:-MAX_EVENTS]


def journal(store, key: str | None = None) -> list[dict]:
    """Les événements, du plus récent au plus ancien ; `key` : une seule série."""
    from patrick.data.store import _read_json

    data = _read_json(os.path.join(store.root, FILE))
    rows = [{"key": k, **e} for k, events in data.items() if key in (None, k) for e in events]
    return sorted(rows, key=lambda r: r["seen_at"], reverse=True)
