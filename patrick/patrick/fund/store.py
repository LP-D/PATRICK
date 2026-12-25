"""Persistance des stratégies et des ordres (migration 0029). Aucune position
ni aucun solde n'est stocké : tout se recalcule depuis les ordres."""
from __future__ import annotations

import datetime as dt
import json
import math
import sqlite3
import uuid

import pandas as pd

from patrick.core.clock import utc_today
from patrick.wealth.ledger import PEA_DEPOSIT_CAP_EUR

WRAPPERS = ("PEA", "CTO")
# Catégories d'une stratégie (ADR 0026, 0029) : `quant` = fonds d'étude (capital virtuel de 10 M€, vente à découvert, frais estimés) ; `real` = fonds
# reproductibles par un particulier (CTO ou PEA de 5 000 €, achat seulement, frais forfaitaires par ordre) ; `lab` = fonds de test qui combinent
# plusieurs sources de signal (ML/DL, RL, modèles de volatilité : `fund/combo.py`). Les totaux ne se somment jamais d'une catégorie à l'autre.
CATEGORIES = ("quant", "real", "lab")
MAX_FLAT_FEE = 100.0                  # € par ordre : au-delà, c'est une faute de saisie
ACTIONS = ("open", "increase", "reduce", "close", "modify")
INSTRUMENT_KINDS = ("equity", "etf", "future", "cfd")
_STRATEGY_COLUMNS = ("strategy_id", "name", "wrapper", "base_currency", "initial_capital", "opened_on",
                     "archived", "created_at", "category", "fee_flat", "impact_coef")
_ORDER_COLUMNS = ("order_id", "strategy_id", "position_id", "ts", "action", "instrument_kind", "symbol", "side",
                  "quantity", "price", "price_source", "currency", "fx_rate", "fees", "fees_source", "fee_seed",
                  "spec_json", "note")


_NOW = "strftime('%Y-%m-%d %H:%M:%f', 'now')"          # UTC, au millième : se compare comme du texte


class FundError(ValueError):
    """Entrée invalide (400 à l'API)."""


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


def touch_strategy(conn: sqlite3.Connection, strategy_id: str) -> None:
    """Date la dernière modification d'une stratégie (ses ordres et ses règles comptent) : c'est elle qui décide,
    quand deux PC échangent leurs fonds, quelle version d'une stratégie est la plus récente. À appeler dans la
    transaction qui change la stratégie, ses ordres ou ses règles."""
    conn.execute(f"UPDATE fund_strategy SET updated_at = {_NOW} WHERE strategy_id = ?", (strategy_id,))


def _iso(value) -> str:
    if not isinstance(value, (str, dt.date)):                # liste, nombre, None : refus lisible, jamais une exception
        raise FundError(f"date invalide : {value!r}")
    try:
        day = pd.Timestamp(value)
    except (TypeError, ValueError) as exc:
        raise FundError(f"date invalide : {value!r}") from exc
    if pd.isna(day):
        raise FundError(f"date invalide : {value!r}")
    return day.date().isoformat()


# -------------------------------------------------------------- strategies

def create_strategy(conn: sqlite3.Connection, name: str, wrapper: str, initial_capital, opened_on,
                    base_currency: str = "EUR", category: str = "quant", fee_flat=None) -> str:
    """`category` : `quant` ou `real` (ADR 0026). `fee_flat` : frais forfaitaire par ordre en euros (None : frais estimés)."""
    if name is not None and not isinstance(name, str):
        raise FundError("nom de stratégie invalide : texte attendu")
    name = (name or "").strip()
    if not name:
        raise FundError("nom de stratégie manquant")
    if wrapper not in WRAPPERS:
        raise FundError(f"enveloppe inconnue : {wrapper!r} ({WRAPPERS})")
    if category not in CATEGORIES:
        raise FundError(f"catégorie inconnue : {category!r} ({CATEGORIES})")
    capital = _check_capital(initial_capital, wrapper)
    flat = check_flat_fee(fee_flat)
    opened = _iso(opened_on)
    if opened > utc_today().isoformat():
        raise FundError("la date d'ouverture ne peut pas être dans le futur")
    strategy_id = new_id("str")
    with conn:
        conn.execute("INSERT INTO fund_strategy (strategy_id, name, wrapper, base_currency, initial_capital, "
                     f"opened_on, category, fee_flat, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, {_NOW})",
                     (strategy_id, name[:120], wrapper, (base_currency or "EUR").upper()[:3], capital, opened, category, flat))
    return strategy_id


