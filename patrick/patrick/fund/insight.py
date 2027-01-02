"""Fonds : lecture de ce qu'une stratégie a fait, au-delà de sa valeur.

- `attribution` : le P&L par modèle (règle), par classe d'actifs et par sens ;
- `random_shares` : les mêmes ordres au comptant (PEA, CTO) sur des titres tirés au hasard, pour savoir ce que le choix des titres a apporté ;
- `witnesses` : les mêmes ordres rejoués « toujours acheteur » et « à pile ou face » (mêmes dates, mêmes tailles), pour savoir ce que le
  choix du sens par les modèles a apporté ;
- `fees_by_symbol` : ce que les frais et le financement ont pris au gain de chaque titre ;
- `log_replacement` / `replacements` : le journal des modèles remplacés (leurs ordres sont supprimés, `systematic.purge_rule`).

Lecture seule, sauf `log_replacement` (une ligne de journal).
"""
from __future__ import annotations

import datetime as dt
import logging
import random
import sqlite3

import numpy as np
import pandas as pd

from patrick.data.session_calendar import classify_asset_class
from patrick.fund import engine, kpis, prices, service, store, systematic

logger = logging.getLogger(__name__)

MANUAL = "manual"
COIN_SEEDS = 8               # tirages du témoin « pile ou face » (leur moyenne)
SHARE_SEEDS = 40             # tirages du témoin « titres au hasard » : assez pour situer le fonds parmi eux
MIN_POOL = 10                # titres du même marché déjà cotés en base : en dessous, tirer au hasard redonnerait presque les mêmes


def _rule_of(note: str | None) -> str | None:
    """Identifiant de la règle qui a généré l'ordre (`auto:<règle>:<date>:<action>`), ou `None` pour un ordre saisi à la main."""
    parts = (note or "").split(":")
    return parts[1] if len(parts) >= 4 and parts[0] == systematic.NOTE_PREFIX else None


def _position_rules(orders: list[dict]) -> dict[str, str]:
    out: dict[str, str] = {}
    for order in orders:
        rule_id = _rule_of(order.get("note"))
        if rule_id and order["position_id"] not in out:
            out[order["position_id"]] = rule_id
    return out


def _bucket(acc: dict, key, label: str, position: dict) -> None:
    row = acc.setdefault(key, {"key": key, "label": label, "pnl": 0.0, "n": 0, "n_open": 0})
    row["pnl"] += float(position["pnl"] or 0.0)
    row["n"] += 1
    row["n_open"] += int(position["status"] == "open")


def attribution(conn: sqlite3.Connection, strategy_id: str, snapshot: dict) -> dict:
    """`{"by_rule", "by_class", "by_side"}` : listes `{key, label, pnl, n, n_open}` triées par P&L décroissant. `snapshot` : celui de
    `service.strategy_snapshot` (positions et ordres déjà calculés). Une position dont la règle a été supprimée garde son identifiant."""
    rules = {r["rule_id"]: r for r in systematic.list_rules(conn, strategy_id)}
    owner = _position_rules(snapshot["orders"])
    by_rule: dict = {}
    by_class: dict = {}
    by_side: dict = {}
    for position in snapshot["positions"]:
        rule_id = owner.get(position["position_id"])
        if rule_id is None:
            _bucket(by_rule, MANUAL, MANUAL, position)
        else:
            _bucket(by_rule, rule_id, rules[rule_id]["name"] if rule_id in rules else rule_id, position)
        asset_class = classify_asset_class(position["symbol"] or "")
        _bucket(by_class, asset_class, asset_class, position)
        _bucket(by_side, position["side"], position["side"], position)

    def ranked(acc: dict) -> list[dict]:
        return sorted(acc.values(), key=lambda r: -r["pnl"])
    return {"by_rule": ranked(by_rule), "by_class": ranked(by_class), "by_side": ranked(by_side)}


