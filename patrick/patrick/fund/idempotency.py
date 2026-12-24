"""Un envoi d'ordre répété n'écrit qu'une fois (CO4).

Le navigateur joint à chaque envoi une clé (`request_id`) qu'il garde tant que la saisie ne change pas. La première réponse est écrite dans la
MÊME transaction que l'ordre (`fund_request`, migration 0075) : un double clic, ou un nouvel essai après une réponse perdue, reçoit cette réponse.
La clé primaire de la table protège aussi deux processus qui écriraient en même temps, ce qu'un verrou en mémoire ne fait pas.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3

from patrick.fund import store

KEY_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
FIELD = "request_id"
KEEP_DAYS = 30


def key_of(req: dict) -> str | None:
    key = req.get(FIELD)
    if key in (None, ""):
        return None
    if not isinstance(key, str) or not KEY_RE.fullmatch(key):
        raise store.FundError("identifiant d'envoi invalide")
    return key


def _digest(req: dict) -> str:
    body = {k: v for k, v in req.items() if k != FIELD}
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()


def seen(conn: sqlite3.Connection, req: dict) -> dict | None:
    """Réponse déjà donnée à cet envoi (`repeated` vaut True), ou None. Même clé avec un autre contenu : refus, jamais un écrasement."""
    key = key_of(req)
    if key is None:
        return None
    row = conn.execute("SELECT digest, response_json FROM fund_request WHERE strategy_id = ? AND request_key = ?",
                       (req.get("strategy_id"), key)).fetchone()
    if row is None:
        return None
    if row[0] != _digest(req):
        raise store.FundError("cet envoi a déjà été enregistré avec un autre contenu : recharge la page avant de recommencer")
    return {**json.loads(row[1]), "repeated": True}


def record(conn: sqlite3.Connection, req: dict, response: dict) -> None:
    """À appeler DANS la transaction qui écrit l'ordre ; `sqlite3.IntegrityError` si un autre processus a déjà écrit cette clé."""
    key = key_of(req)
    if key is None:
        return
    conn.execute("DELETE FROM fund_request WHERE created_at < datetime('now', ?)", (f"-{KEEP_DAYS} days",))
    conn.execute("INSERT INTO fund_request (strategy_id, request_key, digest, response_json) VALUES (?, ?, ?, ?)",
                 (req.get("strategy_id"), key, _digest(req), json.dumps(response, default=str)))
