"""IM30 : opérations sur titres (changement de symbole, fusion, scission, division) d'un compte du patrimoine.

Table à part (`wealth_corporate_action`, migration 0075). `ledger.list_movements` rend chaque opération parmi les mouvements, à sa date et AVANT
ceux du même jour (`movement_id` vide), avec un `amount` nul : tout ce qui rejoue le registre (positions, valeur, plus-values) en tient compte.

Effet sur la quantité détenue Q, de coût C (`apply`) :
- `rename`  : le nouveau symbole reprend Q et C tels quels ;
- `merger`  : Q × ratio titres du nouvel émetteur, coût C entier ; la soulte (`cash_per_share` × Q) va aux liquidités et au résultat réalisé ;
- `spinoff` : les titres d'origine restent, Q × ratio nouveaux titres s'ajoutent, et `cost_share` du coût les suit ;
- `split`   : Q × ratio titres, même coût (ratio 0,1 pour un regroupement de dix titres en un).
Sans espèces, aucun gain n'est donc réalisé et le coût total ne bouge pas. La part du coût et le traitement fiscal exact d'une opération se
lisent sur l'avis d'opéré : ce module ne les devine pas.

Cours : Yahoo divise TOUT l'historique d'un titre le jour d'une division. La quantité d'avant la division se valorise donc avec le cours
multiplié par le ratio (`unadjusted`), sans quoi la valeur passée du compte serait fausse d'autant.
"""
from __future__ import annotations

import hashlib
import sqlite3
from datetime import timedelta

import pandas as pd

from patrick.core.clock import utc_today

KINDS = ("rename", "merger", "spinoff", "split")
MAX_RATIO = 10_000.0
_COLUMNS = ("uid", "account_id", "ts", "kind", "symbol", "new_symbol", "ratio", "cost_share", "cash_per_share", "note")
_EMPTY = {"movement_id": None, "quantity": None, "price": None, "amount": 0.0, "fees": 0.0, "rate": None, "maturity": None}
_EPS = 1e-9


def make_uid(account_id: str, action: dict) -> str:
    """Identifiant tiré du contenu : la même opération saisie sur deux PC porte le même, et ne compte qu'une fois après leur échange."""
    key = "|".join((account_id, action["ts"], action["kind"], action["symbol"], action["new_symbol"] or ""))
    return "ca_" + hashlib.sha256(key.encode()).hexdigest()[:24]


def normalise(raw: dict) -> dict:
    from patrick.wealth import ledger

    kind = str(raw.get("kind") or "").strip().lower()
    if kind not in KINDS:
        raise ledger.LedgerError(f"type d'opération inconnu : {raw.get('kind')!r} ({KINDS})")
    if not raw.get("ts"):
        raise ledger.LedgerError("date manquante")
    ts = ledger._iso_date(raw["ts"])
    if ts > (utc_today() + timedelta(days=1)).isoformat():
        raise ledger.LedgerError("la date est dans le futur")
    symbol = str(raw.get("symbol") or "").strip().upper()
    new_symbol = str(raw.get("new_symbol") or "").strip().upper() or None
    if not symbol:
        raise ledger.LedgerError("titre manquant")
    if kind == "split":
        new_symbol = None
    elif not new_symbol:
        raise ledger.LedgerError("nouveau symbole manquant")
    elif new_symbol == symbol:
        raise ledger.LedgerError("le nouveau symbole est identique à l'ancien")
    ratio = 1.0 if kind == "rename" else ledger._num(raw.get("ratio"), "ratio", required=True)
    if not 0 < ratio <= MAX_RATIO:
        raise ledger.LedgerError("ratio strictement positif requis")
    if kind == "split" and abs(ratio - 1) < _EPS:
        raise ledger.LedgerError("une division au ratio de 1 ne change rien")
    cost_share = ledger._num(raw.get("cost_share"), "part du coût", required=True) if kind == "spinoff" else 0.0
    if not 0 <= cost_share <= 1:
        raise ledger.LedgerError("part du coût : entre 0 et 100 %")
    cash = 0.0 if kind == "rename" else ledger._num(raw.get("cash_per_share"), "espèces par titre") or 0.0
    if cash < 0:
        raise ledger.LedgerError("espèces par titre négatives")
    return {"ts": ts, "kind": kind, "symbol": symbol, "new_symbol": new_symbol, "ratio": ratio, "cost_share": cost_share, "cash_per_share": cash,
            "note": str(raw.get("note") or "").strip()[:300] or None}


