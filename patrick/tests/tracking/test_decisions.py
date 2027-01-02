"""Journal des décisions humaines (`patrick/tracking/decisions.py`, migration 0077) : figé avant la séance qui le juge, chaîné, comparé au modèle."""
from __future__ import annotations

import datetime as dt
import sqlite3

import pandas as pd
import pytest
from test_fund_selection import World

from patrick.tracking import decisions

# lundi 4 au vendredi 15 janvier 2027 : +1 chaque jour, puis une chute le 13
DAYS = pd.bdate_range("2027-01-04", "2027-01-15")
CLOSES = pd.Series([100, 101, 102, 103, 104, 105, 106, 90, 91, 92], index=DAYS, dtype=float)
BEFORE = dt.datetime(2027, 1, 5, 15, 0, tzinfo=dt.UTC)          # mardi, séance américaine ouverte : la clôture du 5 n'est pas connue
AFTER = dt.datetime(2027, 1, 5, 23, 0, tzinfo=dt.UTC)           # mardi soir, clôture du 5 connue
LATE = dt.datetime(2027, 1, 18, 12, 0, tzinfo=dt.UTC)


def _closes(symbol):
    return CLOSES if symbol == "AAPL" else None


def _record(conn, now=BEFORE, **kw):
    args = {"target": "AAPL", "horizon": 3, "side": "up", "confidence": 0.7, "reason": "résultats attendus bons", **kw}
    return decisions.record(conn, now=now, **args)


def _champion(conn, monkeypatch, y_pred: int, day: str, p_up: float = 0.62) -> int:
    tid = World(conn, monkeypatch).cell("AAPL", 3, live=(day, y_pred, 0.6))
    conn.execute("UPDATE prediction SET p_up = ? WHERE trial_id = ?", (p_up, tid))
    conn.commit()
    return tid


def test_a_decision_starts_at_the_first_close_after_it_was_written(conn):
    """Écrite pendant la séance, elle part de la clôture du jour ; écrite le soir, de celle du lendemain. Jamais d'un cours déjà connu."""
    _record(conn, BEFORE)
    _record(conn, AFTER)
    first, second = decisions.judged(conn, _closes, LATE)

    assert (first["entry_day"], first["entry"], first["exit_day"], first["exit"]) == ("2027-01-05", 101.0, "2027-01-08", 104.0)
    assert (second["entry_day"], second["exit_day"]) == ("2027-01-06", "2027-01-11")
    assert first["ret"] == pytest.approx(104 / 101 - 1) and first["hit"] is True and first["user_ret"] == pytest.approx(first["ret"])


def test_a_decision_is_pending_until_its_last_close_is_final(conn):
    _record(conn, BEFORE)
    during = dt.datetime(2027, 1, 8, 15, 0, tzinfo=dt.UTC)          # la barre du 8 existe mais la séance court encore
    (row,) = decisions.judged(conn, _closes, during)
    assert row["ret"] is None and row["hit"] is None and row["entry_day"] == "2027-01-05"
    (blind,) = decisions.judged(conn, lambda s: None, LATE)          # cours indisponible : en attente, jamais comptée
    assert blind["ret"] is None


def test_a_macro_series_is_refused_and_an_old_one_is_not_left_pending(conn):
    """DN6 : une série FRED était jugée avec l'horaire et le symbole de Yahoo. Elle n'a pas de cours : refus à l'écriture."""
    for series in ("DGS10", "UNRATE", "DEXMXUS", "MC.PA__alpha_^GSPC"):
        with pytest.raises(decisions.DecisionError, match="source"):
            _record(conn, target=series)
    old = {"recorded_at": "2027-01-05 15:00:00.000000", "target": "DGS10", "horizon": 3, "side": "up", "confidence": 0.7, "reason": "ancienne",
           "trial_id": None, "model_signal_date": None, "model_side": None, "model_p_up": None}
    conn.execute(f"INSERT INTO user_decision ({', '.join(old)}, prev_hash, entry_hash) VALUES ({', '.join('?' * (len(old) + 2))})", (*old.values(), "GENESIS", "x"))
    asked = []
    rows = decisions.judged(conn, lambda s: asked.append(s), LATE)
    assert asked == [] and rows[0]["judgeable"] is False and rows[0]["ret"] is None
    seen = decisions.summary(rows)
    assert (seen["pending"], seen["not_judgeable"]) == (0, 1)


