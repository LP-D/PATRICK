"""IM15 : un fonds de test qui suit, séance après séance, une étude validée du laboratoire de stratégies.

Le fonds recopie la description de l'étude à sa création (la supprimer du laboratoire ne change rien) et part de zéro ce jour-là : aucun ordre
n'est antidaté. À chaque cycle, la règle est rejouée par le moteur du laboratoire jusqu'à la dernière séance complète, et les séances pas encore
traitées deviennent des ordres du fonds, avec ses cours, son change et ses frais. Une séance traitée ne l'est jamais deux fois : `last_session`
avance seulement quand tous ses ordres ont été tentés, et chaque ordre porte une note unique `study:<séance>:<symbole>:<action>`.

Seule une étude au verdict « robuste » est acceptée, si elle peut se suivre telle quelle : cours en ligne (pas de fichier importé), pas de paire
synthétique, au moins une séance entre le signal et l'ordre, pas d'emprunt. Écarts assumés avec l'étude : titres entiers, exécution à la clôture,
CFD pour les ventes à découvert et ce qui ne s'achète pas au comptant, change en euros.
"""
from __future__ import annotations

import datetime as dt
import logging
import sqlite3

import numpy as np
import pandas as pd

from patrick.fund import autopilot, engine, instruments, prices, service, store
from patrick.strategylab import (
    backtest,
    data,
    events,
    indicators,
    jobs,
    rules,
    templates,
)
from patrick.strategylab import service as lab

logger = logging.getLogger(__name__)

NOTE_PREFIX = "study"
STALE_DAYS = 10                   # cours arrêtés depuis plus longtemps : titre radié, le moteur ferme sa position
KEEP_REFUSED = 20
MIN_CAPITAL = 1000.0
LAB_ERRORS = (lab.StudyError, data.DataError, events.EventsError, backtest.BacktestError, rules.RuleError, indicators.IndicatorError,
              templates.TemplateError)


# ------------------------------------------------------------------ création

def obstacles(run: dict) -> list[str]:
    """Pourquoi cette étude ne peut pas être suivie (vide : elle le peut)."""
    spec, out = run["spec"], []
    if (run.get("verdict") or {}).get("state") != "robust":
        out.append("seule une étude au verdict « robuste » peut être suivie")
    if any(u.get("source") == "fichier" for u in run.get("universe") or []) or not spec.get("allow_yahoo", True):
        out.append("ses cours viennent d'un fichier importé : ils ne se mettent pas à jour")
    rule = run.get("strategy") or {}
    if rule.get("pair"):
        out.append("une paire est étudiée comme un seul ratio, qui ne s'achète pas")
    if rule.get("events") and (spec.get("events") or {}).get("source") == "file":
        out.append("ses événements viennent d'un fichier importé")
    if int((spec.get("execution") or {}).get("lag", 1)) < 1:
        out.append("elle exécute le jour même du signal, ce qui est impossible en vrai")
    if float((rule.get("sizing") or {}).get("leverage") or 1.0) > 1.0:
        out.append("elle emprunte pour investir plus que son capital")
    return out


def candidates() -> list[dict]:
    """Études robustes de l'historique, pour la liste de /fonds (les autres conditions sont vérifiées à la création)."""
    return [{k: r.get(k) for k in ("id", "name", "start", "end", "n_symbols")} for r in jobs.list_runs() if r.get("verdict") == "robust"]


