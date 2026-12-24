"""Achat ou vente saisi depuis une position (boutons « Acheter » / « Vendre » de /patrimoine) : du formulaire au mouvement du registre.

La personne donne ce que montre son avis d'opéré : le montant total HORS FRAIS, les frais, et selon le mode de saisie
- `quantity` : la quantité ; le prix unitaire s'en déduit (montant / quantité) ;
- `amount` : le prix unitaire ; la quantité s'en déduit (montant / prix).

Le mouvement passe ensuite par `ledger.add_movement`, comme toute écriture. Une différence voulue avec le registre, qui accepte une vente
supérieure à la détention (un relevé importé peut être incomplet) : ici elle est refusée, car la position est sous les yeux.

Obligation : le montant hors frais comprend le coupon couru, la quantité est le nominal et le prix saisi est le cours pied de coupon ;
échéance et coupon viennent de la position. Un dépôt à terme ne s'achète ni ne se vend.
"""
from __future__ import annotations

import sqlite3
from datetime import timedelta

from patrick.core.clock import utc_today
from patrick.wealth import bonds, corporate, entry, ledger

SIDES = ("buy", "sell")
MODES = ("quantity", "amount")
_EPS = 1e-9


def _positive(raw: dict, key: str, name: str) -> float:
    value = ledger._num(raw.get(key), name, required=True)
    if value <= 0:
        raise ledger.LedgerError(f"{name} : valeur strictement positive requise")
    return value


def sellable(movements: list[dict], symbol: str, day: str) -> float:
    """Quantité vendable le `day` : la détention ce jour-là, sans jamais rendre impossible une vente postérieure déjà enregistrée."""
    days = {day, *(m["ts"] for m in movements if m["symbol"] == symbol and m["ts"] > day and m["kind"] not in corporate.KINDS)}
    held = []
    for d in days:
        pos = ledger.replay(movements, as_of=d).positions.get(symbol)
        split = corporate.carried([m for m in movements if m["ts"] <= d and m["kind"] == "split"], symbol, day)[1]   # compté en titres du `day`
        held.append(pos.quantity / split if pos else 0.0)
    return min(held)


def build_trade(movements: list[dict], raw: dict) -> dict:
    """`{"movement", "quantity", "unit_price", "net", "cash_after", "held_after"}` ; `LedgerError` si la saisie ne tient pas.
    `net` = ce qui sort (achat) ou entre (vente) sur les liquidités, frais compris."""
    side, mode = raw.get("side"), raw.get("mode")
    if side not in SIDES:
        raise ledger.LedgerError(f"sens inconnu : {side!r}")
    if mode not in MODES:
        raise ledger.LedgerError(f"mode de saisie inconnu : {mode!r}")
    symbol = str(raw.get("symbol") or "").strip().upper()
    if not raw.get("ts"):
        raise ledger.LedgerError("date manquante")
    day = ledger._iso_date(raw["ts"])
    if day > (utc_today() + timedelta(days=1)).isoformat():          # un jour de marge : l'heure de Paris devance l'UTC
        raise ledger.LedgerError("la date est dans le futur")

    state = ledger.replay(movements)
    pos = state.positions.get(symbol)
    if pos is None:
        raise ledger.LedgerError(f"{symbol} n'est pas en position dans ce compte")
    if pos.is_term_deposit:
        raise ledger.LedgerError("un dépôt à terme ne s'achète ni ne se vend ici")

    total = _positive(raw, "total", "montant hors frais")
    fees = ledger._num(raw.get("fees"), "frais") or 0.0
    if fees < 0:
        raise ledger.LedgerError("frais négatifs")
    accrued = bonds.accrued_interest(1.0, pos.rate, pos.maturity, day) if pos.is_bond else 0.0      # par unité de nominal
    if mode == "quantity":
        quantity = _positive(raw, "quantity", "quantité")
        price = total / quantity - accrued
        if price <= 0:
            raise ledger.LedgerError("montant hors frais inférieur au coupon couru")
    else:
        price = _positive(raw, "price", "prix unitaire")
        if pos.is_bond:
            price = bonds.quote_as_fraction(price)
        quantity = total / (price + accrued)

    if side == "sell":
        held = sellable(movements, symbol, day)
        if quantity > held + _EPS:
            raise ledger.LedgerError(f"vente de {quantity:.6g} pour {held:.6g} détenus à cette date")
        if fees > total:
            raise ledger.LedgerError("frais supérieurs au montant de la vente")

    net = total + fees if side == "buy" else total - fees
    movement = {"kind": side, "ts": day, "symbol": symbol, "quantity": quantity, "price": price, "fees": fees, "note": raw.get("note")}
    if pos.is_bond:
        movement |= {"rate": pos.rate, "maturity": pos.maturity, "amount": net}
    movement = ledger.normalize_movement(movement)
    return {"movement": movement, "quantity": quantity, "unit_price": price, "net": net, "is_bond": pos.is_bond,
            "cash_after": state.cash + movement["amount"],
            "held_after": max(0.0, pos.quantity + (quantity if side == "buy" else -quantity))}


def trade(conn: sqlite3.Connection, account_id: str, raw: dict) -> dict:
    """Calcule l'opération ; l'enregistre sauf si `raw["preview"]` est vrai (`movement_id` alors nul). `duplicates` : les mouvements
    identiques déjà enregistrés à quelques jours près, que la page fait confirmer avant l'envoi."""
    if ledger.get_account(conn, account_id) is None:
        raise ledger.LedgerError(f"compte introuvable : {account_id}")
    movements = ledger.list_movements(conn, account_id)
    out = build_trade(movements, raw)
    movement = out.pop("movement")
    duplicates = entry.find_duplicates([m for m in movements if m["movement_id"] is not None], movement)
    movement_id = None if raw.get("preview") else ledger.add_movement(conn, account_id, movement)
    return {**out, "movement_id": movement_id, "duplicates": duplicates}
