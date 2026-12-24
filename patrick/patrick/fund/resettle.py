"""Recalage de l'historique des ordres automatiques passés trop tôt (ADR 0051).

Avant l'ADR 0051, le cycle de la nuit (vers 4 h) passait un ordre dû le jour J au dernier cours connu, celui de la veille : vente au cours
de l'achat (P&L = deux frais dans un fonds reproductible), achat au cours du jour du signal. Le cycle corrigé attend la clôture de la
séance ; ce module ramène les ordres déjà passés sur la séance où le cycle corrigé les aurait exécutés, puis rejoue chaque fonds.

Pour chaque ordre automatique (note `auto:`) :
- jour demandé : celui du plan de la règle (`systematic.plan`). Règle dont le plan ne se calcule plus (retirée, run élagué) : jour du
  signal + 1 jour pour une ouverture, échéance recalculée depuis l'ouverture corrigée pour une fermeture orpheline, et pour une autre
  fermeture d'une règle à l'horizon : échéance (jour de la note) ou signal contraire (jour de la note + 1), devinée par `_close_kind` ;
- séance : `systematic._settled_session`, la même règle que le cycle (première barre à partir du jour demandé, fermeture au plus tôt
  N séances après l'ouverture corrigée, dernière barre seulement si elle a été lue après la clôture) ;
- séance pas encore close : l'ordre est retiré, avec la fermeture de sa position ; le cycle suivant le repasse à la bonne séance ;
- prix : clôture de cette séance (en cours d'alors : l'historique stocké est ajusté des fractionnements postérieurs), change du même
  jour. Quantité et frais inchangés. Les ordres déjà sur la bonne séance ne bougent pas ;
- une ouverture qu'il n'y a plus de quoi payer une fois les autres recalées (le cycle l'aurait refusée) est retirée avec sa fermeture
  (`_without_cash_shortfalls`).

Aperçu par défaut. `apply=True` : sous le verrou du cycle des fonds (aucun cycle n'écrit pendant le recalage), recalcule l'aperçu,
sauvegarde le fonds en JSON, puis écrit tout en une transaction. Seulement sur le PC qui pilote les fonds (ADR 0048) : l'autre PC
garderait sa version et la synchronisation l'écraserait."""
from __future__ import annotations

import collections
import datetime as dt
import sqlite3
from pathlib import Path

import pandas as pd

from patrick.core import paths
from patrick.core import settings as settings_mod
from patrick.fund import autopilot, engine, kpis, prices, share, store, systematic

_HEDGE = "_hedge"


def _sessions(config: dict) -> int:
    hold = config.get("hold") or {}
    return int(hold["sessions"]) if hold.get("mode") == "horizon" and hold.get("sessions") else 1


def _plan_map(conn: sqlite3.Connection, strategy_id: str) -> tuple[dict, dict]:
    """(note -> (jour demandé, motif), règle -> {config, sessions, planned})."""
    notes: dict[str, tuple[str, str | None]] = {}
    rules: dict[str, dict] = {}
    for rule in systematic.list_rules(conn, strategy_id):
        planned = True
        try:
            items = systematic.plan(conn, rule)
        except Exception:  # noqa: BLE001 -- règle retirée dont le run est élagué, ou modèle illisible : repli sur les notes
            planned = False
            try:
                items = systematic.orphan_closes(conn, rule)
            except Exception:  # noqa: BLE001
                items = []
        rules[rule["rule_id"]] = {"config": rule["config"], "sessions": _sessions(rule["config"]), "planned": planned}
        for it in items:
            for note in (it.get("note"), it.get("hedge_note")):
                if note:
                    notes[note] = (it["requested"], it.get("reason"))
    return notes, rules


def _next_day(day: str) -> str:
    return (pd.Timestamp(day) + pd.Timedelta(days=1)).date().isoformat()