def test_an_exact_value_model_is_judged_on_the_price_of_its_asset(conn):
    _record(conn, BEFORE, target="AAPL__val")
    (row,) = decisions.judged(conn, _closes, LATE)
    assert row["ret"] == pytest.approx(104 / 101 - 1)


def _done(target: str, entry: str, exit_: str, ret: float = 0.01) -> dict:
    return {"target": target, "entry_day": entry, "exit_day": exit_, "ret": ret, "side": "up", "model_side": "up", "relation": "follow", "hit": ret > 0,
            "confidence": 0.6, "user_ret": ret, "model_ret": ret, "judgeable": True}


def test_overlapping_windows_of_one_asset_count_once_in_the_interval():
    """DN7 : trente décisions écrites la même semaine sur le même titre valaient trente preuves."""
    same = [_done("AAPL", "2027-01-05", "2027-01-12")] * 30
    s = decisions.summary(same)
    assert (s["user"]["n"], s["user"]["n_independent"], s["user"]["rate"]) == (30, 1, 1.0) and s["enough"] is False
    assert (s["user"]["lo"], s["user"]["hi"]) == pytest.approx(decisions.wilson(1, 1))

    chain = [_done("AAPL", "2027-01-05", "2027-01-12"), _done("AAPL", "2027-01-08", "2027-01-15", -0.01), _done("AAPL", "2027-01-12", "2027-01-19"),
             _done("MSFT", "2027-01-05", "2027-01-12")]
    s = decisions.summary(chain)                                                    # bout à bout : deux fenêtres ; un autre titre compte à part
    assert s["user"]["n_independent"] == s["model"]["n_independent"] == s["always_up"]["n_independent"] == 3 and s["user"]["hits"] == 3
    assert s["user"]["lo"] == pytest.approx(decisions.wilson(0.75 * 3, 3)[0])


def test_the_model_signal_of_the_moment_is_frozen_with_the_decision(conn, monkeypatch):
    tid = _champion(conn, monkeypatch, 0, "2027-01-04", p_up=0.4)
    row = _record(conn, BEFORE, side="up")
    assert (row["model_side"], row["model_p_up"], row["model_signal_date"], row["trial_id"]) == ("down", 0.4, "2027-01-04", tid)
    assert row["relation"] == "against"
    assert _record(conn, BEFORE, side="down")["relation"] == "follow"
    assert _record(conn, BEFORE, side="none", confidence=None)["relation"] == "skip"
    assert _record(conn, BEFORE, horizon=5)["relation"] == "alone"                 # aucun champion à cet horizon


def test_an_old_signal_is_not_the_signal_of_the_moment(conn, monkeypatch):
    _champion(conn, monkeypatch, 3, "2026-12-20")
    assert _record(conn)["relation"] == "alone"


