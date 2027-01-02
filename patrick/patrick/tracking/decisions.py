"""Journal des décisions humaines (migrations 0077 et 0079) : ce que l'utilisateur a décidé face à un signal, figé avant l'issue puis comparé au modèle.

Une décision = une cible, un horizon en séances, un sens (`up`, `down`, ou `none` : signal laissé de côté), la probabilité que l'utilisateur se
donne d'avoir raison, et sa raison. Le signal du champion au même moment est recopié avec elle. Une ligne ne se modifie ni ne s'efface
(déclencheurs), et chaque ligne porte l'empreinte de la précédente (`journal.entry_hash`).

Jugement sans avance sur les cours : la décision part de la PREMIÈRE clôture postérieure à son écriture, jamais d'un cours déjà connu, et
s'arrête `horizon` séances plus tard. L'issue se recalcule à chaque lecture ; elle n'est pas stockée. Frais non comptés.

Une décision porte sur un cours Yahoo. Une série FRED n'en a pas, et une étiquette alpha désigne une surperformance : elles sont refusées, et les
lignes écrites avant ce refus sont dites non jugeables. Deux fenêtres du même titre qui se recouvrent racontent la même histoire : les
intervalles et le seuil de `MIN_JUDGED` ne comptent que les fenêtres disjointes, titre par titre (deux titres le même jour restent liés).

Une décision échue se relit avec sa raison d'origine : ce qu'on en a appris va dans `user_decision_review`, une seconde chaîne du même genre."""
from __future__ import annotations

import datetime as dt
import math
import sqlite3
from collections.abc import Callable

import pandas as pd

from patrick.analysis.stats_core import wilson
from patrick.config import defaults as D
from patrick.config.target_label import is_alpha_label, split_run_label
from patrick.config.targets import macro_symbols
from patrick.core.numeric import finite_or_none
from patrick.data import fred_catalog, session_calendar
from patrick.tracking import journal, live_rows

SIDES = ("up", "down", "none")
RELATIONS = ("follow", "against", "skip", "alone")
MAX_HORIZON = 252
MAX_REASON = 1000                # vaut aussi pour la leçon d'une relecture
SIGNAL_MAX_AGE_DAYS = 7          # au-delà, le dernier signal du champion n'est plus « le signal du moment »
MIN_JUDGED = 30                  # en dessous, aucune conclusion affichée
_FIELDS = ("recorded_at", "target", "horizon", "side", "confidence", "reason", "trial_id", "model_signal_date", "model_side", "model_p_up")
_REVIEW_FIELDS = ("decision_id", "written_at", "lesson")
_TABLES = {"user_decision": ("decision_id", _FIELDS), "user_decision_review": ("review_id", _REVIEW_FIELDS)}
_SIGN = {"up": 1.0, "down": -1.0, "none": 0.0}
# Nombre de décisions indépendantes pour distinguer 55 % de réussite de 50 % (test unilatéral à 5 %, puissance 80 %, approximation normale).
NEEDED = math.ceil(((1.6449 * 0.5 + 0.8416 * math.sqrt(0.55 * 0.45)) / 0.05) ** 2)

Closes = Callable[[str], "pd.Series | None"]


class DecisionError(ValueError):
    """Décision refusée ; le message est un code traduit par la page."""


def price_symbol(target: str) -> str | None:
    """Symbole Yahoo dont le cours juge `target` (une étiquette de valeur exacte se juge sur son actif), ou None : série FRED, étiquette alpha."""
    symbol = split_run_label(target)[0]
    if is_alpha_label(target):
        return None
    fred = macro_symbols() | set(fred_catalog.FIRST) | {row[0] for row in fred_catalog.OTHERS}
    return None if symbol in fred and symbol not in D.DEFAULT_UNIVERSE_YF_TICKERS else symbol


def _ensure_triggers(conn: sqlite3.Connection, table: str) -> None:
    for verb in ("update", "delete"):
        conn.execute(f"CREATE TRIGGER IF NOT EXISTS {table}_no_{verb} BEFORE {verb.upper()} ON {table} "
                     f"BEGIN SELECT RAISE(ABORT, '{table} est append-only'); END")