def _close_kind(o: dict, orders: list[dict], rule_id: str, note_day: str, sessions: int, open_signal: dict) -> bool:
    """Fermeture d'une règle à l'horizon sans plan : vrai si c'est l'échéance (jour de la note = jour demandé), faux si c'est un signal
    contraire (note = jour du signal, demandé le lendemain). Signal contraire si une ouverture de sens opposé porte le même jour de signal,
    ou si la note précède la première échéance de la position. Sur les fermetures dont le plan se calcule encore (réponse connue), cette
    règle tombe juste 93 % du temps dans les fonds reproductibles et 96 % dans les fonds quant (mesure du 24/12/2026)."""
    flip = any(x["action"] == "open" and x["side"] != o["side"] and (x.get("note") or "").startswith(f"{systematic.NOTE_PREFIX}:{rule_id}:{note_day}:")
               for x in orders)
    if flip:
        return False
    signal = open_signal.get(o["position_id"])
    if signal:
        first = (pd.Timestamp(_next_day(signal)) + pd.offsets.BDay(sessions)).date().isoformat()
        if note_day < first:
            return False
    return True


def _requested(o: dict, orders: list[dict], notes: dict, rules: dict, fixed_open: dict, open_signal: dict,
               stats: collections.Counter) -> tuple[str, int]:
    """(jour demandé, séances de tenue minimales depuis l'ouverture) d'un ordre automatique."""
    note = o["note"]
    parts = note.split(":")
    rule = rules.get(parts[1]) or {"config": {}, "sessions": 1, "planned": False}
    hit = notes.get(note)
    if hit is not None:
        requested, reason = hit
        return requested, rule["sessions"] if reason == "horizon" else 1
    note_day = parts[2] if len(parts) >= 4 and parts[2][:2] == "20" else str(o["ts"])[:10]
    if o["action"] == "open":
        stats["hors plan : ouverture, lendemain du signal"] += 1
        return _next_day(note_day), 1
    hold = rule["config"].get("hold") or {}
    if note.endswith(":close_orphan"):
        k = int(hold["sessions"]) if hold.get("mode") == "horizon" and hold.get("sessions") else 0
        opened = fixed_open.get(o["position_id"]) or systematic._opening_day(orders, o["position_id"]) or str(o["ts"])[:10]
        due = pd.Timestamp(opened) + pd.offsets.BDay(max(k, 1))
        if rule["config"].get("retired_on"):
            due = max(due, pd.Timestamp(_next_day(rule["config"]["retired_on"])) + pd.offsets.BDay(k))
        stats["hors plan : fermeture orpheline, échéance recalculée"] += 1
        return due.date().isoformat(), 1
    if hold.get("mode") != "horizon":
        stats["hors plan : fermeture au signal, lendemain de la note"] += 1
        return _next_day(note_day), 1
    if _close_kind(o, orders, parts[1], note_day, rule["sessions"], open_signal):
        stats["hors plan : fermeture à l'horizon, échéance"] += 1
        return note_day, rule["sessions"]
    stats["hors plan : fermeture à l'horizon, signal contraire"] += 1
    return _next_day(note_day), 1


class _Prices:
    """Barres stockées (jamais de réseau) et change, mis en cache le temps d'un fonds."""

    def __init__(self, conn: sqlite3.Connection, base: str):
        self.conn, self.base = conn, base
        self._bars: dict[str, pd.DataFrame | None] = {}

    def bars(self, symbol: str) -> pd.DataFrame | None:
        if symbol not in self._bars:
            self._bars[symbol] = prices.load_bars(self.conn, symbol)
        return self._bars[symbol]

    def close(self, o: dict, day: str) -> float | None:
        """Clôture de `day`, en titres d'alors : l'historique stocké est ajusté des fractionnements postérieurs (le moteur, lui, ramène
        l'ordre en titres d'aujourd'hui, `engine._split_adjusted`)."""
        df = self.bars(o["symbol"])
        ts = pd.Timestamp(day)
        if df is None or ts not in df.index:
            return None
        close = float(df["close"].loc[ts])
        if o["instrument_kind"] in engine.EQUITY_KINDS and "split" in df.columns:
            for ratio in df.loc[df.index > ts, "split"].tolist():
                if ratio and ratio > 0:
                    close *= float(ratio)
        return close

    def fx(self, currency: str, day: str) -> float | None:
        if currency == self.base:
            return 1.0
        series = prices.fx_series(self.conn, self.base, currency)
        if series is None:
            return None
        series = series[series.index <= pd.Timestamp(day)]
        return float(series.iloc[-1]) if not series.empty else None