def create(conn: sqlite3.Connection, run_id, capital, today: dt.date | None = None) -> str:
    """Crée le fonds de test qui suit l'étude `run_id` ; `FundError` si elle ne peut pas l'être ou l'est déjà."""
    today = service._today(today)
    run = jobs.load_run(str(run_id or ""))
    if run is None:
        raise store.FundError("étude introuvable")
    why = obstacles(run)
    if why:
        raise store.FundError("étude impossible à suivre : " + " ; ".join(why))
    amount = store.finite_number(capital, "capital")
    if amount < MIN_CAPITAL:
        raise store.FundError(f"capital trop petit : {MIN_CAPITAL:g} € au moins")
    for strategy in store.list_strategies(conn):
        known = store.get_study(conn, strategy["strategy_id"])
        if known and known["enabled"] and known["run_id"] == run_id:
            raise store.FundError(f"cette étude est déjà suivie par « {strategy['name']} »")
    strategy_id = store.create_strategy(conn, f"Étude · {run['spec']['name']}", "CTO", amount, today.isoformat(), category="lab")
    store.set_study(conn, strategy_id, {"run_id": run_id, "name": run["spec"]["name"], "spec": run["spec"], "enabled": True,
                                        "since": today.isoformat(), "last_session": None, "last_run": None, "error": None, "refused": []})
    return strategy_id


def stop(conn: sqlite3.Connection, strategy_id: str) -> None:
    """Arrête le suivi. Les ordres passés et les positions ouvertes restent : à fermer à la main."""
    study = store.get_study(conn, strategy_id)
    if study is None:
        raise store.FundError("ce fonds ne suit aucune étude")
    store.set_study(conn, strategy_id, {**study, "enabled": False})


# ------------------------------------------------------------------ ce que dit l'étude

def _targets(spec: dict, today: dt.date, after: str, fetch=None) -> list[dict]:
    """Séances postérieures à `after` : `[{day, weights, all, moved}]`. `weights` : part visée du capital par titre ; `all` : jour de
    rééquilibrage (tous les titres s'ajustent), sinon seuls les titres de `moved` changent de sens."""
    s = lab.normalise({**spec, "end": (today - dt.timedelta(days=1)).isoformat()})          # le cours du jour bouge encore
    s["execution"] = {**s["execution"], "at": "close"}
    strat, readable = lab.compile_strategy(s)
    book = data.PriceBook(allow_yahoo=True, **({"fetch": fetch} if fetch else {}))
    aux = lab.aux_symbols(strat, s["benchmark"])
    last_bar: dict[str, pd.Timestamp] = {}
    frames = {}
    for sym in dict.fromkeys(s["symbols"] + aux):
        df = book.get(sym)
        df = df[df.index < pd.Timestamp(today)] if df is not None else None
        if df is None or df.empty:
            raise store.FundError(f"{sym} : cours indisponibles, nouvel essai au prochain cycle")
        frames[sym], last_bar[sym] = df, df.index[-1]
    # Tous les titres doivent être cotés jusqu'à la même séance : le moteur solde un titre dont les cours s'arrêtent avant les autres, ce qui
    # vendrait à tort un titre dont la place était fermée hier.
    limit = pd.Timestamp(today) - pd.Timedelta(days=STALE_DAYS)
    dead_aux = [a for a in aux if last_bar[a] < limit and a not in s["symbols"]]
    if dead_aux or all(last_bar[a] < limit for a in s["symbols"]):
        raise store.FundError(f"{', '.join(dead_aux or s['symbols'])} : cours arrêtés, l'étude ne peut plus se calculer")
    end = min(d for d in last_bar.values() if d >= limit)
    if end.date().isoformat() <= after:
        return []
    s["end"] = end.date().isoformat()
    m, _missing, _notes = data.build_market(s["symbols"], aux, data.PriceBook(frames, allow_yahoo=False), end=end,
                                            benchmark=None if s["benchmark"].startswith("__") else s["benchmark"])
    if readable["events"]:
        data.attach_events(m, s["events"]["source"], m.traded, None, s["events"]["dates"], s["events"]["quarters"])
    s["start"] = max(s["start"], min(m.close[c].first_valid_index() for c in m.traded).date().isoformat())
    res = lab.run_once(m, s, strat, lab.costs_of(s))
    held = np.sign(res.weights.where(res.weights.abs() > 1e-9, 0.0))
    turned = held.ne(held.shift(1).fillna(0.0))
    # le moteur mesure les poids après frais ; la part visée se rapporte à la valeur d'avant
    asked = res.weights.mul(res.daily["equity"] / (res.daily["equity"] + res.daily["costs"]), axis=0)
    rebalance = backtest._calendar_mask(m.index, strat.rebalance)[m.index.get_indexer(res.daily.index)]
    return [{"day": day.date().isoformat(), "weights": {c: float(v) for c, v in asked.loc[day].items()}, "all": bool(rebalance[i]),
             "moved": [c for c in turned.columns if turned.at[day, c]]}
            for i, day in enumerate(res.daily.index) if day.date().isoformat() > after]