def _with_sides(orders: list[dict], side_of: dict[str, str]) -> list[dict]:
    """Les mêmes ordres, chaque position prenant le sens `side_of[position]`. Une position retournée perd son stop et son objectif
    (posés pour l'autre sens, ils se déclencheraient à l'envers)."""
    out = []
    for order in orders:
        side = side_of.get(order["position_id"], order["side"])
        if side == order["side"]:
            out.append(order)
        else:
            spec = {k: v for k, v in (order.get("spec") or {}).items() if k not in ("stop", "target")}
            out.append({**order, "side": side, "spec": spec})
    return out


def witnesses(conn: sqlite3.Connection, strategy: dict, snapshot: dict, today: dt.date | None = None) -> dict | None:
    """Ce qu'auraient donné les mêmes ordres sans le choix du sens par les modèles : `{"nav", "always_long", "coin_flip", "n_positions"}`
    (valeurs de la stratégie). Seules les positions négociables dans les deux sens (CFD, futures) changent de sens ; une action au
    comptant reste acheteuse. `None` quand la stratégie n'a aucune position qui puisse changer de sens."""
    today = service._today(today)
    orders = snapshot["orders"]
    flippable = sorted({o["position_id"] for o in orders if o.get("instrument_kind") in engine.DERIV_KINDS and o.get("side")})
    if not flippable:
        return None
    market, _ = prices.build_market(conn, orders, strategy["base_currency"], opened_on=strategy.get("opened_on"))

    def nav(side_of: dict[str, str]) -> float:
        daily = engine.simulate(strategy, _with_sides(orders, side_of), market, end=today).daily
        return float(daily["nav"].iloc[-1]) if len(daily) else float(strategy["initial_capital"])

    always_long = nav(dict.fromkeys(flippable, "long"))
    coins = []
    for seed in range(COIN_SEEDS):
        rng = random.Random(seed)                         # tirage reproductible : la page affiche le même chiffre d'un chargement à l'autre
        coins.append(nav({pid: rng.choice(("long", "short")) for pid in flippable}))
    return {"nav": snapshot["kpis"]["nav"], "always_long": always_long, "coin_flip": sum(coins) / len(coins),
            "n_positions": len(flippable), "n_seeds": COIN_SEEDS}


def _share_pool(conn: sqlite3.Connection, since: str, until: str) -> dict[tuple[str, str], list[str]]:
    """Titres tirables, `{(classe d'actifs, devise): [symboles]}` : ceux dont les cours sont déjà en base de `since` à `until`. Aucun téléchargement."""
    pool: dict[tuple[str, str], list[str]] = {}
    for symbol, currency in conn.execute(
            "SELECT m.symbol, m.currency FROM fund_price_meta m WHERE m.currency IS NOT NULL "
            "AND (SELECT MIN(day) FROM fund_price p WHERE p.symbol = m.symbol) <= ? "
            "AND (SELECT MAX(day) FROM fund_price p WHERE p.symbol = m.symbol) >= ? ORDER BY m.symbol", (since, until)):
        asset_class = classify_asset_class(symbol)
        if asset_class.startswith("equities") and not symbol.startswith("^"):
            pool.setdefault((asset_class, currency), []).append(symbol)
    return pool


def _on_other_share(orders: list[dict], symbol_of: dict[str, str], market: engine.MarketData) -> list[dict]:
    """Les mêmes ordres, chaque position prenant le titre `symbol_of[position]` : même jour, même montant, au cours de clôture ; une vente
    partielle garde sa part de la position. Prix et quantités restent en titres du jour de l'ordre (le moteur applique les fractionnements)."""
    held: dict[str, tuple[float, float]] = {}                 # position -> (titres d'origine, titres du témoin), fractionnements compris
    out = []
    for order in orders:
        symbol = symbol_of.get(order["position_id"])
        if symbol is None or order["action"] == "modify":
            out.append(order)
            continue
        day = pd.Timestamp(order["ts"])
        mine, other = market.split_factor_after(order["symbol"], day), market.split_factor_after(symbol, day)
        price = float(market.close_at(symbol, day)) * other
        real, shadow = held.get(order["position_id"], (0.0, 0.0))
        quantity = float(order["quantity"] or 0.0)
        if order["action"] in ("open", "increase"):
            swapped = quantity * float(order["price"]) / price
            held[order["position_id"]] = (real + quantity * mine, shadow + swapped * other)
        else:
            part = quantity * mine / real if order["action"] == "reduce" and real > 0 else 1.0
            swapped = shadow * part / other
            held[order["position_id"]] = (real * (1 - part), shadow * (1 - part))
        out.append({**order, "symbol": symbol, "price": price, "quantity": swapped})
    return out