def finite_number(value, name: str) -> float:
    """Nombre fini saisi dans un réglage, `FundError` nommant le réglage sinon (un booléen n'est pas un nombre)."""
    try:
        out = float(value)
    except (TypeError, ValueError) as exc:
        raise FundError(f"{name} invalide : nombre attendu ({value!r})") from exc
    if isinstance(value, bool) or not math.isfinite(out):
        raise FundError(f"{name} invalide : nombre fini attendu")
    return out


def check_flat_fee(value) -> float | None:
    """Frais forfaitaire par ordre : None (frais estimés) ou un nombre fini entre 0 et `MAX_FLAT_FEE` euros."""
    if value is None or value == "":
        return None
    try:
        fee = float(str(value).replace(",", ".").replace(" ", ""))
    except ValueError as exc:
        raise FundError(f"frais forfaitaires invalides : {value!r}") from exc
    if isinstance(value, bool) or not math.isfinite(fee) or not 0 <= fee <= MAX_FLAT_FEE:
        raise FundError(f"frais forfaitaires invalides : entre 0 et {MAX_FLAT_FEE:g} € par ordre attendu ({value!r})")
    return fee


def _check_capital(initial_capital, wrapper: str) -> float:
    try:
        capital = float(str(initial_capital).replace(",", ".").replace(" ", ""))
    except ValueError as exc:
        raise FundError(f"capital invalide : {initial_capital!r}") from exc
    if not math.isfinite(capital) or capital <= 0:
        raise FundError("le capital doit être strictement positif")
    if wrapper == "PEA" and capital > PEA_DEPOSIT_CAP_EUR:
        raise FundError(f"PEA : capital {capital:,.0f} € > plafond de versements {PEA_DEPOSIT_CAP_EUR:,.0f} €"
                        .replace(",", " "))
    return capital


def set_impact(conn: sqlite3.Connection, strategy_id: str, coef) -> None:
    """QT1 : coefficient d'impact de marché d'un fonds du laboratoire (vide ou 0 : éteint). Il compte dans les ordres suivants ; les frais
    des ordres déjà passés ne sont jamais refaits."""
    from patrick.fund import fees

    strategy = get_strategy(conn, strategy_id)
    if strategy is None:
        raise FundError("stratégie introuvable")
    value = None if coef in (None, "") else finite_number(coef, "coefficient d'impact")
    if value is not None and not 0 <= value <= fees.MAX_IMPACT:
        raise FundError(f"coefficient d'impact hors bornes (0 à {fees.MAX_IMPACT:g})")
    if value and strategy["category"] != "lab":
        raise FundError("l'impact de marché ne se règle que sur un fonds du laboratoire")
    if value and strategy["fee_flat"] is not None:
        raise FundError("ce fonds a des frais forfaitaires, tout compris : l'impact ne s'y ajoute pas")
    with conn:
        conn.execute("UPDATE fund_strategy SET impact_coef = ? WHERE strategy_id = ?", (value or None, strategy_id))
        touch_strategy(conn, strategy_id)


def set_terms(conn: sqlite3.Connection, strategy_id: str, *, category: str, fee_flat, initial_capital) -> bool:
    """Aligne une stratégie sur les conditions de sa gamme (catégorie, frais forfaitaires, capital). Sans ordre, tout change ; avec des ordres,
    seule la catégorie peut changer (frais et capital font l'historique : le changer réécrirait le passé). Renvoie True si quelque chose a changé,
    `FundError` si des ordres empêchent d'appliquer les frais ou le capital demandés."""
    strategy = get_strategy(conn, strategy_id)
    if strategy is None:
        raise FundError("stratégie introuvable")
    if category not in CATEGORIES:
        raise FundError(f"catégorie inconnue : {category!r} ({CATEGORIES})")
    flat = check_flat_fee(fee_flat)
    capital = _check_capital(initial_capital, strategy["wrapper"])
    same_fee = (flat is None and strategy["fee_flat"] is None) or (
        flat is not None and strategy["fee_flat"] is not None and abs(float(strategy["fee_flat"]) - flat) < 1e-9)
    same_capital = abs(float(strategy["initial_capital"]) - capital) < 0.005
    if strategy["category"] == category and same_fee and same_capital:
        return False
    has_orders = conn.execute("SELECT 1 FROM fund_order WHERE strategy_id = ? LIMIT 1", (strategy_id,)).fetchone() is not None
    if has_orders and not (same_fee and same_capital):
        raise FundError(f"« {strategy['name']} » a déjà des ordres : ses frais et son capital sont figés (la supprimer ou la renommer d'abord)")
    with conn:
        conn.execute("UPDATE fund_strategy SET category = ?, fee_flat = ?, initial_capital = ? WHERE strategy_id = ?",
                     (category, flat, capital, strategy_id))
        touch_strategy(conn, strategy_id)
    return True


