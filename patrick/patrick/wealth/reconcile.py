"""Rapprochement d'un relevé de courtier avec les mouvements saisis dans un compte (lecture seule, rien n'est corrigé).

Le relevé est la suite de mouvements lue par `importer.parse_csv`. Les paires sont formées de la plus sûre à la moins sûre :
1. mouvement identique, même jour ;
2. mouvement identique à `NEAR_DUPLICATE_DAYS` jours près (date d'opération contre date de valeur) -> écart de date ;
3. même type et même titre à quelques jours près, quantité ou montant différents -> écart de valeur ; à défaut même type et même montant
   sous un autre titre -> écart de titre.
Ce qui reste du relevé manque dans le compte. Ce qui reste du compte, DANS la période du relevé seulement, est soit une saisie en double
(copie exacte d'un mouvement du compte), soit absent du relevé.
"""
from __future__ import annotations

from collections.abc import Callable

import pandas as pd

from patrick.wealth.importer import NEAR_DUPLICATE_DAYS, movement_key

_SHOWN = ("movement_id", "ts", "kind", "symbol", "quantity", "price", "amount")


def _view(m: dict) -> dict:
    return {k: m.get(k) for k in _SHOWN}


def _days(a: dict, b: dict) -> int:
    return abs((pd.Timestamp(a["ts"]) - pd.Timestamp(b["ts"])).days)


def _differing(a: dict, b: dict) -> list[str]:
    ka, kb = movement_key(a), movement_key(b)
    return [name for name, i in (("symbol", 2), ("quantity", 3), ("amount", 4)) if ka[i] != kb[i]]


def reconcile(statement: list[dict], movements: list[dict]) -> dict | None:
    """`{start, end, matched, date_gaps, gaps, missing, extra, duplicates}` ; `None` pour un relevé sans mouvement."""
    if not statement:
        return None
    left = sorted(statement, key=lambda m: m["ts"])
    start, end = left[0]["ts"], left[-1]["ts"]
    pool = sorted(movements, key=lambda m: (m["ts"], m.get("movement_id") or 0))
    everything = list(pool)

    def pair(same: Callable[[dict, dict], bool]) -> list[tuple[dict, dict]]:
        """Retire des deux listes les paires qui vérifient `same`, la plus proche en date d'abord."""
        found = []
        for row in list(left):
            near = [m for m in pool if _days(row, m) <= NEAR_DUPLICATE_DAYS and same(row, m)]
            if near:
                best = min(near, key=lambda m: _days(row, m))
                pool.remove(best)
                left.remove(row)
                found.append((row, best))
        return found

    exact = pair(lambda a, b: movement_key(a) == movement_key(b))
    dated = pair(lambda a, b: movement_key(a)[1:] == movement_key(b)[1:])
    valued = pair(lambda a, b: movement_key(a)[1:3] == movement_key(b)[1:3])
    named = pair(lambda a, b: movement_key(a)[1] == movement_key(b)[1] and movement_key(a)[4] == movement_key(b)[4])

    rest = [m for m in pool if start <= m["ts"] <= end]
    kept = {m["movement_id"] for m in everything} - {m["movement_id"] for m in rest}
    kept_keys = {movement_key(m) for m in everything if m["movement_id"] in kept}
    duplicates = [m for m in rest if movement_key(m) in kept_keys]
    return {
        "start": start, "end": end, "matched": len(exact),
        "date_gaps": [{"statement": _view(a), "ledger": _view(b), "days": _days(a, b)} for a, b in dated],
        "gaps": [{"statement": _view(a), "ledger": _view(b), "fields": _differing(a, b)} for a, b in valued + named],
        "missing": [_view(m) for m in left],
        "extra": [_view(m) for m in rest if m not in duplicates], "duplicates": [_view(m) for m in duplicates],
    }
