"""Échéancier des douze prochains mois : ce que les positions ouvertes doivent verser, et quand.

Certain (écrit dans le contrat ou déjà saisi) : coupons et remboursement d'une obligation (nominal x coupon, puis le pair), dépôt à terme
(capital et intérêts simples), mouvement déjà enregistré à une date future. Estimé, et affiché comme tel : le dividende encaissé dans les
douze derniers mois, reconduit un an plus tard au prorata de la quantité encore détenue. PATRICK ne connaît pas les dividendes annoncés.
"""
from __future__ import annotations

import pandas as pd

from patrick.core.clock import utc_today
from patrick.wealth import bonds, corporate
from patrick.wealth.ledger import replay
from patrick.wealth.performance import term_deposit_value


def _bond_events(pos, day: pd.Timestamp, last: pd.Timestamp) -> list[tuple]:
    mat, out = pd.Timestamp(pos.maturity), []
    if mat <= day:
        return out
    if pos.rate:
        _, nxt = bonds.coupon_period(mat, day)
        while nxt <= min(last, mat):
            out.append((nxt, "coupon", pos.quantity * pos.rate))
            nxt = nxt + pd.DateOffset(years=1)
    if mat <= last:
        out.append((mat, "redemption", pos.quantity))
    return out


def _account_events(movements: list[dict], day: pd.Timestamp, last: pd.Timestamp) -> list[dict]:
    now = replay(movements, as_of=day).positions
    events = []
    for symbol, pos in now.items():
        if pos.is_term_deposit:
            mat = pd.Timestamp(pos.maturity)
            dated = [(mat, "term_deposit", term_deposit_value(pos.cost, pos.rate or 0.0, pos.start, pos.maturity, mat))] if day < mat <= last else []
        else:
            dated = _bond_events(pos, day, last) if pos.is_bond else []
        events += [(d, kind, symbol, amount, True) for d, kind, amount in dated]
    for m in movements:
        ts = pd.Timestamp(m["ts"])
        if m["kind"] in corporate.KINDS:
            continue
        symbol, factor = corporate.carried(movements, m["symbol"], m["ts"]) if m["kind"] == "dividend" else (m["symbol"], 1.0)
        if day < ts <= last:
            events.append((ts, "recorded", m["symbol"], float(m["amount"]), True))
        elif m["kind"] == "dividend" and symbol in now and not now[symbol].is_bond and ts > day - pd.DateOffset(years=1):
            then = replay(movements, as_of=ts).positions.get(m["symbol"])
            if then is not None:
                again = float(m["amount"]) * now[symbol].quantity / (then.quantity * factor)
                events.append((ts + pd.DateOffset(years=1), "dividend", symbol, again, False))
    return [{"date": d.date().isoformat(), "kind": kind, "symbol": symbol, "amount": amount, "certain": certain}
            for d, kind, symbol, amount, certain in events]


def upcoming(accounts: list[tuple[dict, list[dict]]], today=None, months: int = 12) -> list[dict]:
    """Les versements attendus de `today` (exclu) à `months` mois, par date : `{date, kind, symbol, account, amount, certain}`."""
    day = pd.Timestamp(today or utc_today())
    last = day + pd.DateOffset(months=months)
    out = [{**e, "account": account["name"]} for account, movements in accounts for e in _account_events(movements, day, last)]
    return sorted(out, key=lambda e: (e["date"], e["kind"], e["symbol"] or ""))