# ------------------------------------------------------------------ des poids aux ordres

def _unit_price(conn: sqlite3.Connection, symbol: str, session: str, today: dt.date, base: str) -> float | None:
    """Prix d'un titre en monnaie du fonds à la première cotation à partir de `session` ; `None` si le fonds ne l'a pas encore."""
    bars = prices.ensure_bars(conn, symbol)
    if bars.df is None or bars.df.empty or not bars.currency:
        return None
    known = bars.df[(bars.df.index >= pd.Timestamp(session)) & (bars.df.index < pd.Timestamp(today))]
    if known.empty:
        return None
    if bars.currency == base:
        return float(known["close"].iloc[0])
    fx = prices.fx_series(conn, base, bars.currency)
    fx = fx[fx.index <= known.index[0]] if fx is not None else None
    return float(known["close"].iloc[0]) * float(fx.iloc[-1]) if fx is not None and not fx.empty else None


def _kind(symbol: str, side: str) -> str:
    return "equity" if side == "long" and instruments.classify_cfd_underlying(symbol) == "equity" else "cfd"


def _session(conn: sqlite3.Connection, strategy: dict, target: dict, first: bool, today: dt.date) -> tuple[int, list[dict]] | None:
    """Passe les ordres d'une séance ; `(ordres passés, refus)`, ou `None` si un cours manque encore (rien n'est écrit)."""
    sid, session = strategy["strategy_id"], target["day"]
    prefix = f"{NOTE_PREFIX}:"

    def state() -> tuple[float, dict[str, dict], set[str]]:
        snap = service.strategy_snapshot(conn, strategy, dt.date.fromisoformat(session), n_choices=1)
        notes = {o["note"] for o in store.list_orders(conn, sid) if (o.get("note") or "").startswith(prefix)}
        mine = {o["position_id"] for o in store.list_orders(conn, sid) if (o.get("note") or "").startswith(prefix)}
        return float(snap["kpis"]["nav"]), {p["symbol"]: p for p in snap["positions"] if p["status"] == "open" and p["position_id"] in mine}, notes

    nav, held, done = state()

    def side_of(c: str) -> str | None:
        w = target["weights"][c]
        return "long" if w > 0 else "short" if w < 0 else None

    # une position qui n'a plus le bon sens se ferme même hors de son jour (fermeture refusée la veille, par exemple)
    touched = [c for c in target["weights"] if (c in held and held[c]["side"] != side_of(c))
               or ((first or target["all"] or c in target["moved"]) and (target["weights"][c] or c in held))]
    unit = {c: _unit_price(conn, c, session, today, strategy["base_currency"]) for c in touched}
    if any(v is None for v in unit.values()):
        return None
    placed, refused, closed = 0, [], set()

    def order(name: str, action: str, **fields) -> bool:
        nonlocal placed
        note = f"{prefix}{session}:{name}:{action}"
        if note in done:                       # cycle interrompu après cet ordre : il ne se refait pas
            return True
        try:
            service.place_order(conn, {"strategy_id": sid, "action": action, "date": session, "note": note, **fields}, today)
            placed += 1
            return True
        except (service.FundRuleError, store.FundError) as exc:
            reasons = list(exc.blocking) if isinstance(exc, service.FundRuleError) else [str(exc)]
            refused.append({"session": session, "symbol": name, "action": action, "reasons": reasons})
            return False

    # d'abord ce qui libère de l'argent, puis les achats, sur la valeur du fonds après ces ventes
    for c in touched:
        pos, w = held.get(c), target["weights"][c]
        if pos is None:
            continue
        if side_of(c) != pos["side"]:
            if order(c, "close", position_id=pos["position_id"]):
                closed.add(c)
            continue
        extra = pos["quantity"] - abs(w) * nav / unit[c]
        extra = round(extra, 6) if pos["kind"] == "cfd" else float(round(extra))
        if extra > 0:
            order(c, "reduce", position_id=pos["position_id"], quantity=extra)
    if placed:
        nav, held, done = state()
    for c in touched:
        pos, w = None if c in closed else held.get(c), abs(target["weights"][c])     # place fermée ce jour-là : la vente est datée du lendemain
        if not w or (pos is not None and pos["side"] != side_of(c)):        # rien à acheter, ou fermeture refusée
            continue
        kind = pos["kind"] if pos else _kind(c, side_of(c))
        missing = w * nav - (pos["quantity"] * unit[c] if pos else 0.0)
        if pos is not None and missing < (unit[c] if kind in engine.EQUITY_KINDS else 0.01 * unit[c]):
            continue
        size = {"amount": missing} if kind in engine.EQUITY_KINDS else {"quantity": round(missing / unit[c], 6)}
        if pos is not None:
            order(c, "increase", position_id=pos["position_id"], **size)
        else:
            order(c, "open", instrument_kind=kind, symbol=c, side=side_of(c), **size)
    return placed, refused