def random_shares(conn: sqlite3.Connection, strategy: dict, snapshot: dict, today: dt.date | None = None) -> dict | None:
    """Ce qu'auraient donné les mêmes ordres au comptant sur des titres tirés au hasard du même marché et de la même devise : `{"nav", "mean",
    "lo", "hi", "beaten", "n_positions", "n_kept", "n_pool", "n_seeds", "strip"}`. `beaten` : part des tirages que la stratégie dépasse. `n_kept` :
    positions sans assez de titres comparables en base, gardées telles quelles. `None` si aucune position ne peut changer de titre."""
    today = service._today(today)
    orders = snapshot["orders"]
    opened = {o["position_id"]: o for o in orders if o["action"] == "open" and o["instrument_kind"] in engine.EQUITY_KINDS}
    if not opened:
        return None
    first = min(o["ts"] for o in opened.values())
    pool = _share_pool(conn, first, (today - dt.timedelta(days=7)).isoformat())
    choices = {pid: pool.get((classify_asset_class(o["symbol"]), o["currency"]), []) for pid, o in opened.items()}
    choices = {pid: names for pid, names in choices.items() if len(names) >= MIN_POOL}
    if not choices:
        return None
    draws = []
    for seed in range(SHARE_SEEDS):
        rng = random.Random(seed)
        draws.append({pid: rng.choice(names) for pid, names in sorted(choices.items())})
    market, _ = prices.build_market(conn, orders, strategy["base_currency"], opened_on=strategy.get("opened_on"))
    drawn = {s for draw in draws for s in draw.values()} - market.bars.keys()
    market.bars |= prices.load_many(conn, sorted(drawn), prices.history_start(orders, strategy.get("opened_on")))
    navs = []
    for draw in draws:
        daily = engine.simulate(strategy, _on_other_share(orders, draw, market), market, end=today).daily
        navs.append(float(daily["nav"].iloc[-1]) if len(daily) else float(strategy["initial_capital"]))
    nav = float(snapshot["kpis"]["nav"])
    return {"nav": nav, "mean": sum(navs) / len(navs), "lo": min(navs), "hi": max(navs), "beaten": sum(v < nav for v in navs) / len(navs),
            "n_positions": len(choices), "n_kept": len(opened) - len(choices), "n_pool": len({s for names in choices.values() for s in names}),
            "n_seeds": SHARE_SEEDS, "strip": draws_strip(navs, nav, float(strategy["initial_capital"]))}


def draws_strip(navs: list[float], nav: float, capital: float) -> dict:
    """VF19 : position (0 à 100) de chaque tirage, du fonds et du capital de départ sur un même axe, et les bornes où tombent 8 tirages sur 10."""
    points = [*navs, nav, capital]
    low, span = min(points), (max(points) - min(points)) or 1.0

    def at(v: float) -> float:
        return round(100 * (v - low) / span, 2)
    p10, p90 = (float(x) for x in np.quantile(navs, [0.1, 0.9]))
    return {"draws": [at(v) for v in sorted(navs)], "nav": at(nav), "capital": at(capital), "p10": p10, "p90": p90, "x10": at(p10), "x90": at(p90)}


def order_notional(order: dict) -> float | None:
    """Montant négocié par un ordre, en devise de base ; `None` pour une simple modification ou un prix inconnu."""
    if order["action"] == "modify" or not order.get("price") or not order.get("quantity"):
        return None
    multiplier = float((order.get("spec") or {}).get("multiplier", 1.0)) if order["instrument_kind"] == "future" else 1.0
    return abs(float(order["quantity"]) * float(order["price"]) * float(order["fx_rate"]) * multiplier)