def list_actions(conn: sqlite3.Connection, account_id: str | None = None) -> list[dict]:
    """Opérations, sous la forme d'un mouvement (voir le module)."""
    where, params = ("", ()) if account_id is None else (" WHERE account_id = ?", (account_id,))
    rows = conn.execute(f"SELECT {', '.join(_COLUMNS)} FROM wealth_corporate_action{where} ORDER BY ts, created_at, uid", params)
    return [{**_EMPTY, **dict(zip(_COLUMNS, r, strict=True))} for r in rows]


def apply(st, action: dict) -> None:
    """Applique l'opération à un `LedgerState`. Titre non détenu à cette date : un avertissement, aucun effet."""
    from patrick.wealth.ledger import Position

    old = st.positions.get(action["symbol"])
    if old is None or old.quantity <= _EPS:
        st.warnings.append(f"{action['ts']} : opération sur {action['symbol']}, titre non détenu à cette date, sans effet")
        return
    kind, ratio, cash = action["kind"], float(action["ratio"]), old.quantity * float(action["cash_per_share"])
    st.cash += cash
    if kind == "split":
        old.quantity *= ratio
        old.last_trade_price = old.last_trade_price / ratio if old.last_trade_price else old.last_trade_price
        old.realized += cash
        return
    new = st.positions.setdefault(action["new_symbol"], Position(action["new_symbol"]))
    quantity = old.quantity * ratio
    spun = kind == "spinoff"
    cost = old.cost * float(action["cost_share"]) if spun else old.cost
    if new.last_trade_ts is None:                 # sans cotation du nouveau titre : dernier prix connu, ramené au nouveau nombre de titres
        new.last_trade_price = cost / quantity if spun else (old.last_trade_price or 0.0) / ratio
        new.last_trade_ts = action["ts"] if spun else old.last_trade_ts
    if kind == "rename":
        new.is_bond, new.rate, new.maturity = old.is_bond, old.rate, old.maturity
    new.quantity += quantity
    new.cost += cost
    old.cost -= cost
    if spun:
        old.realized += cash
        old.last_trade_price = (old.last_trade_price or 0.0) * (1 - float(action["cost_share"]))
    else:
        new.realized += old.realized + cash
        old.quantity = old.cost = old.realized = 0.0


def carried(movements: list[dict], symbol: str, ts: str) -> tuple[str, float]:
    """Ce qu'est devenu un titre détenu le `ts` : `(symbole d'aujourd'hui, titres d'aujourd'hui pour un titre d'alors)`, à travers les divisions et
    les changements de symbole. Une fusion change d'émetteur : le titre s'arrête là."""
    factor = 1.0
    for m in sorted((m for m in movements if m["kind"] in ("split", "rename") and m["ts"] > ts), key=lambda m: m["ts"]):
        if m["symbol"] == symbol:
            factor *= m["ratio"]
            symbol = m["new_symbol"] or symbol
    return symbol, factor


def _unadjust(series: pd.Series, splits: list[tuple[str, float]]) -> pd.Series:
    out = series.dropna().sort_index()
    if out.empty:
        return series
    for ts, ratio in splits:
        day = pd.Timestamp(ts)
        before = out.index < day
        if not before.any():
            continue
        last = float(out[before].iloc[-1])
        adjusted = bool((~before).any())          # une cotation depuis la division : la source a déjà divisé tout l'historique
        if day not in out.index:                  # pas de cotation ce jour-là : le dernier cours, compté en nouveaux titres
            out.loc[day] = last if adjusted else last / ratio
            out = out.sort_index()
        if adjusted:
            out[out.index < day] *= ratio
    out.attrs.update(series.attrs)
    return out