def get_strategy(conn: sqlite3.Connection, strategy_id: str) -> dict | None:
    row = conn.execute(f"SELECT {', '.join(_STRATEGY_COLUMNS)} FROM fund_strategy WHERE strategy_id = ?",
                       (strategy_id,)).fetchone()
    return dict(zip(_STRATEGY_COLUMNS, row, strict=False)) if row else None


def list_strategies(conn: sqlite3.Connection, include_archived: bool = False) -> list[dict]:
    sql = f"SELECT {', '.join(_STRATEGY_COLUMNS)} FROM fund_strategy"
    if not include_archived:
        sql += " WHERE archived = 0"
    return [dict(zip(_STRATEGY_COLUMNS, r, strict=False)) for r in conn.execute(sql + " ORDER BY created_at, rowid")]


def update_strategy(conn: sqlite3.Connection, strategy_id: str, **fields) -> None:
    allowed = {"name", "archived"}
    unknown = set(fields) - allowed
    if unknown:
        raise FundError(f"champ(s) non modifiable(s) : {sorted(unknown)}")
    if "name" in fields:
        if not isinstance(fields["name"], str):
            raise FundError("nom de stratégie invalide : texte attendu")
        if not fields["name"].strip():
            raise FundError("nom de stratégie manquant")
        fields["name"] = fields["name"].strip()[:120]
    if not fields:
        return
    sets = ", ".join(f"{k} = ?" for k in fields)
    with conn:
        conn.execute(f"UPDATE fund_strategy SET {sets} WHERE strategy_id = ?", (*fields.values(), strategy_id))
        touch_strategy(conn, strategy_id)


def get_autopilot(conn: sqlite3.Connection, strategy_id: str) -> dict | None:
    """Réglages du pilote automatique d'une stratégie (`None` : jamais configuré)."""
    row = conn.execute("SELECT autopilot_json FROM fund_strategy WHERE strategy_id = ?", (strategy_id,)).fetchone()
    return json.loads(row[0]) if row and row[0] else None


def set_autopilot(conn: sqlite3.Connection, strategy_id: str, config: dict | None) -> None:
    """Enregistre (ou efface, avec `None`) les réglages du pilote automatique ; date la stratégie."""
    if get_strategy(conn, strategy_id) is None:
        raise FundError("stratégie introuvable")
    with conn:
        conn.execute("UPDATE fund_strategy SET autopilot_json = ? WHERE strategy_id = ?",
                     (None if config is None else json.dumps(config, sort_keys=True), strategy_id))
        touch_strategy(conn, strategy_id)


def get_study(conn: sqlite3.Connection, strategy_id: str) -> dict | None:
    """IM15 : étude du laboratoire suivie par ce fonds et avancement de son suivi (`None` : aucune), voir `fund/study.py`."""
    row = conn.execute("SELECT study_json FROM fund_strategy WHERE strategy_id = ?", (strategy_id,)).fetchone()
    return json.loads(row[0]) if row and row[0] else None


def set_study(conn: sqlite3.Connection, strategy_id: str, study: dict) -> None:
    with conn:
        conn.execute("UPDATE fund_strategy SET study_json = ? WHERE strategy_id = ?", (json.dumps(study, sort_keys=True, ensure_ascii=False), strategy_id))
        touch_strategy(conn, strategy_id)


def delete_strategy(conn: sqlite3.Connection, strategy_id: str) -> None:
    with conn:
        if conn.execute("DELETE FROM fund_strategy WHERE strategy_id = ?", (strategy_id,)).rowcount:
            conn.execute(f"INSERT OR REPLACE INTO fund_deleted (strategy_id, deleted_at) VALUES (?, {_NOW})",
                         (strategy_id,))