def fees_by_symbol(snapshot: dict) -> list[dict]:
    """VF20 : frais de chaque titre, du plus coûteux au moins coûteux : `{symbol, kind, n_orders, traded, fees, financing, gross, pnl, rate, eaten}`.
    `gross` : gain avant frais et financement ; `rate` : frais / montant négocié ; `eaten` : part du gain brut que les coûts ont prise (`None` sans
    gain brut : il n'y avait rien à manger). Les frais sont ceux du fonds (positions), pas une nouvelle estimation."""
    rows: dict[str, dict] = {}
    for p in snapshot["positions"]:
        row = rows.setdefault(p["symbol"], {"symbol": p["symbol"], "kind": p["kind"], "n_orders": 0, "traded": 0.0, "fees": 0.0, "financing": 0.0, "pnl": 0.0})
        for key in ("fees", "financing", "pnl"):
            row[key] += float(p[key] or 0.0)
    for o in snapshot["orders"]:
        amount = order_notional(o)
        if amount is not None and o["symbol"] in rows:
            rows[o["symbol"]]["n_orders"] += 1
            rows[o["symbol"]]["traded"] += amount
    for row in rows.values():
        costs = row["fees"] + row["financing"]
        row["gross"] = row["pnl"] + costs
        row["rate"] = row["fees"] / row["traded"] if row["traded"] > 0 else None
        row["eaten"] = costs / row["gross"] if row["gross"] > 0 else None
    return sorted(rows.values(), key=lambda r: -(r["fees"] + r["financing"]))


def capacity(conn: sqlite3.Connection, strategy: dict, snapshot: dict) -> dict | None:
    """QT2 : `kpis.capacity` sur les ordres du panneau."""
    if not snapshot["orders"]:
        return None
    market, _ = prices.build_market(conn, snapshot["orders"], strategy["base_currency"], opened_on=strategy.get("opened_on"))
    return kpis.capacity(strategy, snapshot["orders"], market, snapshot["kpis"]["pnl"])


def order_results(snapshot: dict) -> dict[str, dict]:
    """AF4 : `{position: {"pnl", "result"}}`, `result` valant `open` (position encore ouverte), `gain` ou `loss`."""
    return {p["position_id"]: {"pnl": p["pnl"], "result": "open" if p["status"] == "open" else "gain" if p["pnl"] > 0 else "loss"}
            for p in snapshot["positions"]}


def order_marks(orders: list[dict]) -> list[dict]:
    """AF3 : achats et ventes par jour, pour la courbe de valeur. Vendre à découvert est une vente, racheter un achat."""
    days: dict[str, dict] = {}
    for o in orders:
        if o["action"] == "modify":
            continue
        buys = (o["side"] == "long") == (o["action"] in ("open", "increase"))
        day = days.setdefault(o["ts"], {"t": o["ts"], "buy": 0, "sell": 0})
        day["buy" if buys else "sell"] += 1
    return [days[t] for t in sorted(days)]


def rule_pnl(conn: sqlite3.Connection, strategy_id: str, rule_id: str, today: dt.date | None = None) -> float | None:
    """P&L (réalisé + latent, net de frais) des positions d'une règle, ou `None` si la stratégie ne se valorise pas."""
    strategy = store.get_strategy(conn, strategy_id)
    if strategy is None:
        return None
    try:
        snapshot = service.strategy_snapshot(conn, strategy, today)
    except Exception as exc:  # noqa: BLE001 -- cotations indisponibles : le journal note le remplacement sans montant
        logger.info("cotations indisponibles : le journal note le remplacement sans montant : %s: %s", type(exc).__name__, exc)
        return None
    owner = _position_rules(snapshot["orders"])
    return sum(float(p["pnl"] or 0.0) for p in snapshot["positions"] if owner.get(p["position_id"]) == rule_id)


