"""Passe live et cible dont le fournisseur ne sert plus qu'un bout d'historique (22/12/2026).

Yahoo ne rend plus que la barre du jour de CT=F (depuis le 10/12) et de CC=F (depuis le 18/12). La cible est fraîche, la porte de fraîcheur
ne dit donc rien, et l'ancienneté exigée par l'ingestion se lit sur le tableau joint à l'univers, qui remonte à 2000. Toutes les variables
du modèle manquaient, elles étaient remplacées par 0, et la passe écrivait un signal réel (P(hausse) = 0,0007, la même chaque jour).
"""
from __future__ import annotations

import logging
import os
import shutil
import sqlite3
from functools import partial
from types import SimpleNamespace

import pytest
from test_predict_pass_memo import _run_pass, pass_setup  # noqa: F401  (fixture)

from patrick.data import freshness
from patrick.live import predict as predict_module
from patrick.live.refresh import run_daily_predictions
from patrick.tracking import db as trackdb


def _serve(monkeypatch, frame_of) -> None:
    """Ce que l'ingestion rend : `frame_of(début de l'univers)`. Un tableau joint commence à la première cotation de SA cible."""
    monkeypatch.setattr(predict_module, "ingest", lambda objective, universe, *a, **k: frame_of(universe.start_date).copy())


def _pass(setup, name: str):
    """(bilan de la passe, lignes `prediction` réelles, chemin de la base), suivi des échecs allumé. Un nom déjà pris : la passe suivante,
    sur la même base."""
    db = str(setup.tmp / f"{name}.db")
    if not os.path.exists(db):
        shutil.copyfile(setup.template, db)
    fn = partial(predict_module.predict_live, raw_cache=predict_module.RawCache(), store=setup.store)
    summary = run_daily_predictions(setup.candidates, predict_live_fn=fn, db_path=db, track_failures=True)
    conn = sqlite3.connect(db)
    rows = conn.execute("SELECT * FROM prediction WHERE split = 'live' ORDER BY trial_id, ts").fetchall()
    conn.close()
    return summary, rows, db


@pytest.mark.parametrize("n_bars", [1, 2, 3])
def test_no_signal_on_a_truncated_target(pass_setup, monkeypatch, n_bars):  # noqa: F811
    """1 à 3 barres reçues, comme CT=F et CC=F. À 3 barres et à l'horizon 1, les bornes de classe redeviennent des nombres (0 et 0) :
    les regarder ne suffirait pas."""
    _serve(monkeypatch, lambda start: pass_setup.raw.iloc[-n_bars:])
    summary, rows, _ = _pass(pass_setup, "truncated")
    assert rows == []
    assert len(summary.outcomes) == len(pass_setup.candidates)
    assert all(o.skipped and not o.ok and not o.stale_target for o in summary.outcomes)


def test_the_pass_names_the_truncated_target_and_goes_on(pass_setup, monkeypatch, caplog):  # noqa: F811
    healthy = _run_pass(pass_setup, "healthy")
    short = next(c for c in pass_setup.candidates if c.horizon == 10)            # le seul dont l'univers commence le 2018-12-03
    _serve(monkeypatch, lambda start: pass_setup.raw.iloc[-1:] if start == "2018-12-03" else pass_setup.raw.loc[start:])
    with caplog.at_level(logging.WARNING, logger="patrick.live.refresh"):
        summary, rows, db = _pass(pass_setup, "mixed")

    assert rows == [r for r in healthy if r[0] != short.trial_id]                # les autres modèles : mêmes lignes, au bit près
    assert summary.failures == [] and summary.aborted is None
    lines = [r for r in caplog.records if r.getMessage().startswith("SKIP ")]
    assert len(lines) == 1 and lines[0].exc_info is None                         # une ligne au journal, pas de trace
    assert "^TGT" in lines[0].getMessage() and "1 séance" in lines[0].getMessage() and "110" in lines[0].getMessage()
    conn = sqlite3.connect(db)
    assert conn.execute("SELECT COUNT(*) FROM live_failure").fetchone()[0] == 0  # relancer le modèle n'y changerait rien
    conn.close()


def test_the_missed_bars_are_written_when_the_history_comes_back(pass_setup, monkeypatch):  # noqa: F811
    _serve(monkeypatch, lambda start: pass_setup.raw.iloc[-2:-1])
    assert _pass(pass_setup, "back")[1] == []
    _serve(monkeypatch, lambda start: pass_setup.raw.loc[start:])
    assert _pass(pass_setup, "back")[1] == _run_pass(pass_setup, "never_cut")     # jour manqué rattrapé, comme si rien ne s'était passé


def test_the_last_price_of_a_truncated_target_is_still_recorded(pass_setup, monkeypatch):  # noqa: F811
    """Le cours du jour, lui, est bon. Sans lui, /predictions montrerait le dernier signal écrit comme celui du jour : c'est la date du
    dernier cours qui le fait dire en retard (`tracking/no_signal.py`)."""
    _serve(monkeypatch, lambda start: pass_setup.raw.iloc[-1:])
    _, _, db = _pass(pass_setup, "last_price")
    conn = trackdb.connect(db)
    last = trackdb.asset_last_values(conn, ["^TGT"])["^TGT"]
    conn.close()
    assert last["session_date"] == str(pass_setup.raw.index[-1].date())
    assert last["value"] == pass_setup.raw["TGT"].iloc[-1]


def test_no_signal_without_finite_class_bounds(pass_setup, monkeypatch, caplog):  # noqa: F811
    """Historique assez long mais aucun rendement exploitable (cours constant) : pas de bornes de classe, donc pas de signal."""
    flat = pass_setup.raw.assign(TGT=100.0)
    _serve(monkeypatch, lambda start: flat.loc[start:])
    one = SimpleNamespace(**{**vars(pass_setup), "candidates": [c for c in pass_setup.candidates if c.horizon == 5]})
    with caplog.at_level(logging.WARNING, logger="patrick.live.predict"):
        summary, rows, _ = _pass(one, "flat")
    assert rows == []
    assert summary.failures == []
    assert any("bornes de classe" in r.getMessage() and str(flat.index[-1].date()) in r.getMessage() for r in caplog.records)


def test_the_required_history_is_the_one_training_requires():
    """`min_train_rows` lignes étiquetées (100 par défaut) : aucun modèle n'a pu être entraîné avec moins, donc aucune cible saine n'est
    refusée. Une ligne n'a d'étiquette que si son horizon est écoulé."""
    assert freshness.short_history_error("^TGT", 105, horizon=5, min_train_rows=100) is None
    error = freshness.short_history_error("^TGT", 104, horizon=5, min_train_rows=100)
    assert error is not None and error.n_rows == 104 and error.required == 105
