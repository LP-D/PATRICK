"""Accounts and movements (migration 0023) -- the ledger is the ONLY source
of truth: positions, cash and cost basis are always recomputed from the
movements, never stored.

Conventions
-----------
- `amount` is the signed cash impact in the account currency. For
  `buy`/`sell` it is derived from quantity x price and fees when the caller
  does not give it (`normalize_movement`), so an imported broker statement
  and a hand-typed movement end up with the same row.
- Cost basis is the French *prix de revient unitaire* (PRU): weighted
  average purchase price, purchase fees included; a sale realises
  (price - PRU) x quantity - sale fees and leaves the PRU unchanged.
- A term deposit (`term_deposit`, *dépôt à terme*) moves `-amount` out of
  cash into a position `symbol` (default `DAT:<id>`) carrying `rate` and
  `maturity`; it has no price history (see performance.py).
- A bond is a buy/sell carrying `maturity` (and `rate`, its coupon):
  quantity = nominal, price = clean price as a fraction of nominal (a quote
  in % is divided by 100), and the broker's `amount` is KEPT -- it holds the
  accrued interest paid or received (see wealth/bonds.py).
- Real vs fictive: a fictive account is a sandbox (blank, or a clone of a
  real one). A movement never goes from a fictive account into a real one;
  dragging a real movement onto a fictive account copies it.
- Sharing between PCs (wealth/share.py, migration 0062): every write stamps
  `updated_at`, a movement carries a `uid` common to all PCs, and a deletion
  leaves a dated trace in `wealth_deleted`, so that the PCs can merge their
  ledgers row by row without a reference PC.
"""
from __future__ import annotations

import math
import sqlite3
import uuid
from dataclasses import dataclass, field

import pandas as pd

from patrick.wealth import bonds, corporate

ACCOUNT_KINDS = ("PEA", "CTO", "AV", "LIVRET", "DAT", "AUTRE")
ACCOUNT_MODES = ("real", "fictive")
MOVEMENT_KINDS = ("deposit", "withdrawal", "buy", "sell", "dividend", "fee", "interest", "term_deposit")
EXTERNAL_FLOW_KINDS = ("deposit", "withdrawal")
MOVEMENT_LABELS_FR = {"deposit": "Versement", "withdrawal": "Retrait", "buy": "Achat", "sell": "Vente",
                      "dividend": "Dividende", "fee": "Frais", "interest": "Intérêts / bonus", "term_deposit": "Dépôt à terme"}

# Default benchmark per wrapper: what a passive investor in that wrapper
# would typically hold. Editable per account.
DEFAULT_BENCHMARK = {"PEA": "^STOXX50E", "CTO": "URTH", "AV": "URTH", "LIVRET": None, "DAT": None, "AUTRE": None}

PEA_DEPOSIT_CAP_EUR = 150_000.0
# Exchange suffixes of EU/EEA venues on Yahoo Finance. A ticker without one
# of these is *probably* not PEA-eligible -- a heuristic warning, never a
# block (eligibility depends on the issuer's seat, not the venue).
PEA_LIKELY_ELIGIBLE_SUFFIXES = (".PA", ".DE", ".F", ".AS", ".BR", ".MI", ".MC", ".LS", ".VI", ".HE",
                                ".IR", ".ST", ".CO", ".OL", ".AT", ".WA", ".PR", ".BD", ".LU")


class LedgerError(ValueError):
    """Invalid account/movement input (400 at the API)."""


NOW_SQL = "strftime('%Y-%m-%d %H:%M:%f', 'now')"      # UTC to the millisecond: compares as text (`updated_at`, `deleted_at`)


def new_movement_uid() -> str:
    return f"mv_{uuid.uuid4().hex}"


def _tombstone(conn: sqlite3.Connection, kind: str, uid: str | None) -> None:
    if uid:
        conn.execute(f"INSERT OR REPLACE INTO wealth_deleted (kind, uid, deleted_at) VALUES (?, ?, {NOW_SQL})", (kind, uid))


def _iso_date(value) -> str:
    try:
        day = pd.Timestamp(value)
    except (TypeError, ValueError) as exc:
        raise LedgerError(f"date invalide : {value!r}") from exc
    if pd.isna(day):                                     # None, "" and "NaT" parse without error and used to be stored as "NaT"
        raise LedgerError(f"date manquante ou invalide : {value!r}")
    return day.date().isoformat()