def _corrected(conn: sqlite3.Connection, strategy: dict, orders: list[dict], today: dt.date) -> tuple[dict, set[int], collections.Counter]:
    """(ordre -> nouvelles valeurs de `ts`, `price`, `fx_rate` ; ordres retirés ; compteurs)."""
    notes, rules = _plan_map(conn, strategy["strategy_id"])
    px = _Prices(conn, strategy["base_currency"])
    stats: collections.Counter = collections.Counter()
    updates: dict[int, dict] = {}
    removed: set[int] = set()
    removed_positions: set[str] = set()
    fixed_open: dict[str, str] = {}
    new_day: dict[str, str | None] = {}                      # note -> séance retenue (None : retiré)
    prefix = f"{systematic.NOTE_PREFIX}:"
    autos = [o for o in orders if (o.get("note") or "").startswith(prefix) and o["action"] in ("open", "close")]
    open_signal = {o["position_id"]: o["note"].split(":")[2] for o in autos if o["action"] == "open" and len(o["note"].split(":")) >= 4}
    # jambes d'actif d'abord (ouvertures avant fermetures), jambes de couverture ensuite : elles suivent leur jambe d'actif
    for o in sorted(autos, key=lambda o: (o["note"].endswith(_HEDGE), o["action"] != "open", str(o["ts"]), o["order_id"])):
        pid, was = o["position_id"], str(o["ts"])[:10]
        if pid in removed_positions:
            removed.add(o["order_id"])
            stats["retiré : fermeture d'une ouverture retirée"] += 1
            continue
        if o["note"].endswith(_HEDGE) and o["note"][:-len(_HEDGE)] in new_day:
            day = new_day[o["note"][:-len(_HEDGE)]]
            if day is not None and px.close(o, day) is None:      # pas de séance de la couverture ce jour-là : sa propre séance
                day = systematic._settled_session(conn, {"action": o["action"], "symbol": o["symbol"], "position_id": pid, "date": day},
                                                  orders, today, refresh=False)
        else:
            requested, sessions = _requested(o, orders, notes, rules, fixed_open, open_signal, stats)
            if o["action"] == "open":
                req = {"action": "open", "symbol": o["symbol"], "date": requested}
                day = systematic._settled_session(conn, req, orders, today, refresh=False)
            else:
                opened = fixed_open.get(pid) or systematic._opening_day(orders, pid)
                req = {"action": "close", "position_id": pid, "date": requested}
                day = systematic._settled_session(conn, req, orders, today, opened=opened, sessions=sessions, refresh=False)
        new_day[o["note"]] = day
        if day is None:
            stats[f"retiré : {o['action']}, séance pas encore close (le cycle le repassera)"] += 1
            if not rules.get(o["note"].split(":")[1], {}).get("planned", False) and not o["note"].endswith(":close_orphan"):
                stats[f"retiré : {o['action']} d'une règle sans plan (ne reviendra pas)"] += 1
            removed.add(o["order_id"])
            if o["action"] == "open":
                removed_positions.add(pid)
            continue
        price = px.close(o, day)
        if price is None:                                    # série figée ou introuvable : l'ordre reste où il est
            stats[f"inchangé : {o['action']}, pas de cours à la séance"] += 1
            new_day[o["note"]] = was
            if o["action"] == "open":
                fixed_open[pid] = was
            continue
        if o["action"] == "open":
            fixed_open[pid] = day
        if day == was:
            stats[f"inchangé : {o['action']} déjà à la bonne séance"] += 1
            continue
        fx = px.fx(o["currency"], day)
        stats[f"recalé : {o['action']} {'plus tard' if day > was else 'plus tôt'}"] += 1
        updates[o["order_id"]] = {"ts": day, "price": price, "fx_rate": fx if fx is not None else o["fx_rate"]}
    return updates, removed, stats


def _applied(orders: list[dict], updates: dict, removed: set[int]) -> list[dict]:
    out = [{**o, **updates.get(o["order_id"], {})} for o in orders if o["order_id"] not in removed]
    return sorted(out, key=lambda o: (str(o["ts"]), o["order_id"]))


