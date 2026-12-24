"""IM4 : importer dans un fonds du laboratoire une liste d'ordres au format CSV, après un aperçu ligne par ligne.

Colonnes reconnues par leur en-tête (français ou anglais, dans n'importe quel ordre) : date, symbole (celui de Yahoo), sens (achat ou vente),
quantité ; facultatives : prix (sinon la clôture du jour), frais (sinon estimés), type (`action` ou `etf`). Actions et ETF, à l'achat seulement :
un achat ouvre ou renforce la position du titre, une vente la réduit ou la solde.

Les lignes passent dans l'ordre des dates par la même vérification qu'un ordre saisi, chacune en tenant compte des précédentes acceptées. Une
ligne refusée garde son motif et n'empêche pas les autres. Chaque ordre écrit retient l'empreinte de sa ligne : réimporter le même fichier
n'ajoute rien, et un fichier complété n'ajoute que les nouvelles lignes.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import math
import sqlite3
from collections import Counter

import pandas as pd

from patrick.fund import engine, prices, service, store
from patrick.tabular import detect, parse, reader

MAX_LINES = 300
MAX_BYTES = 1_000_000
HEADERS = {
    "date": ("date", "jour", "day", "date operation", "date d operation", "trade date", "date ordre"),
    "symbol": ("symbole", "symbol", "ticker", "titre", "code", "mnemonique"),
    "side": ("sens", "side", "operation", "action", "type d ordre", "type ordre", "buy sell"),
    "quantity": ("quantite", "quantity", "qte", "qty", "nombre", "shares", "nombre de titres"),
    "price": ("prix", "price", "cours", "prix unitaire", "unit price"),
    "fees": ("frais", "fees", "commission", "courtage"),
    "kind": ("type", "instrument", "type d instrument", "kind", "classe"),
}
REQUIRED = {"date": "date", "symbol": "symbole", "side": "sens", "quantity": "quantité"}
BUY, SELL = ("achat", "acheter", "buy", "a", "b"), ("vente", "vendre", "sell", "v", "s")
KINDS = {"": "equity", "action": "equity", "actions": "equity", "equity": "equity", "stock": "equity", "etf": "etf", "tracker": "etf"}


def _norm(value) -> str:
    text = detect.norm("" if value is None else str(value))
    return " ".join("".join(c if c.isalnum() else " " for c in text).split())


def read_rows(text: str) -> list[dict]:
    """`[{line, date, symbol, side, quantity, price, fees, kind, errors}]` ; `FundError` si le fichier entier est inutilisable."""
    if len(text.encode("utf-8")) > MAX_BYTES:
        raise store.FundError("fichier trop gros : 1 Mo au plus")
    try:
        grid = reader.read_text(text.encode("utf-8"))
    except reader.TabularError as exc:
        raise store.FundError(str(exc)) from exc
    filled = [i for i in range(len(grid)) if any(str(v or "").strip() for v in grid.iloc[i])]
    if not filled:
        raise store.FundError("fichier vide")
    names = [_norm(v) for v in grid.iloc[filled[0]]]
    columns = {field: next((i for i, n in enumerate(names) if n in known), None) for field, known in HEADERS.items()}
    missing = [label for field, label in REQUIRED.items() if columns[field] is None]
    if missing:
        raise store.FundError(f"colonne(s) introuvable(s) dans la première ligne : {', '.join(missing)}")
    lines = filled[1:]
    if len(lines) > MAX_LINES:
        raise store.FundError(f"{len(lines)} lignes : {MAX_LINES} au plus par fichier")

    def cells(field: str) -> list[str]:
        i = columns[field]
        return ["" if i is None else str(grid.iat[r, i] or "").strip() for r in lines]

    raw = {field: cells(field) for field in HEADERS}
    dates, _ = parse.to_dates(raw["date"])
    numbers = {field: parse.to_numbers(raw[field])[0] for field in ("quantity", "price", "fees")}
    out = []
    for n, r in enumerate(lines):
        errors = []
        day = dates.iloc[n]
        if pd.isna(day):
            errors.append(f"date illisible : « {raw['date'][n]} »")
        side = _norm(raw["side"][n])
        side = "buy" if side in BUY else "sell" if side in SELL else None
        if side is None:
            errors.append(f"sens inconnu : « {raw['side'][n]} » (achat ou vente)")
        if not raw["symbol"][n]:
            errors.append("symbole manquant")
        kind = KINDS.get(_norm(raw["kind"][n]))
        if kind is None:
            errors.append(f"type non accepté ici : « {raw['kind'][n]} » (action ou ETF)")
        values = {}
        for field, label in (("quantity", "quantité"), ("price", "prix"), ("fees", "frais")):
            value = float(numbers[field].iloc[n])
            values[field] = value if math.isfinite(value) else None
            if values[field] is None and (raw[field][n] or field == "quantity"):
                errors.append(f"{label} illisible : « {raw[field][n]} »")
        out.append({"line": r + 1, "date": None if pd.isna(day) else pd.Timestamp(day).date().isoformat(), "symbol": raw["symbol"][n].upper(),
                    "side": side, "kind": kind, **values, "errors": errors})
    return out


def _marks(rows: list[dict]) -> list[str]:
    """Empreinte de chaque ligne ; deux lignes identiques d'un même fichier (deux ordres semblables le même jour) gardent chacune la leur."""
    seen: Counter = Counter()
    out = []
    for r in rows:
        key = "|".join(str(r[k]) for k in ("date", "symbol", "side", "kind", "quantity", "price", "fees"))
        seen[key] += 1
        out.append(hashlib.sha256(f"{key}|{seen[key]}".encode()).hexdigest()[:16])
    return out


