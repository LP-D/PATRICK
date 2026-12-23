"""Quarantaine des barres aberrantes, validée à la main (IM20 des 300 idées).

L'ingestion SIGNALE les barres dont la variation dépasse le seuil déjà utilisé par `quality.check_aberrant_returns` ; elle n'écarte rien de
plus qu'avant. Tant que personne ne décide, les tableaux sont identiques au bit près. Une barre rejetée à la main est retirée à l'ingestion
suivante (la valeur de la veille est reportée) : la série n'est alors plus écartée en entier pour un seul mauvais cours.

Deux sortes : `pic` (un cours isolé, la série revient à son niveau le lendemain), que l'on peut rejeter ; `rupture` (le niveau change pour de
bon : division non ajustée, vrai krach), que retirer une barre ne corrigerait pas : on peut seulement la marquer comme vue."""
from __future__ import annotations

import os
from datetime import UTC, datetime

import numpy as np
import pandas as pd

from patrick.data import quality

FILE = "_quarantine.json"
PENDING, REJECTED, KEPT = "a_valider", "rejetee", "gardee"
SPIKE, BREAK = "pic", "rupture"
RETURN_SHARE = 0.2                      # le lendemain, un pic a rendu au moins 80 % de son saut
SAME_CHANGE = 0.1                       # la barre rejetée est encore là si son saut est le même à 10 % près (le niveau, lui, est réajusté)
MAX_PER_SERIES = 20


def _changes(s: pd.Series) -> tuple[pd.Series, bool]:
    """Variations comme `quality.check_aberrant_returns` : en écarts pour une série proche de zéro, sinon en rendements."""
    size = s.abs()
    levels = bool((s <= 0).any() or (len(s) and size.min() < 0.05 * size.median()))
    return (s.diff() if levels else s.pct_change()).replace([np.inf, -np.inf], np.nan), levels


def find(s: pd.Series, max_robust_z: float) -> list[dict]:
    """Les barres dont la variation dépasse le seuil, sans le retour d'un pic (le lendemain n'est pas une seconde anomalie)."""
    s = s.dropna().astype(float)
    changes, _ = _changes(s)
    if changes.notna().sum() < 30:
        return []
    z = quality.robust_z_scores(changes.dropna()).reindex(s.index).abs()
    out, back = [], None
    for day in z.index[(z > max_robust_z).to_numpy()]:
        if day == back:
            continue
        i = s.index.get_loc(day)
        jump = s.iloc[i] - s.iloc[i - 1]
        spike = i + 1 < len(s) and abs(s.iloc[i + 1] - s.iloc[i - 1]) <= RETURN_SHARE * abs(jump)
        back = s.index[i + 1] if spike else None
        out.append({"date": str(day.date()), "value": float(s.iloc[i]), "previous": float(s.iloc[i - 1]), "change": float(changes.iloc[i]),
                    "z": round(float(z.iloc[i]), 1), "kind": SPIKE if spike else BREAK})
    return out[-MAX_PER_SERIES:]


def _path(store) -> str:
    return os.path.join(store.root, FILE)


def _read(store) -> dict:
    from patrick.data.store import _read_json

    return _read_json(_path(store))


def report(store, found: dict[str, list[dict]]) -> None:
    """Ajoute les nouvelles barres « à valider » ; une décision déjà prise n'est jamais touchée. N'écrit rien si tout est connu."""
    from patrick.data.store import update_json

    known = _read(store)
    if not any(bar["date"] not in known.get(symbol, {}) for symbol, bars in found.items() for bar in bars):
        return
    now = datetime.now(UTC).isoformat()
    with update_json(_path(store), sort_keys=True) as data:
        for symbol, bars in found.items():
            for bar in bars:
                data.setdefault(symbol, {}).setdefault(bar["date"], {**bar, "status": PENDING, "seen_at": now})


def decide(store, symbol: str, day: str, decision: str) -> dict:
    """`decision` : `rejetee`, `gardee` ou `a_valider` (revenir en arrière). KeyError si la barre n'est pas en quarantaine, ValueError si la
    décision ne s'applique pas (rejeter une rupture)."""
    from patrick.data.store import update_json

    if decision not in (PENDING, REJECTED, KEPT):
        raise ValueError("bad_decision")
    if day not in _read(store).get(symbol, {}):
        raise KeyError(symbol)
    with update_json(_path(store), sort_keys=True) as data:
        bar = data[symbol][day]
        if decision == REJECTED and bar["kind"] != SPIKE:
            raise ValueError("not_a_spike")
        bar.update(status=decision, decided_at=datetime.now(UTC).isoformat())
        return {"symbol": symbol, **bar}


def bars(store) -> list[dict]:
    """Toutes les barres signalées : à valider d'abord, puis de la plus récente à la plus ancienne."""
    rows = [{"symbol": symbol, **bar} for symbol, days in _read(store).items() for bar in days.values()]
    rows.sort(key=lambda r: r["date"], reverse=True)
    return sorted(rows, key=lambda r: r["status"] != PENDING)


def rejected_days(store, series: dict[str, pd.Series]) -> dict[str, pd.DatetimeIndex]:
    """`{symbole: dates à retirer}` parmi `series` (cours rapportés). Une barre que le fournisseur a corrigée depuis n'est plus retirée."""
    data = _read(store)
    out = {}
    for symbol, s in series.items():
        wanted = [b for b in data.get(symbol, {}).values() if b["status"] == REJECTED]
        if not wanted:
            continue
        changes, _ = _changes(s.dropna().astype(float))
        days = [day for b in wanted if (day := pd.Timestamp(b["date"])) in changes.index
                and abs(changes.loc[day] - b["change"]) <= SAME_CHANGE * abs(b["change"])]
        if days:
            out[symbol] = pd.DatetimeIndex(days)
    return out