def unadjusted(prices, movements: list[dict]):
    """Le fournisseur de cours `prices`, où les titres divisés retrouvent avant chaque division le cours de l'époque."""
    splits: dict[str, list[tuple[str, float]]] = {}
    for m in movements:
        if m["kind"] == "split":
            splits.setdefault(m["symbol"], []).append((m["ts"], float(m["ratio"])))
    if not splits:
        return prices

    def provider(symbol: str):
        series = prices(symbol)
        return series if series is None or symbol not in splits else _unadjust(series.astype(float), sorted(splits[symbol]))
    return provider


def _shown(state, symbols: tuple) -> list[dict]:
    out = []
    for symbol in symbols:
        pos = state.positions.get(symbol) if symbol else None
        if pos is not None and pos.quantity > _EPS:
            out.append({"symbol": symbol, "quantity": pos.quantity, "cost": pos.cost, "pru": pos.pru})
    return out


def record(conn: sqlite3.Connection, account_id: str, raw: dict) -> dict:
    """Enregistre l'opération, ou ne fait que la calculer si `raw["preview"]`. `{uid, before, after, cash, warnings}` : positions des titres
    concernés la veille et juste après, espèces reçues, avertissements nouveaux (une vente postérieure devenue impossible, par exemple)."""
    from patrick.wealth import ledger

    if ledger.get_account(conn, account_id) is None:
        raise ledger.LedgerError(f"compte introuvable : {account_id}")
    action = normalise(raw)
    uid = make_uid(account_id, action)
    history = ledger.list_movements(conn, account_id)
    if any(m.get("uid") == uid for m in history):
        raise ledger.LedgerError("cette opération est déjà enregistrée")
    eve = (pd.Timestamp(action["ts"]) - pd.Timedelta(days=1)).date().isoformat()
    before = ledger.replay(history, as_of=eve)
    held = before.positions.get(action["symbol"])
    if held is None:
        raise ledger.LedgerError(f"aucun titre {action['symbol']} détenu avant le {action['ts']} dans ce compte")
    if held.is_term_deposit or (held.is_bond and action["kind"] != "rename"):
        raise ledger.LedgerError("opération réservée aux actions et aux fonds")
    names = (action["symbol"], action["new_symbol"])
    shown_before = _shown(before, names)
    entry = {**_EMPTY, "uid": uid, "account_id": account_id, **action}
    after = ledger.replay(history, as_of=eve)
    apply(after, entry)
    old_warnings = ledger.replay(history).warnings
    warnings = [w for w in ledger.replay([entry, *history]).warnings if w not in old_warnings]
    if not raw.get("preview"):
        _insert(conn, account_id, uid, action)
    return {"uid": uid, "before": shown_before, "after": _shown(after, names), "cash": after.cash - before.cash, "warnings": warnings}


def _insert(conn: sqlite3.Connection, account_id: str, uid: str, action: dict) -> None:
    from patrick.wealth.ledger import NOW_SQL

    values = {"uid": uid, "account_id": account_id, **action}
    with conn:
        conn.execute("DELETE FROM wealth_deleted WHERE kind = 'movement' AND uid = ?", (uid,))      # supprimée puis ressaisie
        conn.execute(f"INSERT INTO wealth_corporate_action ({', '.join(values)}, updated_at) VALUES ({', '.join('?' for _ in values)}, {NOW_SQL})",
                     tuple(values.values()))


def copy(conn: sqlite3.Connection, source_id: str, target_id: str) -> None:
    """Recopie les opérations d'un compte dans un autre (copie fictive)."""
    for a in list_actions(conn, source_id):
        action = {k: a[k] for k in _COLUMNS if k not in ("uid", "account_id")}
        _insert(conn, target_id, make_uid(target_id, action), action)


def delete(conn: sqlite3.Connection, uid: str) -> None:
    from patrick.wealth import ledger

    with conn:
        if conn.execute("DELETE FROM wealth_corporate_action WHERE uid = ?", (uid,)).rowcount == 0:
            raise ledger.LedgerError("opération introuvable")
        ledger._tombstone(conn, "movement", uid)
