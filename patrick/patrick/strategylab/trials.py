"""Registre des réglages essayés, d'une étude à l'autre : `<racine de données>/strategylab/trials.jsonl`, une ligne par réglage, jamais effacé.

Lancer dix études sur les mêmes titres et garder la meilleure, c'est choisir parmi dix essais, même si chaque étude n'a qu'un réglage. Le Sharpe
déflaté compte donc tous les réglages déjà essayés sur le même terrain, y compris ceux des études supprimées ou arrêtées en route.
Même terrain : les deux listes d'instruments ont au moins la moitié de leurs titres en commun (rapporté à leur réunion).
Même réglage : tout est identique sauf le nom, la date de fin et les épreuves cochées ; il ne compte qu'une fois, avec son dernier Sharpe."""
from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Iterable, Mapping
from pathlib import Path

from patrick.core import paths
from patrick.system.interprocess_lock import file_lock

OVERLAP = 0.5
IGNORED = ("name", "end", "robustness", "capital", "allow_yahoo")
LOCK_TIMEOUT_S = 120.0          # lire puis ajouter prend bien moins d'une seconde ; au-delà, quelque chose est bloqué


def path() -> Path:
    return paths.data_root() / "strategylab" / "trials.jsonl"


def lock_path() -> Path:
    """Verrou voisin du registre, tenu du début de la lecture à la fin de l'ajout. Il vaut aussi entre deux processus (serveur, commande)."""
    return path().with_name("trials.jsonl.lock")


def _append(lines: list[str]) -> None:
    """Ajoute des lignes à la fin. Si la dernière a été coupée par un arrêt brutal, on commence une nouvelle ligne : sans cela, l'ajout s'y
    collerait et serait illisible lui aussi. La ligne coupée n'est ni effacée ni réparée."""
    with path().open("ab+") as f:
        if f.seek(0, 2):
            f.seek(-1, 2)
            if f.read(1) != b"\n":
                f.write(b"\n")
        f.write("".join(line + "\n" for line in lines).encode())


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
    with file_lock(lock_path(), timeout_s=LOCK_TIMEOUT_S, poll_s=0.05):
        known: dict[str, float] = {}
        for row in _rows():
            if _same_ground(set(row["symbols"]), set(ground)):
                known[row["key"]] = row["sharpe"]
        new = {k: v for k, v in found.items() if known.get(k) != v}
        if new:
            _append([json.dumps({"key": k, "sharpe": v, "symbols": ground}) for k, v in new.items()])
    return {**known, **new}
