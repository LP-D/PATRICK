"""Plus-values réalisées, revenus et plus-values latentes par année civile et par enveloppe.

- réalisé : à chaque vente, (prix - PRU) x quantité - frais, la règle du registre (`ledger.apply_movement`) ;
- revenus : dividendes, coupons et intérêts encaissés dans l'année ;
- latent : valeur des positions moins leur coût au 31 décembre (à ce jour pour l'année en cours). C'est un niveau, pas un flux : il ne
  s'additionne pas d'une année à l'autre.
Ce n'est pas un calcul d'impôt : ni abattement, ni report de moins-values, ni règle propre à l'enveloppe.
"""
from __future__ import annotations

import pandas as pd

from patrick.core.clock import utc_today
from patrick.wealth import corporate
from patrick.wealth.ledger import LedgerState, apply_movement
from patrick.wealth.performance import PriceProvider, position_value


def _account_years(movements: list[dict], prices: PriceProvider, today: pd.Timestamp) -> list[dict]:
    mvs = sorted((m for m in movements if pd.Timestamp(m["ts"]) <= today), key=lambda m: (m["ts"], m.get("movement_id") or 0))
    if not mvs:
        return []
    prices = corporate.unadjusted(prices, mvs)
    state, out, i = LedgerState(), [], 0
    for year in range(pd.Timestamp(mvs[0]["ts"]).year, today.year + 1):
        end = min(pd.Timestamp(year=year, month=12, day=31), today)
        realized, income, flows = 0.0, state.income, (state.deposits, state.withdrawals, state.fees)
        while i < len(mvs) and pd.Timestamp(mvs[i]["ts"]) <= end:
            mv = mvs[i]
            sold = mv["kind"] == "sell" or mv["kind"] in corporate.KINDS       # une opération sur titres réalise les espèces reçues
            before = sum(p.realized for p in state.positions.values()) if sold else 0.0
            apply_movement(state, mv)
            if sold:
                realized += sum(p.realized for p in state.positions.values()) - before
            i += 1
        held = [(position_value(p, None if p.is_term_deposit else prices(s), end)["value"], p.cost) for s, p in state.positions.items() if p.quantity > 1e-9]
        latent = sum(v - cost for v, cost in held)
        out.append({"year": year, "realized": realized, "income": state.income - income, "latent": float(latent), "partial": end == today,
                    "value": float(state.cash + sum(v for v, _ in held)), "deposits": state.deposits - flows[0],
                    "withdrawals": state.withdrawals - flows[1], "fees": state.fees - flows[2]})
    return out


def by_year(accounts: list[tuple[dict, list[dict]]], prices: PriceProvider, today=None) -> list[dict]:
    """`[{year, kind, realized, income, latent, partial}]`, l'année la plus récente d'abord, enveloppes dans l'ordre alphabétique."""
    day = pd.Timestamp(today or utc_today())
    total: dict[tuple[int, str], dict] = {}
    for account, movements in accounts:
        for r in _account_years(movements, prices, day):
            row = total.setdefault((r["year"], account["kind"]), {"year": r["year"], "kind": account["kind"], "realized": 0.0, "income": 0.0,
                                                                  "latent": 0.0, "partial": r["partial"]})
            for k in ("realized", "income", "latent"):
                row[k] += r[k]
    return sorted(total.values(), key=lambda r: (-r["year"], r["kind"]))
