"""Calendrier des résultats limité aux titres détenus (IM40). Les positions viennent du patrimoine réel, lu et jamais modifié.

L'actualisation n'enregistre que les annonces À VENIR des titres détenus : elle n'ajoute aucun événement passé aux études de la page.
"""
from __future__ import annotations

import logging
from datetime import date

from patrick.earnings import schedule, store
from patrick.wealth import ledger

HORIZON_DAYS = 120
log = logging.getLogger(__name__)


def held_symbols(conn) -> list[str]:
    """Titres encore détenus dans les comptes réels (hors obligations et dépôts à terme)."""
    held = set()
    for account in ledger.list_accounts(conn):
        if account["mode"] != "real":
            continue
        state = ledger.replay(ledger.list_movements(conn, account["account_id"]))
        held |= {s for s, p in state.positions.items() if not (p.is_bond or p.is_term_deposit)}
    return sorted(held)


def calendar(conn, today: date, days: int = HORIZON_DAYS) -> dict:
    """`rows` : annonces à venir des titres détenus dans les `days` jours, par date ; `without_date` : titres détenus sans date connue.
    Une date que Yahoo a déplacée est remplacée par celle du dernier relevé ; une date saisie à la main reste."""
    symbols = held_symbols(conn)
    store.ensure_schema(conn)
    rows, dated = [], set()
    for symbol in symbols:
        last = store.calendar_fetched_at(conn, symbol)
        found = conn.execute(
            "SELECT ann_date, ann_local_time, timing, timing_source, uncertain, reason, eps_estimate FROM earn_calendar "
            "WHERE symbol = ? AND ann_date >= ? AND eps_actual IS NULL AND (timing_source = 'user' OR source != 'yahoo' "
            "OR fetched_at >= datetime(?, '-1 minute')) ORDER BY ann_date", (symbol, today.isoformat(), last)).fetchall()
        if found:
            dated.add(symbol)
        info = store.get_instrument(conn, symbol) or {}
        for day, clock, timing, source, uncertain, reason, eps in found:
            left = (date.fromisoformat(day) - today).days
            if left <= days:
                rows.append({"symbol": symbol, "name": info.get("longName") or info.get("shortName") or "", "ann_date": day,
                             "ann_local_time": clock, "timing": timing, "timing_source": source, "uncertain": bool(uncertain),
                             "reason": reason or "", "eps_estimate": eps, "days_left": left})
    rows.sort(key=lambda r: (r["ann_date"], r["symbol"]))
    return {"rows": rows, "held": len(symbols), "without_date": [s for s in symbols if s not in dated]}


def refresh(conn, provider, today: date, progress=None) -> dict:
    """Relit chez Yahoo les dates à venir de chaque titre détenu. Un titre en échec n'arrête pas les autres."""
    symbols = held_symbols(conn)
    dated, failed = 0, []
    for i, symbol in enumerate(symbols):
        try:
            raw = provider.calendar(symbol)
            upcoming = [r for r in schedule.calendar_rows(symbol, raw) if r["ann_date"] >= today.isoformat()] if len(raw) else []
            store.upsert_calendar(conn, upcoming)
            dated += bool(upcoming)
        except Exception as exc:  # noqa: BLE001 -- frontière fournisseur : la panne d'un titre est rapportée, pas propagée
            log.info("dates de %s non lues : %s: %s", symbol, type(exc).__name__, exc)
            failed.append(symbol)
        if progress:
            progress(i + 1, len(symbols), symbol)
    return {"symbols": len(symbols), "dated": dated, "failed": failed}
