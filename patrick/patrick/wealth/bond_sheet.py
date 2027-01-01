"""Les obligations détenues face à la courbe de la BCE (RP19 à RP22) : écart de rendement, année « si rien ne bouge », sensibilité par maturité,
défaut implicite. Une description, jamais une prévision ; le calcul est dans `rates_bond.py`."""
from __future__ import annotations

import pandas as pd

from patrick.wealth import bonds, rates_bond
from patrick.wealth.rates_curve import Curve

QUOTED = "cotation"


def _one(b: dict, curve: Curve, day) -> dict:
    rate, mat, price = b["rate"], b["maturity"], b["price"]
    t, cf = rates_bond.cash_flows(rate, mat, day)
    accrued = bonds.accrued_interest(1.0, rate, mat, day)
    ytm = bonds.yield_to_maturity(rate, mat, day, price)
    on_curve = bonds.yield_to_maturity(rate, mat, day, rates_bond.present_value(t, cf, curve) - accrued)
    out = {**b, "years": float(t[-1]), "ytm": ytm, "curve_ytm": on_curve, "gap": ytm - on_curve, "value": b["quantity"] * (price + accrued),
           "keys": rates_bond.key_rate_durations(rate, mat, day, price, curve), "year": None, "default": None}
    if pd.Timestamp(day) + pd.DateOffset(months=12) < pd.Timestamp(mat):
        out["year"] = rates_bond.carry_roll(rate, mat, day, price, curve)
    try:
        table = rates_bond.default_table(rate, mat, day, price, curve)
        if table["intensity"].max() > 1e-6:      # écart nul ou négatif : le prix ne dit rien du défaut, et « 0 % » se lirait « sans risque »
            out["default"] = [{"recovery": float(r), "one_year": float(x["one_year"]), "to_maturity": float(x["to_maturity"])} for r, x in table.iterrows()]
    except bonds.BondError:
        pass                                     # prix sous le recouvrement supposé : aucun chiffre plutôt qu'un chiffre faux
    return out


def sheet(rows: list[dict], curve: Curve, day, prices: dict[str, float] | None = None) -> dict:
    """`rows` : lignes de `holdings_table` ; la même obligation de plusieurs comptes est réunie. `prices` : prix pied de coupon saisis par la
    personne (fraction du nominal), qui remplacent le prix connu. `skipped` : obligations sans coupon connu, échues ou au prix inexploitable."""
    grouped: dict[tuple, dict] = {}
    for r in rows:
        if not r.get("is_bond"):
            continue
        b = grouped.setdefault((r["symbol"], r["maturity"], r["rate"]), {"symbol": r["symbol"], "maturity": r["maturity"], "rate": r["rate"],
                                                                         "price": r["price"], "source": r["price_source"], "quantity": 0.0})
        b["quantity"] += r["quantity"]
    out, skipped = [], []
    for b in grouped.values():
        typed = (prices or {}).get(b["symbol"])
        if typed:
            b.update(price=typed, source="typed")
        try:
            if b["rate"] is None:
                raise bonds.BondError("coupon inconnu")
            out.append(_one(b, curve, day))
        except bonds.BondError:
            skipped.append(b["symbol"])
    out.sort(key=lambda b: b["maturity"])
    total = rates_bond.portfolio_key_rates([(b["value"], b["keys"]) for b in out]) if sum(b["value"] for b in out) > 0 else None
    return {"rows": out, "skipped": skipped, "value": sum(b["value"] for b in out), "keys": total, "stale": [b["symbol"] for b in out if b["source"] not in (QUOTED, "typed")]}