def _held(conn, strategy: dict, orders: list[dict], symbol: str, day: str, today: dt.date) -> tuple[str, float] | None:
    """Position acheteuse ouverte sur ce titre au comptant à cette date : `(identifiant, quantité)`."""
    mine = [o for o in orders if o["symbol"] == symbol and o["instrument_kind"] in engine.EQUITY_KINDS and o["side"] == "long"]
    if not mine:
        return None
    market, _ = prices.build_market(conn, mine, strategy["base_currency"], with_rates=False)
    result = engine.simulate(strategy, [o for o in mine if o["ts"] <= day], market, end=min(dt.date.fromisoformat(day), today))
    live = [p for p in result.positions if p["status"] == "open" and p["quantity"] > 0]
    return (live[-1]["position_id"], float(live[-1]["quantity"])) if live else None


def _request(conn, strategy: dict, orders: list[dict], row: dict, mark: str, today: dt.date) -> dict:
    req = {"strategy_id": strategy["strategy_id"], "date": row["date"], "note": f"csv:{mark}"}
    if row["price"] is not None:
        req["price"] = row["price"]
    if row["fees"] is not None:
        req |= {"fees_mode": "manual", "fees": row["fees"]}
    held = _held(conn, strategy, orders, row["symbol"], row["date"], today)
    if row["side"] == "buy":
        if held:
            return {**req, "action": "increase", "position_id": held[0], "quantity": row["quantity"]}
        return {**req, "action": "open", "position_id": f"pos_{mark[:10]}", "instrument_kind": row["kind"], "symbol": row["symbol"], "side": "long",
                "quantity": row["quantity"]}
    if held is None:
        raise service.FundRuleError([f"aucune position ouverte sur {row['symbol']} à cette date"])
    if row["quantity"] > held[1] + 1e-9:
        raise service.FundRuleError([f"vente de {row['quantity']:g} pour {held[1]:g} détenus à cette date"])
    if row["quantity"] >= held[1] - 1e-9:
        return {**req, "action": "close", "position_id": held[0]}
    return {**req, "action": "reduce", "position_id": held[0], "quantity": row["quantity"]}


def plan(conn: sqlite3.Connection, strategy_id: str, text: str, today: dt.date | None = None) -> tuple[list[dict], list[dict]]:
    """`(lignes, ordres prêts à écrire)`. Une ligne : `{line, date, symbol, side, quantity, price, fees, status, reasons}`, `status` valant `ok`,
    `already` (déjà importée) ou `refused`. Rien n'est écrit."""
    today = service._today(today)
    strategy = store.get_strategy(conn, strategy_id)
    if strategy is None:
        raise store.FundError("stratégie introuvable")
    if strategy["category"] != "lab":
        raise store.FundError("l'import d'ordres est réservé aux fonds du laboratoire")
    rows = read_rows(text)
    marks = _marks(rows)
    orders = store.list_orders(conn, strategy_id)
    known = {o["note"] for o in orders if (o.get("note") or "").startswith("csv:")}
    with prices.bars_memo():
        prices.ensure_many(conn, [r["symbol"] for r in rows if not r["errors"]])
        accepted: list[dict] = []
        next_id = max((o["order_id"] for o in orders), default=0)
        for i in sorted(range(len(rows)), key=lambda i: (rows[i]["date"] or "", rows[i]["line"])):
            row = rows[i]
            row["status"], row["reasons"] = "refused", row.pop("errors")
            if row["reasons"]:
                continue
            if f"csv:{marks[i]}" in known:
                row["status"] = "already"
                continue
            so_far = orders + accepted
            try:
                prep = service._prepare(conn, _request(conn, strategy, so_far, row, marks[i], today), today, orders=so_far)
                check, _, _ = service._evaluate(conn, prep, today)
            except service.FundRuleError as exc:
                row["reasons"] = list(exc.blocking)
                continue
            except store.FundError as exc:
                row["reasons"] = [str(exc)]
                continue
            if check.blocking:
                row["reasons"] = list(check.blocking)
                continue
            next_id += 1
            order = {**prep["candidate"], "order_id": next_id}
            accepted.append(order)
            row |= {"status": "ok", "date": order["ts"], "quantity": order["quantity"], "price": order["price"], "fees": order["fees"]}
    return rows, accepted


def run(conn: sqlite3.Connection, strategy_id: str, text: str, commit: bool, today: dt.date | None = None) -> dict:
    """Aperçu, ou écriture de toutes les lignes acceptées en une seule transaction. `{rows, to_write, written}`."""
    if not isinstance(text, str) or not text.strip():
        raise store.FundError("fichier vide")
    with service._WRITE_LOCK:
        rows, orders = plan(conn, strategy_id, text, today)
        if commit and orders:
            store.insert_orders(conn, orders)
    return {"rows": rows, "to_write": len(orders), "written": len(orders) if commit else 0}