def _append(conn: sqlite3.Connection, table: str, row: dict) -> int | None:
    """Écrit `row` à la suite de la chaîne de `table` et rend son numéro."""
    key, fields = _TABLES[table]
    _ensure_triggers(conn, table)
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")                                  # deux écritures ne lisent jamais la même dernière empreinte
    try:
        last = conn.execute(f"SELECT entry_hash FROM {table} ORDER BY {key} DESC LIMIT 1").fetchone()
        prev = last[0] if last else journal.GENESIS
        digest = journal.entry_hash(prev, row, fields)
        cur = conn.execute(f"INSERT INTO {table} ({', '.join(fields)}, prev_hash, entry_hash) VALUES ({', '.join('?' * (len(fields) + 2))})",
                           (*(row[f] for f in fields), prev, digest))
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return cur.lastrowid


def _stamp(now: dt.datetime) -> str:
    return now.astimezone(dt.UTC).strftime("%Y-%m-%d %H:%M:%S.%f")


def signal_now(conn: sqlite3.Connection, target: str, horizon: int, now: dt.datetime) -> dict | None:
    """Dernier signal réel du champion, s'il date de moins de `SIGNAL_MAX_AGE_DAYS` jours : `{trial_id, date, side, p_up}`."""
    row = conn.execute("SELECT trial_id FROM champion WHERE target = ? AND horizon = ?", (target, horizon)).fetchone()
    if row is None:
        return None
    since = (now.date() - dt.timedelta(days=SIGNAL_MAX_AGE_DAYS)).isoformat()
    rows = live_rows.fetch(conn, "ts, y_pred, p_up", [row[0]], "ts >= ? AND ts < ?", (since, (now.date() + dt.timedelta(days=1)).isoformat()))
    if not rows:
        return None
    trial_id, ts, y_pred, p_up = max(rows, key=lambda r: r[1])
    return {"trial_id": trial_id, "date": str(ts)[:10], "side": "up" if y_pred >= 2 else "down", "p_up": finite_or_none(p_up)}


def _clean(target: str, horizon: int, side: str, confidence: float | None, reason: str) -> dict:
    target, reason = (target or "").strip(), (reason or "").strip()
    if not target or len(target) > 40:
        raise DecisionError("target")
    if price_symbol(target) is None:
        raise DecisionError("source")
    if not 1 <= int(horizon) <= MAX_HORIZON:
        raise DecisionError("horizon")
    if side not in SIDES:
        raise DecisionError("side")
    if side == "none":
        confidence = None
    elif confidence is None or not 0.5 <= confidence <= 1.0:
        raise DecisionError("confidence")
    if not reason or len(reason) > MAX_REASON:
        raise DecisionError("reason")
    return {"target": target, "horizon": int(horizon), "side": side, "confidence": confidence, "reason": reason}


def record(conn: sqlite3.Connection, *, target: str, horizon: int, side: str, confidence: float | None, reason: str,
           now: dt.datetime | None = None) -> dict:
    """Écrit une décision à la suite de la chaîne et la rend, avec le signal du modèle au même moment."""
    now = now or dt.datetime.now(dt.UTC)
    row = _clean(target, horizon, side, confidence, reason)
    signal = signal_now(conn, row["target"], row["horizon"], now) or {}
    row |= {"recorded_at": _stamp(now), "trial_id": signal.get("trial_id"),
            "model_signal_date": signal.get("date"), "model_side": signal.get("side"), "model_p_up": signal.get("p_up")}
    return {**row, "decision_id": _append(conn, "user_decision", row), "relation": relation(row)}