def _num(value, name: str, required: bool = False) -> float | None:
    if value is None or value == "":
        if required:
            raise LedgerError(f"{name} manquant")
        return None
    try:
        out = float(str(value).replace(",", ".").replace(" ", "").replace(" ", ""))
    except ValueError as exc:
        raise LedgerError(f"{name} invalide : {value!r}") from exc
    if not math.isfinite(out):
        raise LedgerError(f"{name} non fini : {value!r}")
    return out


# ---------------------------------------------------------------- accounts

def create_account(conn: sqlite3.Connection, name: str, kind: str, mode: str = "real",
                   currency: str = "EUR", benchmark: str | None = "__default__",
                   opened_on: str | None = None, source_account_id: str | None = None) -> str:
    name = (name or "").strip()
    if not name:
        raise LedgerError("nom de compte manquant")
    if kind not in ACCOUNT_KINDS:
        raise LedgerError(f"type de compte inconnu : {kind!r} ({ACCOUNT_KINDS})")
    if mode not in ACCOUNT_MODES:
        raise LedgerError(f"mode inconnu : {mode!r} ({ACCOUNT_MODES})")
    if benchmark == "__default__":
        benchmark = DEFAULT_BENCHMARK.get(kind)
    account_id = f"acc_{uuid.uuid4().hex[:10]}"
    with conn:
        conn.execute(
            "INSERT INTO wealth_account (account_id, name, kind, mode, currency, benchmark, opened_on, "
            f"source_account_id, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, {NOW_SQL})",
            (account_id, name[:120], kind, mode, (currency or "EUR").upper()[:3], benchmark or None,
             _iso_date(opened_on) if opened_on else None, source_account_id),
        )
    return account_id


def get_account(conn: sqlite3.Connection, account_id: str) -> dict | None:
    row = conn.execute(
        "SELECT account_id, name, kind, mode, currency, benchmark, opened_on, source_account_id, archived, "
        "created_at FROM wealth_account WHERE account_id = ?", (account_id,)).fetchone()
    if row is None:
        return None
    keys = ("account_id", "name", "kind", "mode", "currency", "benchmark", "opened_on",
            "source_account_id", "archived", "created_at")
    return dict(zip(keys, row, strict=False))


def list_accounts(conn: sqlite3.Connection, include_archived: bool = False) -> list[dict]:
    ids = [r[0] for r in conn.execute(
        "SELECT account_id FROM wealth_account " + ("" if include_archived else "WHERE archived = 0 ")
        + "ORDER BY mode, kind, name")]
    return [get_account(conn, i) for i in ids]


def update_account(conn: sqlite3.Connection, account_id: str, **fields) -> None:
    allowed = {"name", "benchmark", "opened_on", "archived"}
    unknown = set(fields) - allowed
    if unknown:
        raise LedgerError(f"champ(s) non modifiable(s) : {sorted(unknown)}")
    if not fields:
        return
    if fields.get("opened_on"):
        fields["opened_on"] = _iso_date(fields["opened_on"])
    sets = ", ".join(f"{k} = ?" for k in fields)
    with conn:
        conn.execute(f"UPDATE wealth_account SET {sets}, updated_at = {NOW_SQL} WHERE account_id = ?",
                     (*fields.values(), account_id))


def clone_as_fictive(conn: sqlite3.Connection, account_id: str, name: str | None = None) -> str:
    """Sandbox copy of an account (all its movements), mode `fictive`."""
    src = get_account(conn, account_id)
    if src is None:
        raise LedgerError(f"compte introuvable : {account_id}")
    new_id = create_account(conn, name or f"{src['name']} (fictif)", src["kind"], "fictive",
                            src["currency"], src["benchmark"], src["opened_on"], source_account_id=account_id)
    for mv in list_movements(conn, account_id, actions=False):
        _insert_movement(conn, new_id, mv)
    corporate.copy(conn, account_id, new_id)
    return new_id


def delete_account(conn: sqlite3.Connection, account_id: str) -> None:
    with conn:
        conn.execute("DELETE FROM wealth_account WHERE account_id = ?", (account_id,))
        _tombstone(conn, "account", account_id)      # its movements go with it (ON DELETE CASCADE) on every PC


# --------------------------------------------------------------- movements

_MOVEMENT_COLUMNS = ("movement_id", "account_id", "ts", "kind", "symbol", "quantity", "price", "amount",
                     "fees", "rate", "maturity", "note")