def test_the_summary_compares_the_user_with_the_model_and_with_always_up(conn, monkeypatch):
    _champion(conn, monkeypatch, 0, "2027-01-04", p_up=0.4)
    _record(conn, BEFORE, side="up", confidence=0.8)                               # +2,97 % : la décision a raison, le modèle tort
    _record(conn, dt.datetime(2027, 1, 8, 15, tzinfo=dt.UTC), side="up", confidence=0.6)     # part du 8 (104), finit le 13 (90) : tort
    _record(conn, dt.datetime(2027, 1, 8, 15, tzinfo=dt.UTC), side="none", confidence=None)
    s = decisions.summary(decisions.judged(conn, _closes, LATE))

    assert (s["n"], s["judged"], s["pending"]) == (3, 3, 0)
    user, model, up = s["user"], s["model"], s["always_up"]
    assert (user["n"], user["hits"]) == (2, 1) and (model["n"], model["hits"]) == (2, 1) and (up["n"], up["hits"]) == (2, 1)
    r1, r2 = 104 / 101 - 1, 90 / 104 - 1
    assert user["mean_ret"] == pytest.approx((r1 + r2) / 2) and model["mean_ret"] == pytest.approx(-(r1 + r2) / 2)
    assert s["brier"] == pytest.approx((0.2 ** 2 + 0.6 ** 2) / 2)
    skipped = next(g for g in s["by_relation"] if g["relation"] == "skip")
    assert skipped["n"] == 1 and skipped["model_mean_ret"] == pytest.approx(-r2)   # ce que le signal écarté aurait donné
    assert s["enough"] is False and s["needed"] == 617


@pytest.mark.parametrize("bad", [{"target": ""}, {"target": "a" * 41}, {"horizon": 0}, {"horizon": 300}, {"side": "buy"}, {"confidence": 0.4},
                                 {"confidence": 1.2}, {"confidence": None}, {"reason": "  "}, {"reason": "x" * 1001}])
def test_an_incomplete_decision_is_refused(conn, bad):
    with pytest.raises(decisions.DecisionError):
        _record(conn, **bad)
    assert decisions.list_rows(conn) == []


def test_a_written_decision_cannot_change_and_the_chain_shows_it(conn):
    _record(conn)
    _record(conn)
    for sql in ("UPDATE user_decision SET side = 'down'", "DELETE FROM user_decision"):
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            conn.execute(sql)
    assert decisions.verify(conn)["ok"] and decisions.verify(conn)["n"] == 2

    conn.execute("DROP TRIGGER user_decision_no_update")
    conn.execute("UPDATE user_decision SET reason = 'réécrite' WHERE decision_id = 1")
    assert decisions.verify(conn) == {"ok": False, "n": 1, "first_bad": 1, "reason": "hash_mismatch"}


def test_a_due_decision_is_reviewed_without_touching_its_frozen_line(conn):
    """DN8 : la leçon s'écrit à côté, une fois l'issue connue, et sa chaîne se vérifie aussi."""
    _record(conn, BEFORE)
    frozen = conn.execute("SELECT * FROM user_decision").fetchall()
    for when, lesson, code in ((AFTER, "trop tôt", "not_due"), (LATE, "  ", "lesson"), (LATE, "x" * 1001, "lesson")):
        with pytest.raises(decisions.DecisionError, match=code):
            decisions.review(conn, 1, lesson, _closes, when)
    with pytest.raises(decisions.DecisionError, match="not_due"):
        decisions.review(conn, 99, "inconnue", _closes, LATE)
    decisions.review(conn, 1, "raison trop vague", _closes, LATE)
    decisions.review(conn, 1, "et trop courte", _closes, LATE)

    assert conn.execute("SELECT * FROM user_decision").fetchall() == frozen
    assert [x["lesson"] for x in decisions.judged(conn, _closes, LATE)[0]["lessons"]] == ["raison trop vague", "et trop courte"]
    assert decisions.verify(conn) == {"ok": True, "n": 1, "first_bad": None, "reason": None}
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        conn.execute("DELETE FROM user_decision_review")
    conn.execute("DROP TRIGGER user_decision_review_no_update")
    conn.execute("UPDATE user_decision_review SET lesson = 'réécrite' WHERE review_id = 2")
    assert decisions.verify(conn)["first_bad"] == 2


def test_decisions_and_lessons_never_leave_for_a_public_share(conn):
    from patrick.sync import core
    assert {"user_decision", "user_decision_review"} <= set(core.personal_tables(conn))