def review(conn: sqlite3.Connection, decision_id: int, lesson: str, closes: Closes, now: dt.datetime | None = None) -> dict:
    """Écrit ce qu'une décision ÉCHUE a appris ; avant l'échéance, l'issue n'est pas connue et rien n'est à apprendre. Une relecture peut être
    complétée par une autre, jamais corrigée."""
    now, lesson = now or dt.datetime.now(dt.UTC), (lesson or "").strip()
    if not lesson or len(lesson) > MAX_REASON:
        raise DecisionError("lesson")
    row = next((r for r in list_rows(conn) if r["decision_id"] == decision_id), None)
    symbol = price_symbol(row["target"]) if row else None
    if row is None or symbol is None or _judge(row, symbol, known_closes(symbol, closes(symbol), now))["ret"] is None:
        raise DecisionError("not_due")
    out = {"decision_id": decision_id, "written_at": _stamp(now), "lesson": lesson}
    return {**out, "review_id": _append(conn, "user_decision_review", out)}


def relation(row: dict) -> str:
    """`follow` (même sens que le modèle), `against`, `skip` (signal laissé de côté) ou `alone` (aucun signal récent)."""
    if row["model_side"] is None:
        return "alone"
    if row["side"] == "none":
        return "skip"
    return "follow" if row["side"] == row["model_side"] else "against"


def list_rows(conn: sqlite3.Connection) -> list[dict]:
    cols = ("decision_id", *_FIELDS)
    rows = [dict(zip(cols, r, strict=True)) for r in conn.execute(f"SELECT {', '.join(cols)} FROM user_decision ORDER BY decision_id")]
    lessons: dict[int, list[dict]] = {}
    for decision_id, at, lesson in conn.execute("SELECT decision_id, written_at, lesson FROM user_decision_review ORDER BY review_id"):
        lessons.setdefault(decision_id, []).append({"written_at": at, "lesson": lesson})
    return [{**r, "relation": relation(r), "lessons": lessons.get(r["decision_id"], [])} for r in rows]


def verify(conn: sqlite3.Connection) -> dict:
    """Rejoue la chaîne des décisions puis celle des relectures : `{ok, n, first_bad, reason}`, de la première chaîne cassée s'il y en a une."""
    main = _verify(conn, "user_decision")
    lessons = _verify(conn, "user_decision_review")
    return main if not main["ok"] or lessons["ok"] else lessons


def _verify(conn: sqlite3.Connection, table: str) -> dict:
    key, fields = _TABLES[table]
    cols = (key, *fields, "prev_hash", "entry_hash")
    prev, n = journal.GENESIS, 0
    for rec in conn.execute(f"SELECT {', '.join(cols)} FROM {table} ORDER BY {key}"):
        d = dict(zip(cols, rec, strict=True))
        n += 1
        bad = "prev_mismatch" if d["prev_hash"] != prev else "hash_mismatch" if journal.entry_hash(prev, d, fields) != d["entry_hash"] else None
        if bad:
            return {"ok": False, "n": n, "first_bad": d[key], "reason": bad}
        prev = d["entry_hash"]
    return {"ok": True, "n": n, "first_bad": None, "reason": None}


def known_closes(symbol: str, series: pd.Series | None, now: dt.datetime) -> pd.Series:
    """Clôtures définitives à `now` : la barre d'une séance en cours porte un cours provisoire."""
    if series is None or series.empty:
        return pd.Series(dtype=float)
    s = series.dropna().sort_index()
    while len(s) and session_calendar.signal_ready_utc(symbol, "yfinance", s.index[-1].date()) > now:
        s = s.iloc[:-1]
    return s


def _judge(row: dict, symbol: str | None, closes: pd.Series) -> dict:
    out = {**row, "judgeable": symbol is not None, "entry_day": None, "entry": None, "exit_day": None, "exit": None, "ret": None, "hit": None, "user_ret": None, "model_ret": None}
    if symbol is None:
        return out
    written = dt.datetime.fromisoformat(row["recorded_at"]).replace(tzinfo=dt.UTC)
    start = closes.index.searchsorted(pd.Timestamp(written.date()) - pd.Timedelta(days=1))
    first = next((i for i in range(start, len(closes))
                  if session_calendar.signal_ready_utc(symbol, "yfinance", closes.index[i].date()) > written), None)
    if first is None:
        return out
    out |= {"entry_day": closes.index[first].date().isoformat(), "entry": float(closes.iloc[first])}
    last = first + row["horizon"]
    if last >= len(closes) or not out["entry"]:
        return out
    ret = float(closes.iloc[last]) / out["entry"] - 1.0
    out |= {"exit_day": closes.index[last].date().isoformat(), "exit": float(closes.iloc[last]), "ret": ret, "user_ret": _SIGN[row["side"]] * ret,
            "hit": None if row["side"] == "none" or ret == 0 else (ret > 0) == (row["side"] == "up"),
            "model_ret": None if row["model_side"] is None else _SIGN[row["model_side"]] * ret}
    return out