def normalize_movement(raw: dict) -> dict:
    """Validates a movement and derives `amount` when it can be computed.
    Returns the canonical dict (no `movement_id`/`account_id`)."""
    kind = (raw.get("kind") or "").strip().lower()
    if kind not in MOVEMENT_KINDS:
        raise LedgerError(f"type de mouvement inconnu : {raw.get('kind')!r} ({MOVEMENT_KINDS})")
    ts = _iso_date(raw.get("ts"))
    symbol = (raw.get("symbol") or "").strip().upper() or None
    quantity = _num(raw.get("quantity"), "quantité")
    price = _num(raw.get("price"), "prix")
    fees = _num(raw.get("fees"), "frais") or 0.0
    amount = _num(raw.get("amount"), "montant")
    rate = _num(raw.get("rate"), "taux")
    maturity = _iso_date(raw["maturity"]) if raw.get("maturity") else None
    if fees < 0:
        raise LedgerError("frais négatifs")

    if kind in ("buy", "sell"):
        if not symbol:
            raise LedgerError(f"{kind} : symbole manquant")
        if quantity is None or quantity <= 0 or price is None or price <= 0:
            raise LedgerError(f"{kind} : quantité et prix strictement positifs requis")
        if maturity:
            price = bonds.quote_as_fraction(price)
        gross = quantity * price
        derived = -(gross + fees) if kind == "buy" else gross - fees
        if maturity and amount is not None:
            amount = _bond_amount(kind, amount, derived, quantity, rate)
        else:
            amount = derived
    elif kind == "term_deposit":
        if amount is None or amount == 0:
            raise LedgerError("dépôt à terme : montant requis")
        if rate is None or not maturity:
            raise LedgerError("dépôt à terme : taux et échéance requis")
        if maturity <= ts:
            raise LedgerError("dépôt à terme : l'échéance doit suivre la date de souscription")
        amount = -abs(amount)
        symbol = symbol or f"DAT:{ts}:{rate:g}"
        quantity, price = 1.0, abs(amount)
    else:
        if amount is None:
            raise LedgerError(f"{kind} : montant requis")
        amount = abs(amount) if kind in ("deposit", "dividend", "interest") else -abs(amount)
    return {"ts": ts, "kind": kind, "symbol": symbol, "quantity": quantity, "price": price,
            "amount": round(amount, 6), "fees": fees, "rate": rate, "maturity": maturity,
            "note": (raw.get("note") or "").strip()[:300] or None}


def _bond_amount(kind: str, amount: float, derived: float, nominal: float, rate: float | None) -> float:
    """The broker's cash amount of a bond trade, signed, once checked: what
    it adds to quantity x price and fees is the accrued interest, never
    negative nor more than a year of coupon (15 % without a known coupon)."""
    amount = -abs(amount) if kind == "buy" else abs(amount)
    accrued = abs(amount) - abs(derived)
    cap = nominal * (rate if rate else 0.15) + 0.05
    if accrued < -0.05 or accrued > cap:
        raise LedgerError(f"obligation : montant {abs(amount):.2f} incohérent avec quantité x prix et frais "
                          f"({abs(derived):.2f}) -- coupon couru implicite {accrued:.2f}")
    return amount


def _write_movement(conn: sqlite3.Connection, account_id: str, mv: dict) -> int:
    """One INSERT, inside the caller's transaction."""
    cur = conn.execute(
        "INSERT INTO wealth_movement (account_id, ts, kind, symbol, quantity, price, amount, fees, rate, "
        f"maturity, note, uid, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, {NOW_SQL})",
        (account_id, mv["ts"], mv["kind"], mv["symbol"], mv["quantity"], mv["price"], mv["amount"],
         mv["fees"], mv["rate"], mv["maturity"], mv["note"], new_movement_uid()),
    )
    return int(cur.lastrowid)


def _insert_movement(conn: sqlite3.Connection, account_id: str, mv: dict) -> int:
    with conn:
        return _write_movement(conn, account_id, mv)


def add_movement(conn: sqlite3.Connection, account_id: str, raw: dict) -> int:
    if get_account(conn, account_id) is None:
        raise LedgerError(f"compte introuvable : {account_id}")
    return _insert_movement(conn, account_id, normalize_movement(raw))


