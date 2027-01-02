"""« Depuis ma dernière visite » (IV6) : signaux inversés, champions remplacés, ordres passés par les fonds, sur un seul écran de la Synthèse.

La date de la visite précédente vit dans le navigateur (`static/since_visit.js`) : elle appartient à celui qui regarde, pas à la base. Ici, trois
lectures, sans rien écrire. Un signal est « inversé » quand le MÊME modèle annonce maintenant le sens contraire de son dernier signal d'avant la
visite : un changement de modèle se lit dans la liste des champions, jamais comme un retournement du marché."""
from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta

from patrick.core.clock import parse_utc, utc_now
from patrick.core.sequences import chunked

MAX_DAYS = 60                # au-delà, « depuis ma dernière visite » ne se lit plus : la fenêtre s'arrête là
SHOWN = 5
REPLACED = "reason = 'won_duel' OR reason LIKE 'replaced_%'"
_LAST_SIGNALS = ("SELECT MAX(CASE WHEN recorded_at <= ? THEN journal_id END) AS before, MAX(CASE WHEN recorded_at > ? THEN journal_id END) AS after "
                 "FROM prediction_journal WHERE kind = 'signal' AND origin = 'live' GROUP BY run_id HAVING before IS NOT NULL AND after IS NOT NULL")


def parse_since(text: str | None, now: datetime | None = None) -> datetime | None:
    """Date de la visite précédente envoyée par le navigateur, en UTC ; `None` si elle est illisible ou à venir."""
    now = now or utc_now()
    try:
        since = parse_utc(str(text or "").replace("Z", "+00:00")).astimezone(UTC)
    except (TypeError, ValueError, OverflowError):
        return None
    return None if since > now else max(since, now - timedelta(days=MAX_DAYS))


def _grouped(pairs: list[tuple[str, int]]) -> list[tuple[str, list[int]]]:
    """Couples réunis par cible, dans l'ordre reçu."""
    out: dict[str, list[int]] = {}
    for target, horizon in pairs:
        out.setdefault(target, []).append(int(horizon))
    return [(target, sorted(horizons)) for target, horizons in out.items()]


def flipped_signals(conn: sqlite3.Connection, stamp: str, proven: set[tuple[str, int]]) -> dict:
    """Champions dont le dernier signal a changé de sens depuis `stamp` : `n`, `n_proven` et `rows` (`target`, `horizon`, `up`, `proven`), les couples
    au signal démontré d'abord, puis les plus tranchés."""
    pairs = conn.execute(_LAST_SIGNALS, (stamp, stamp)).fetchall()
    signals = {}
    for chunk in chunked([i for pair in pairs for i in pair]):
        for row in conn.execute("SELECT j.journal_id, j.target, j.horizon, j.y_pred, j.p_up FROM prediction_journal j JOIN champion c ON c.run_id = j.run_id "
                                f"WHERE j.y_pred IS NOT NULL AND j.journal_id IN ({','.join('?' for _ in chunk)})", chunk):
            signals[row[0]] = row[1:]
    rows = []
    for before, after in pairs:
        if before not in signals or after not in signals:
            continue
        target, horizon, y_pred, p_up = signals[after]
        up = y_pred >= 2                                   # classes 2 et 3 : hausse (même lecture que `tracking/live_record.py`)
        if up != (signals[before][2] >= 2):
            rows.append({"target": target, "horizon": int(horizon), "up": up, "proven": (target, int(horizon)) in proven,
                         "edge": abs(p_up - 0.5) if p_up is not None else 0.0})
    rows.sort(key=lambda r: (not r["proven"], -r["edge"], r["target"], r["horizon"]))
    return {"n": len(rows), "n_proven": sum(r["proven"] for r in rows), "rows": rows[:SHOWN]}


def overview(conn: sqlite3.Connection, since: datetime, proven: set[tuple[str, int]]) -> dict:
    """Les trois listes depuis `since` : `signals` (`flipped_signals`), `champions` et `orders` (`n` et les plus récents dans `rows`)."""
    stamp = since.strftime("%Y-%m-%d %H:%M:%S")
    replaced = conn.execute(f"SELECT target, horizon FROM champion WHERE promoted_at > ? AND ({REPLACED}) ORDER BY promoted_at DESC", (stamp,)).fetchall()
    orders = conn.execute("SELECT s.name, o.action, o.side, o.symbol, s.strategy_id FROM fund_order o JOIN fund_strategy s USING (strategy_id) "
                          "WHERE o.created_at > ? ORDER BY o.order_id DESC", (stamp,)).fetchall()
    groups = _grouped(replaced)[:SHOWN]
    return {"signals": flipped_signals(conn, stamp, proven),
            "champions": {"n": len(replaced), "rows": groups, "shown": sum(len(h) for _t, h in groups)},
            "orders": {"n": len(orders), "rows": [dict(zip(("fund", "action", "side", "symbol", "strategy_id"), o, strict=True)) for o in orders[:SHOWN]]}}