# ------------------------------------------------------------------ orders

def _order_row(raw: dict) -> dict:
    out = {k: raw.get(k) for k in _ORDER_COLUMNS if k not in ("order_id", "spec_json")}
    out["spec_json"] = json.dumps(raw.get("spec") or {}, sort_keys=True)
    return out


def _parse_order(row: tuple) -> dict:
    o = dict(zip(_ORDER_COLUMNS, row, strict=False))
    o["spec"] = json.loads(o.pop("spec_json") or "{}")
    return o


def insert_order(conn: sqlite3.Connection, raw: dict, also=None) -> int:
    """`also(order_id)` (facultatif) s'exécute dans la même transaction : s'il échoue, l'ordre n'est pas écrit."""
    r = _order_row(raw)
    cols = list(r)
    with conn:
        cur = conn.execute(f"INSERT INTO fund_order ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})",
                           tuple(r[c] for c in cols))
        touch_strategy(conn, r["strategy_id"])
        order_id = int(cur.lastrowid)
        if also is not None:
            also(order_id)
    return order_id


def insert_orders(conn: sqlite3.Connection, raws: list[dict]) -> None:
    """Plusieurs ordres d'un même fonds en UNE transaction : tous écrits, ou aucun."""
    with conn:
        for r in map(_order_row, raws):
            conn.execute(f"INSERT INTO fund_order ({', '.join(r)}) VALUES ({', '.join('?' for _ in r)})", tuple(r.values()))
        touch_strategy(conn, raws[0]["strategy_id"])


def update_order(conn: sqlite3.Connection, order_id: int, raw: dict) -> None:
    r = _order_row(raw)
    sets = ", ".join(f"{c} = ?" for c in r)
    with conn:
        before = conn.execute("SELECT strategy_id FROM fund_order WHERE order_id = ?", (order_id,)).fetchone()
        conn.execute(f"UPDATE fund_order SET {sets} WHERE order_id = ?", (*r.values(), order_id))
        for strategy_id in {r["strategy_id"], before[0] if before else None} - {None}:
            touch_strategy(conn, strategy_id)


def rewrite_orders(conn: sqlite3.Connection, strategy_id: str, updates: dict[int, dict], deletions: list[int]) -> None:
    """Recalage d'un fonds (`resettle`) en UNE transaction : `updates` = ordre -> nouvelles valeurs de `ts`, `price`, `fx_rate` ;
    `deletions` = ordres retirés. Seuls les ordres de `strategy_id` sont touchés."""
    allowed = {"ts", "price", "fx_rate"}
    with conn:
        for order_id, fields in updates.items():
            unknown = set(fields) - allowed
            if unknown:
                raise FundError(f"champ(s) non recalable(s) : {sorted(unknown)}")
            sets = ", ".join(f"{c} = ?" for c in fields)
            conn.execute(f"UPDATE fund_order SET {sets} WHERE order_id = ? AND strategy_id = ?",
                         (*fields.values(), order_id, strategy_id))
        for order_id in deletions:
            conn.execute("DELETE FROM fund_order WHERE order_id = ? AND strategy_id = ?", (order_id, strategy_id))
        touch_strategy(conn, strategy_id)


def get_order(conn: sqlite3.Connection, order_id: int) -> dict | None:
    row = conn.execute(f"SELECT {', '.join(_ORDER_COLUMNS)} FROM fund_order WHERE order_id = ?",
                       (order_id,)).fetchone()
    return _parse_order(row) if row else None


def list_orders(conn: sqlite3.Connection, strategy_id: str) -> list[dict]:
    rows = conn.execute(f"SELECT {', '.join(_ORDER_COLUMNS)} FROM fund_order WHERE strategy_id = ? "
                        "ORDER BY ts, order_id", (strategy_id,)).fetchall()
    return [_parse_order(r) for r in rows]


def delete_position(conn: sqlite3.Connection, position_id: str) -> int:
    with conn:
        owners = [row[0] for row in conn.execute("SELECT DISTINCT strategy_id FROM fund_order WHERE position_id = ?",
                                                 (position_id,))]
        cur = conn.execute("DELETE FROM fund_order WHERE position_id = ?", (position_id,))
        for strategy_id in owners:
            touch_strategy(conn, strategy_id)
    return cur.rowcount