def judged(conn: sqlite3.Connection, closes: Closes, now: dt.datetime | None = None) -> list[dict]:
    """Toutes les décisions, jugées quand leur dernière clôture est connue. `closes(symbole)` : série de clôtures, ou None."""
    now = now or dt.datetime.now(dt.UTC)
    rows = list_rows(conn)
    symbols = {t: price_symbol(t) for t in {r["target"] for r in rows}}
    series = {s: known_closes(s, closes(s), now) for s in sorted({s for s in symbols.values() if s})}
    return [_judge(r, s, series.get(s, pd.Series(dtype=float))) for r in rows for s in [symbols[r["target"]]]]


def independent_windows(rows: list[dict]) -> int:
    """Nombre de fenêtres `[entrée, sortie[` disjointes, titre par titre : les plus tôt finies d'abord, sans regarder l'issue."""
    last: dict[str, str] = {}
    n = 0
    for r in sorted(rows, key=lambda r: (r["exit_day"], r["entry_day"])):
        symbol = split_run_label(r["target"])[0]
        if r["entry_day"] >= last.get(symbol, ""):
            last[symbol] = r["exit_day"]
            n += 1
    return n


def _record_of(rows: list[dict], sign: Callable[[dict], float]) -> dict:
    """Bilan de décisions jugées, du sens rendu par `sign` : réussites sur toutes, intervalle à 95 % sur les seules fenêtres disjointes, rendement
    moyen par décision."""
    moved = [r for r in rows if r["ret"] != 0]
    hits = sum((r["ret"] > 0) == (sign(r) > 0) for r in moved)
    rate, n = hits / len(moved) if moved else None, independent_windows(moved)
    lo, hi = wilson((rate or 0.0) * n, n)
    return {"n": len(moved), "n_independent": n, "hits": hits, "rate": rate, "lo": lo, "hi": hi, "mean_ret": _mean([sign(r) * r["ret"] for r in rows])}


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def summary(rows: list[dict]) -> dict:
    """L'utilisateur, le modèle et « toujours hausse » sur les MÊMES décisions prises (sens choisi, issue connue). Le modèle n'y figure que là
    où il avait un signal : `paired` redonne l'utilisateur sur ces seules décisions."""
    done = [r for r in rows if r["ret"] is not None]
    taken = [r for r in done if r["side"] != "none"]
    both = [r for r in taken if r["model_side"]]

    def user(items: list[dict]) -> dict:
        return _record_of(items, lambda r: _SIGN[r["side"]])

    def model(items: list[dict]) -> dict:
        return _record_of(items, lambda r: _SIGN[r["model_side"]])
    groups = []
    for name in RELATIONS:
        items = [r for r in done if r["relation"] == name]
        if items:
            groups.append({"relation": name, "n": len(items), "user_mean_ret": _mean([r["user_ret"] for r in items]),
                           "model_mean_ret": _mean([r["model_ret"] for r in items if r["model_ret"] is not None])})
    scored = [(r["confidence"], float(r["hit"])) for r in taken if r["hit"] is not None]
    lost = sum(not r["judgeable"] for r in rows)
    return {"n": len(rows), "judged": len(done), "pending": len(rows) - len(done) - lost, "not_judgeable": lost, "user": user(taken), "paired": user(both), "model": model(both),
            "always_up": _record_of(taken, lambda r: 1.0), "by_relation": groups,
            "brier": _mean([(c - h) ** 2 for c, h in scored]), "mean_confidence": _mean([c for c, _ in scored]),
            "enough": independent_windows(taken) >= MIN_JUDGED, "min_judged": MIN_JUDGED, "needed": NEEDED}