def add_movements(conn: sqlite3.Connection, rows: list[tuple[str, dict]]) -> int:
    """Writes `(account_id, movement)` pairs in ONE transaction: all of them or none. Returns their number."""
    for account_id in {a for a, _ in rows}:
        if get_account(conn, account_id) is None:
            raise LedgerError(f"compte introuvable : {account_id}")
    ready = [(account_id, normalize_movement(raw)) for account_id, raw in rows]
    with conn:
        for account_id, mv in ready:
            _write_movement(conn, account_id, mv)
    return len(ready)


def get_movement(conn: sqlite3.Connection, movement_id: int) -> dict | None:
    row = conn.execute(f"SELECT {', '.join(_MOVEMENT_COLUMNS)} FROM wealth_movement WHERE movement_id = ?",
                       (movement_id,)).fetchone()
    return dict(zip(_MOVEMENT_COLUMNS, row, strict=False)) if row else None


def list_movements(conn: sqlite3.Connection, account_id: str | None = None, actions: bool = True) -> list[dict]:
    """Movements in replay order, corporate actions included (wealth/corporate.py: same shape, `movement_id` None, before the movements of
    their day). `actions=False`: only the typed or imported movements, to list them or to compare them with a statement."""
    sql = f"SELECT {', '.join(_MOVEMENT_COLUMNS)} FROM wealth_movement"
    params: tuple = ()
    if account_id is not None:
        sql += " WHERE account_id = ?"
        params = (account_id,)
    sql += " ORDER BY ts, movement_id"
    rows = [dict(zip(_MOVEMENT_COLUMNS, r, strict=False)) for r in conn.execute(sql, params)]
    extra = corporate.list_actions(conn, account_id) if actions else []
    return sorted([*extra, *rows], key=lambda m: (m["ts"], m["movement_id"] or 0)) if extra else rows


def delete_movement(conn: sqlite3.Connection, movement_id: int) -> None:
    with conn:
        row = conn.execute("SELECT uid FROM wealth_movement WHERE movement_id = ?", (movement_id,)).fetchone()
        conn.execute("DELETE FROM wealth_movement WHERE movement_id = ?", (movement_id,))
        _tombstone(conn, "movement", row[0] if row else None)


def transfer_movement(conn: sqlite3.Connection, movement_id: int, target_account_id: str) -> dict:
    """Drag-and-drop of a movement onto another account. Real -> real moves
    it, real/fictive -> fictive copies it (the original stays), fictive ->
    real is refused: a sandbox never writes into the real ledger."""
    mv = get_movement(conn, movement_id)
    if mv is None:
        raise LedgerError(f"mouvement introuvable : {movement_id}")
    src, dst = get_account(conn, mv["account_id"]), get_account(conn, target_account_id)
    if src is None:                                   # CO27 : compte d'origine supprimé entre-temps
        raise LedgerError(f"compte introuvable : {mv['account_id']}")
    if dst is None:
        raise LedgerError(f"compte introuvable : {target_account_id}")
    if src["account_id"] == dst["account_id"]:
        return {"action": "none", "movement_id": movement_id}
    if src["mode"] == "fictive" and dst["mode"] == "real":
        raise LedgerError("un mouvement fictif ne peut pas entrer dans un compte réel")
    if dst["mode"] == "fictive":
        new_id = _insert_movement(conn, target_account_id, mv)
        return {"action": "copied", "movement_id": new_id}
    with conn:
        conn.execute(f"UPDATE wealth_movement SET account_id = ?, updated_at = {NOW_SQL} WHERE movement_id = ?",
                     (target_account_id, movement_id))
    return {"action": "moved", "movement_id": movement_id}


# --------------------------------------------------------------- positions

@dataclass
class Position:
    symbol: str
    quantity: float = 0.0
    cost: float = 0.0                 # total cost of the open quantity (PRU x quantity)
    realized: float = 0.0
    is_term_deposit: bool = False
    is_bond: bool = False
    rate: float | None = None         # DAT: interest rate; bond: coupon
    start: str | None = None
    maturity: str | None = None
    last_trade_price: float | None = None
    last_trade_ts: str | None = None

    @property
    def pru(self) -> float | None:
        return self.cost / self.quantity if self.quantity > 0 else None


@dataclass
class LedgerState:
    cash: float = 0.0
    positions: dict[str, Position] = field(default_factory=dict)
    deposits: float = 0.0
    withdrawals: float = 0.0
    income: float = 0.0
    fees: float = 0.0
    warnings: list[str] = field(default_factory=list)