def current_drawdown(conn: sqlite3.Connection, strategy: dict, today: dt.date | None = None) -> float | None:
    """Repli actuel de la valeur de la stratégie sous son plus haut (0,10 = 10 % sous le sommet), ou `None` sans historique."""
    today = service._today(today)
    orders = store.list_orders(conn, strategy["strategy_id"])
    if not orders:
        return None
    market, _ = prices.build_market(conn, orders, strategy["base_currency"], opened_on=strategy.get("opened_on"))
    nav = engine.simulate(strategy, orders, market, end=today).daily["nav"]
    if nav.empty:
        return None
    peak = max(float(nav.max()), float(strategy["initial_capital"]))
    return max(0.0, 1.0 - float(nav.iloc[-1]) / peak) if peak > 0 else None


def log_replacement(conn: sqlite3.Connection, rule: dict, new_trial_id: int | None, n_orders: int, pnl_removed: float | None) -> bool:
    """Une ligne de journal pour le remplacement du modèle de `rule` (déjà supprimée avec ses ordres) ; `new_trial_id=None` : règle
    supprimée sans successeur (cible devenue une série inexploitable, `autopilot.purge_dead_target_rules`). Jamais bloquant : une base pas
    encore migrée (worker démarré avant la mise à jour) laisse le remplacement se faire sans trace."""
    cfg = rule["config"]
    cell = conn.execute("SELECT run.target, run.horizon FROM trial JOIN run ON run.run_id = trial.run_id WHERE trial.trial_id = ?",
                        (cfg.get("trial_id"),)).fetchone()
    target, horizon = cell if cell else ((cfg.get("managed") or {}).get("target"), (cfg.get("managed") or {}).get("horizon"))
    try:
        with conn:
            conn.execute("INSERT INTO fund_replacement (strategy_id, rule_name, target, horizon, old_trial_id, new_trial_id, n_orders, pnl_removed) "
                         "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                         (rule["strategy_id"], rule["name"], target, horizon, cfg.get("trial_id"), new_trial_id, n_orders, pnl_removed))
        return True
    except sqlite3.Error:
        return False


def replacement_totals(conn: sqlite3.Connection, strategy_id: str) -> dict:
    """`{n, orders, pnl, n_valued}` sur TOUT le journal (pas seulement les lignes affichées) : ce que les remplacements ont retiré du fonds.
    Le P&L affiché d'un fonds ne contient plus celui des modèles remplacés (décision du 13/11) : ce total dit de combien il en diffère
    (sur la vraie base au 27/11 : 491 remplacements, −768 421 € retirés, le P&L affiché en est embelli d'autant). `pnl` : None si aucune
    ligne n'a de montant."""
    try:
        n, orders, pnl, valued = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(n_orders), 0), SUM(pnl_removed), COUNT(pnl_removed) FROM fund_replacement WHERE strategy_id = ?",
            (strategy_id,)).fetchone()
    except sqlite3.Error:
        return {"n": 0, "orders": 0, "pnl": None, "n_valued": 0}
    return {"n": int(n), "orders": int(orders), "pnl": None if pnl is None else float(pnl), "n_valued": int(valued)}


def replacements(conn: sqlite3.Connection, strategy_id: str, limit: int = 50) -> list[dict]:
    """Les remplacements de modèle d'une stratégie, le plus récent d'abord."""
    try:
        rows = conn.execute(
            "SELECT rule_name, target, horizon, old_trial_id, new_trial_id, n_orders, pnl_removed, replaced_at FROM fund_replacement "
            "WHERE strategy_id = ? ORDER BY replaced_at DESC, replacement_id DESC LIMIT ?", (strategy_id, limit)).fetchall()
    except sqlite3.Error:
        return []
    keys = ("rule_name", "target", "horizon", "old_trial_id", "new_trial_id", "n_orders", "pnl_removed", "replaced_at")
    return [dict(zip(keys, row, strict=False)) for row in rows]