# ------------------------------------------------------------------ cycle

def run(conn: sqlite3.Connection, strategy_id: str, today: dt.date | None = None, fetch=None) -> dict:
    """Traite les séances complètes pas encore suivies : `{sessions, placed, refused, waiting}`."""
    today = service._today(today)
    strategy = store.get_strategy(conn, strategy_id)
    with autopilot._RUN_LOCK, autopilot._cycle_lock(conn, autopilot.CYCLE_LOCK_TIMEOUT_S):
        study = store.get_study(conn, strategy_id) if strategy else None
        if not study or not study["enabled"]:
            raise store.FundError("ce fonds ne suit aucune étude")
        eve = (dt.date.fromisoformat(study["since"]) - dt.timedelta(days=1)).isoformat()
        report: dict = {"sessions": 0, "placed": 0, "refused": [], "waiting": None}
        stamp = dt.datetime.now(dt.UTC).isoformat(timespec="seconds")
        try:
            for target in _targets(study["spec"], today, study["last_session"] or eve, fetch):
                done = _session(conn, strategy, target, study["last_session"] is None, today)
                if done is None:
                    report["waiting"] = target["day"]
                    break
                report["sessions"] += 1
                report["placed"] += done[0]
                report["refused"] += done[1]
                study = {**study, "last_session": target["day"], "refused": (study["refused"] + done[1])[-KEEP_REFUSED:]}
                store.set_study(conn, strategy_id, study)
        except (store.FundError, *LAB_ERRORS) as exc:
            store.set_study(conn, strategy_id, {**study, "last_run": stamp, "error": str(exc)})
            raise store.FundError(str(exc)) from exc
        store.set_study(conn, strategy_id, {**study, "last_run": stamp, "error": None})
    return report


def run_all(conn: sqlite3.Connection, today: dt.date | None = None) -> list[dict]:
    """Un cycle par fonds actif qui suit une étude ; une erreur n'arrête pas les autres."""
    out = []
    for strategy in store.list_strategies(conn):
        sid = strategy["strategy_id"]
        try:
            study = store.get_study(conn, sid)
            if study and study["enabled"]:
                out.append({"strategy_id": sid, **run(conn, sid, today)})
        except Exception as exc:                                    # isoler un fonds des autres
            logger.exception("suivi d'étude en échec pour %s", sid)
            out.append({"strategy_id": sid, "error": str(exc), "placed": 0})
    return out
