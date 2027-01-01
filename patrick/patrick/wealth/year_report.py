"""Bilan d'une année civile par enveloppe (RP23) : valeur au départ, versements, retraits, gain, revenus, plus-values réalisées, frais, valeur finale.

`gain` = valeur finale - valeur au départ - versements + retraits : il contient déjà les revenus, les plus-values et les frais, qui le détaillent
sans s'y ajouter. Le registre n'a pas de type « impôt » : rien n'est lu, l'impôt du compte-titres est un ordre de grandeur au taux forfaitaire
(`placements/tax_rules.py`), seulement pour les années où ce taux s'applique. Les autres enveloppes renvoient au relevé.
"""
from __future__ import annotations

import pandas as pd

from patrick.core.clock import utc_today
from patrick.wealth.gains import _account_years
from patrick.wealth.performance import PriceProvider

FIELDS = ("start", "deposits", "withdrawals", "gain", "income", "realized", "fees", "end")


def _flat_tax() -> tuple[float, int]:
    """(taux forfaitaire d'un compte-titres, première année où il s'applique)."""
    from patrick.placements.tax_rules import rule
    social, income = rule("cto", "ps_exit"), rule("cto", "ir_before")
    return (social["value"] + income["value"]) / 100, int(social["since"][:4])


def _tax(kind: str, year: int, r: dict) -> dict:
    """`amount` : impôt estimé, ou `None` avec la raison. Moins-value : elle ne réduit pas l'impôt des revenus, et son report n'est pas compté."""
    if kind == "CTO":
        rate, since = _flat_tax()
        return {"amount": rate * (max(r["realized"], 0.0) + max(r["income"], 0.0)), "why": "flat"} if year >= since else {"amount": None, "why": "rate"}
    if kind in ("PEA", "AV") and r["withdrawals"] < 0.005:
        return {"amount": 0.0, "why": "no_exit"}
    return {"amount": None, "why": "statement"}


def report(accounts: list[tuple[dict, list[dict]]], prices: PriceProvider, year: int | None = None, today=None) -> dict | None:
    """Bilan de `year` (par défaut la dernière année terminée, sinon l'année en cours). `None` sans aucun mouvement."""
    day = pd.Timestamp(today or utc_today())
    per_account = [(a, {r["year"]: r for r in _account_years(m, prices, day)}) for a, m in accounts]
    years = sorted({y for _, rows in per_account for y in rows}, reverse=True)
    if not years:
        return None
    if year not in years:
        year = next((y for y in years if y < day.year), years[0])
    kinds: dict[str, dict] = {}
    for account, rows in per_account:
        r = rows.get(year)
        if r is None:
            continue
        start = rows[year - 1]["value"] if year - 1 in rows else 0.0
        line = {"start": start, "deposits": r["deposits"], "withdrawals": r["withdrawals"], "gain": r["value"] - start - r["deposits"] + r["withdrawals"],
                "income": r["income"], "realized": r["realized"], "fees": r["fees"], "end": r["value"]}
        into = kinds.setdefault(account["kind"], {"kind": account["kind"], "accounts": [], **dict.fromkeys(FIELDS, 0.0)})
        into["accounts"].append(account["name"])
        for k in FIELDS:
            into[k] += line[k]
    lines = [{**k, "tax": _tax(k["kind"], year, k)} for _, k in sorted(kinds.items())]
    return {"year": year, "years": years, "partial": year == day.year and (day.month, day.day) != (12, 31), "day": day.date().isoformat(), "rate": _flat_tax()[0], "lines": lines,
            "total": {k: sum(line[k] for line in lines) for k in FIELDS}}
