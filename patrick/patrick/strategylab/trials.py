"""Registre des réglages essayés, d'une étude à l'autre : `<racine de données>/strategylab/trials.jsonl`, une ligne par réglage, jamais effacé.

Lancer dix études sur les mêmes titres et garder la meilleure, c'est choisir parmi dix essais, même si chaque étude n'a qu'un réglage. Le Sharpe
déflaté compte donc tous les réglages déjà essayés sur le même terrain, y compris ceux des études supprimées ou arrêtées en route.
Même terrain : les deux listes d'instruments ont au moins la moitié de leurs titres en commun (rapporté à leur réunion).
Même réglage : tout est identique sauf le nom, la date de fin et les épreuves cochées ; il ne compte qu'une fois, avec son dernier Sharpe."""
from __future__ import annotations

import hashlib
import json
import math
import threading
from collections.abc import Iterable, Mapping
from pathlib import Path

from patrick.core import paths

OVERLAP = 0.5
IGNORED = ("name", "end", "robustness", "capital", "allow_yahoo")
_lock = threading.Lock()


def path() -> Path:
    return paths.data_root() / "strategylab" / "trials.jsonl"


def key(settings: Mapping) -> str:
    """Empreinte d'un réglage complet (`service.normalise`)."""
    kept = {k: v for k, v in settings.items() if k not in IGNORED}
    return hashlib.sha256(json.dumps(kept, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _same_ground(a: set[str], b: set[str]) -> bool:
    return len(a & b) >= OVERLAP * len(a | b)


def _rows() -> Iterable[dict]:
    if not path().is_file():
        return
    with path().open(encoding="utf-8") as f:
        for line in f:
            try:
                yield json.loads(line)
            except json.JSONDecodeError:                # ligne coupée par un arrêt brutal
                continue


def add(symbols: Iterable[str], found: Mapping[str, float]) -> dict[str, float]:
    """Ajoute les réglages de l'étude en cours (`{empreinte: Sharpe journalier}`) et rend tous ceux du même terrain, eux compris."""
    ground = sorted(set(symbols))
    found = {k: float(v) for k, v in found.items() if math.isfinite(v)}
    with _lock:
        known: dict[str, float] = {}
        for row in _rows():
            if _same_ground(set(row["symbols"]), set(ground)):
                known[row["key"]] = row["sharpe"]
        new = {k: v for k, v in found.items() if known.get(k) != v}
        if new:
            path().parent.mkdir(parents=True, exist_ok=True)
            with path().open("a", encoding="utf-8") as f:
                f.write("".join(json.dumps({"key": k, "sharpe": v, "symbols": ground}) + "\n" for k, v in new.items()))
    return {**known, **new}
