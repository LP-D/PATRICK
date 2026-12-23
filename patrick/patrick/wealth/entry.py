"""Aide à la saisie d'un mouvement : doublons probables et dernières valeurs d'un même titre.

Rien ici ne bloque ni ne modifie le registre : la page montre les mouvements qui ressemblent à celui qu'on saisit (même type, même titre,
même quantité, même montant, à `NEAR_DUPLICATE_DAYS` jours près, la règle déjà appliquée à l'import d'un relevé) et propose les valeurs du
dernier mouvement du titre. C'est la personne qui décide.
"""
from __future__ import annotations

import pandas as pd

from patrick.wealth.importer import NEAR_DUPLICATE_DAYS, movement_key

_SHOWN = ("movement_id", "ts", "kind", "symbol", "quantity", "price", "amount")
_OFFERED = ("ts", "quantity", "price", "fees", "rate", "maturity")


def find_duplicates(movements: list[dict], mv: dict, max_days: int = NEAR_DUPLICATE_DAYS) -> list[dict]:
    """Mouvements du compte identiques à `mv` (déjà normalisé) à la date près, le plus proche d'abord ; `days` = écart en jours."""
    key, day = movement_key(mv)[1:], pd.Timestamp(mv["ts"])
    out = []
    for m in movements:
        days = abs((pd.Timestamp(m["ts"]) - day).days)
        if days <= max_days and movement_key(m)[1:] == key:
            out.append({**{k: m.get(k) for k in _SHOWN}, "days": days})
    return sorted(out, key=lambda d: d["days"])


def duplicate_ids(movements: list[dict]) -> set[int]:
    """Mouvements en tout point identiques à un précédent du même jour (le premier n'est pas signalé)."""
    seen: set[tuple] = set()
    out = set()
    for m in sorted(movements, key=lambda m: (m["ts"], m.get("movement_id") or 0)):
        key = movement_key(m)
        if key in seen:
            out.add(m["movement_id"])
        seen.add(key)
    return out


def last_trades(movements: list[dict]) -> dict[str, dict]:
    """`{"SYMBOLE|type": valeurs}` du dernier mouvement de chaque titre, par type."""
    out: dict[str, dict] = {}
    for m in sorted(movements, key=lambda m: (m["ts"], m.get("movement_id") or 0)):
        if m.get("symbol") and m["kind"] != "term_deposit":
            values = {k: m.get(k) for k in _OFFERED}
            if m["kind"] == "dividend":
                values["amount"] = m["amount"]
            out[f"{m['symbol']}|{m['kind']}"] = values
    return out