def replay(movements: list[dict], as_of=None, account: dict | None = None) -> LedgerState:
    """Positions, cash and PRU at `as_of` (inclusive), by replaying the
    movements in date order. Collects warnings (overselling, PEA cap, PEA
    early withdrawal, probably ineligible PEA security) instead of raising:
    the ledger records what happened, the checks inform."""
    cutoff = pd.Timestamp(as_of).date().isoformat() if as_of is not None else None
    st = LedgerState()
    for mv in sorted(movements, key=lambda m: (m["ts"], m.get("movement_id") or 0)):
        if cutoff and mv["ts"] > cutoff:
            break
        apply_movement(st, mv)
    st.positions = {s: p for s, p in st.positions.items() if p.quantity > 1e-9}
    if account is not None:
        st.warnings.extend(regulatory_warnings(account, movements, cutoff))
    return st


def apply_movement(st: LedgerState, mv: dict) -> None:
    """Applies one movement to a running state (incremental replay)."""
    kind, amount = mv["kind"], float(mv["amount"])
    if kind in corporate.KINDS:
        corporate.apply(st, mv)
        return
    st.cash += amount
    fees = float(mv.get("fees") or 0.0)
    st.fees += fees
    if kind == "deposit":
        st.deposits += amount
    elif kind == "withdrawal":
        st.withdrawals += -amount
    elif kind in ("dividend", "interest"):
        st.income += amount
    elif kind == "fee":
        st.fees += -amount
    elif kind in ("buy", "term_deposit"):
        pos = st.positions.setdefault(mv["symbol"], Position(mv["symbol"]))
        qty = float(mv["quantity"])
        pos.cost += -amount
        pos.quantity += qty
        pos.last_trade_price, pos.last_trade_ts = float(mv["price"]), mv["ts"]
        if kind == "term_deposit":
            pos.is_term_deposit, pos.rate, pos.start, pos.maturity = True, mv["rate"], mv["ts"], mv["maturity"]
        elif mv.get("maturity"):
            pos.is_bond, pos.maturity = True, mv["maturity"]
            pos.rate = mv.get("rate") if mv.get("rate") is not None else pos.rate
    elif kind == "sell":
        pos = st.positions.setdefault(mv["symbol"], Position(mv["symbol"]))
        qty = float(mv["quantity"])
        if qty > pos.quantity + 1e-9:
            st.warnings.append(f"{mv['ts']} : vente de {qty:g} {mv['symbol']} pour {pos.quantity:g} détenus")
        pru = pos.pru or 0.0
        sold = min(qty, pos.quantity)
        pos.realized += amount - pru * sold
        pos.cost -= pru * sold
        pos.quantity -= sold
        pos.last_trade_price, pos.last_trade_ts = float(mv["price"]), mv["ts"]


def regulatory_warnings(account: dict, movements: list[dict], cutoff: str | None = None) -> list[str]:
    """PEA checks (French rules as understood on 2026-09-25 -- to confirm
    with the official source, service-public.fr): deposits capped at
    150 000 EUR; a withdrawal before the 5th anniversary closes the plan;
    EU-listed equities only (venue suffix heuristic)."""
    if account.get("kind") != "PEA":
        return []
    out: list[str] = []
    mvs = [m for m in movements if cutoff is None or m["ts"] <= cutoff]
    deposits = sum(float(m["amount"]) for m in mvs if m["kind"] == "deposit")
    if deposits > PEA_DEPOSIT_CAP_EUR:
        out.append(f"PEA : versements cumulés {deposits:,.0f} € > plafond {PEA_DEPOSIT_CAP_EUR:,.0f} €"
                   .replace(",", " "))
    opened = account.get("opened_on")
    if opened:
        fifth = (pd.Timestamp(opened) + pd.DateOffset(years=5)).date().isoformat()
        early = [m["ts"] for m in mvs if m["kind"] == "withdrawal" and m["ts"] < fifth]
        if early:
            out.append(f"PEA : retrait le {early[0]} avant le 5e anniversaire ({fifth}) — entraîne en principe "
                       "la clôture du plan")
    flagged = sorted({m["symbol"] for m in mvs if m["kind"] == "buy" and m["symbol"]
                      and not m["symbol"].endswith(PEA_LIKELY_ELIGIBLE_SUFFIXES)})
    if flagged:
        out.append("PEA : titre(s) probablement non éligible(s) (place hors UE/EEE) : " + ", ".join(flagged))
    return out