def _simulate(conn: sqlite3.Connection, strategy: dict, orders: list[dict], today: dt.date):
    market, _ = prices.build_market(conn, orders, strategy["base_currency"], opened_on=strategy.get("opened_on"))
    return engine.simulate(strategy, orders, market, end=today)


def _violation_keys(result) -> set[tuple]:
    return {(str(v.get("day"))[:10], v.get("rule"), str(v.get("message", "")).split(" (")[0]) for v in result.violations}


def _without_cash_shortfalls(conn: sqlite3.Connection, strategy: dict, orders: list[dict], baseline: set[tuple], today: dt.date,
                             removed: set[int]) -> int:
    """Retire (dans `removed`) les ouvertures automatiques que le recalage laisse sans de quoi les payer, avec leur fermeture : la plus
    récente ouverture jusqu'au jour de la première violation nouvelle, puis on rejoue. Rend le nombre de positions retirées."""
    dropped = 0
    current = orders
    for _ in range(50):
        new = sorted(_violation_keys(_simulate(conn, strategy, current, today)) - baseline)
        if not new:
            break
        day = new[0][0]
        opens = [o for o in current if o["action"] == "open" and str(o["ts"])[:10] <= day
                 and (o.get("note") or "").startswith(f"{systematic.NOTE_PREFIX}:")]
        if not opens:
            break
        victim = max(opens, key=lambda o: (str(o["ts"])[:10], o["order_id"]))
        removed.update(o["order_id"] for o in current if o["position_id"] == victim["position_id"])
        current = [o for o in current if o["position_id"] != victim["position_id"]]
        dropped += 1
    return dropped


def _measure(strategy: dict, result) -> dict:
    k = kpis.compute(strategy, result)
    same = sum(1 for p in result.positions if p.get("status") not in (None, "open") and p.get("opened_on") == p.get("closed_on"))
    return {"pnl": k["nav"] - k["capital"], "violations": len(result.violations), "same_session": same}


def preview(conn: sqlite3.Connection, strategy_id: str, today: dt.date) -> dict:
    """Ce que le recalage changerait dans un fonds, sans rien écrire."""
    strategy = store.get_strategy(conn, strategy_id)
    if strategy is None:
        raise store.FundError("stratégie introuvable")
    orders = store.list_orders(conn, strategy_id)
    updates, removed, stats = _corrected(conn, strategy, orders, today)
    before = _simulate(conn, strategy, orders, today)
    after_orders = _applied(orders, updates, removed)
    dropped = _without_cash_shortfalls(conn, strategy, after_orders, _violation_keys(before), today, removed)
    if dropped:
        stats["retiré : position sans liquidités après recalage"] += dropped
    for order_id in removed:
        updates.pop(order_id, None)
    after = _simulate(conn, strategy, _applied(orders, updates, removed), today)
    return {"strategy_id": strategy_id, "name": strategy["name"], "category": strategy.get("category"),
            "updates": updates, "deletions": sorted(removed), "stats": dict(stats),
            "before": _measure(strategy, before), "after": _measure(strategy, after)}


def resettle(conn: sqlite3.Connection, strategy_id: str, today: dt.date, *, apply: bool = False,
             backup_dir: str | Path | None = None, lock_timeout_s: float = autopilot.CYCLE_LOCK_TIMEOUT_S) -> dict:
    """Aperçu (`apply=False`) ou recalage d'un fonds. À l'écriture : refusé si ce PC ne pilote pas les fonds ; sous le verrou du cycle,
    l'aperçu est recalculé, le fonds sauvegardé en JSON (`backup`), puis ordres recalés et retirés en une transaction."""
    if not apply:
        return {**preview(conn, strategy_id, today), "applied": False}
    if not settings_mod.fund_pilot():
        raise store.FundError("ce PC ne pilote pas les fonds (ADR 0048) : recaler sur le PC qui les pilote")
    with autopilot._RUN_LOCK, autopilot._cycle_lock(conn, lock_timeout_s):
        out = preview(conn, strategy_id, today)
        out["applied"] = False
        if out["updates"] or out["deletions"]:
            out["backup"] = share._backup(conn, strategy_id, backup_dir or paths.backups_dir(), "recalage")
            store.rewrite_orders(conn, strategy_id, out["updates"], out["deletions"])
            out["applied"] = True
    return out
