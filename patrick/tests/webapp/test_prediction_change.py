"""AF30 : sur /predictions, une case dit si son signal a changé depuis la séance précédente, et si le modèle a changé entre-temps."""
from __future__ import annotations

import pytest

from patrick.tracking import db, history
from patrick.webapp.app import _signal_change, templates
from patrick.webapp.i18n.core import translator


@pytest.fixture
def conn(tmp_path):
    conn = db.connect(str(tmp_path / "p.db"))
    db.upsert_snapshot(conn, "s", "h", None, None, None)
    yield conn
    conn.close()


def _model(conn, run_id, signals, target="^GSPC", horizon=1, split="live"):
    db.create_run(conn, run_id, target, horizon, "s", "{}", run_id, "g", 1)
    trial = db.create_trial(conn, run_id, "GLOBAL", "XGBoost", "none", 5, "shap")
    db.mark_best_trial(conn, trial)
    db.finish_run(conn, run_id, "done", n_trials=1)
    days = sorted(signals)
    db.add_predictions(conn, trial, None, split, days, [None] * len(days), [signals[d] for d in days], [0.6] * len(days))
    conn.commit()
    return trial


def _previous(conn, target="^GSPC", horizon=1):
    latest = history.latest_predictions_by_target_and_horizon(conn, [target], [horizon])
    return history.previous_signals(conn, latest).get((target, horizon))


def test_the_previous_session_is_the_last_one_with_a_signal_not_the_day_before(conn):
    _model(conn, "a", {"2026-12-17": 0, "2026-12-18": 1, "2026-12-21": 3})          # vendredi puis lundi
    assert _previous(conn) == {"date": "2026-12-18", "direction": "DOWN", "amplitude": "FAIBLE", "same_model": True}


def test_a_new_champion_is_compared_with_the_old_one_and_said_so(conn):
    _model(conn, "old", {"2026-12-17": 0, "2026-12-18": 0})
    _model(conn, "new", {"2026-12-21": 3})
    assert _previous(conn) == {"date": "2026-12-18", "direction": "DOWN", "amplitude": "FORT", "same_model": False}


def test_the_same_model_wins_when_both_signalled_that_session(conn):
    _model(conn, "old", {"2026-12-18": 0})
    _model(conn, "new", {"2026-12-18": 2, "2026-12-21": 3})
    assert _previous(conn)["amplitude"] == "FAIBLE" and _previous(conn)["same_model"] is True


def test_nothing_to_compare_without_a_recent_live_signal(conn):
    _model(conn, "a", {"2026-12-01": 0, "2026-12-21": 3})                            # vingt jours : ce n'est plus « la veille »
    assert _previous(conn) is None
    _model(conn, "b", {"2026-12-18": 0, "2026-12-21": 3}, target="AAPL", split="holdout")
    assert _previous(conn, "AAPL") is None


@pytest.mark.parametrize("direction, amplitude, kind", [("DOWN", "FAIBLE", "direction"), ("UP", "FORT", "strength"), ("UP", "FAIBLE", None)])
def test_the_cell_tells_a_turn_from_a_change_of_strength(direction, amplitude, kind):
    signals = {("UP", "FAIBLE"): ("Hausse faible", "▲", "ok"), ("UP", "FORT"): ("Hausse forte", "▲▲", "ok"), ("DOWN", "FAIBLE"): ("Baisse faible", "▼", "error")}
    before = {"date": "2026-12-18", "direction": direction, "amplitude": amplitude, "same_model": False}
    change = _signal_change({"direction": "UP", "amplitude": "FAIBLE"}, before, signals)
    assert change == {"kind": kind, "date": "2026-12-18", "before": signals[(direction, amplitude)], "same_model": False}
    assert _signal_change({"direction": "UP", "amplitude": "FAIBLE"}, None, signals) is None


@pytest.mark.parametrize("lang, mark, line", [("fr", "Changé depuis le 2026-12-18 : Baisse faible", "autre modèle"), ("en", "Changed since 2026-12-18: Slight down", "another model")])
def test_the_mark_and_the_bubble_in_both_languages(lang, mark, line):
    module = templates.env.get_template("_pred_cell.html").make_module({"t": translator(lang)})
    t = translator(lang)
    cell = {"signal": ("Hausse faible", "▲", "ok"), "horizon": 1, "ts": "2026-12-21", "confidence": 0.6, "no_signal": None, "extrapolation": None, "dm_p_value": None, "live_hit_rate": None, "drift": None, "tally": None,
            "change": {"kind": "direction", "date": "2026-12-18", "before": ("Baisse faible", "▼", "error"), "same_model": False}}
    html = str(module.pred_cell(cell, "S&P 500", 0.05, 0.5, t))
    assert mark in html and line in html
    assert "pred-changed" not in str(module.pred_cell({**cell, "change": {**cell["change"], "kind": None}}, "S&P 500", 0.05, 0.5, t))
    del cell["change"]                                                               # instantané d'avant la mise à jour : la case s'affiche sans
    assert "pred-changed" not in str(module.pred_cell(cell, "S&P 500", 0.05, 0.5, t))
