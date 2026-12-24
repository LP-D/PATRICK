"""`patrick why` (IM22) : le titre, sa date, l'adversaire et la règle, lus dans la base sans rien écrire."""
from __future__ import annotations

import datetime as dt
import json

import pytest
from test_champion_history import _run
from typer.testing import CliRunner

from patrick.cli import app
from patrick.tracking import champion_why
from patrick.tracking import db as trackdb

NOW = dt.datetime(2026, 3, 11, tzinfo=dt.UTC)
DUEL = {"criterion": "AUC_dir+Brier_up", "challenger_score": 0.561, "champion_score": 0.532, "holdout_start": "2025-03-01", "holdout_end": "2026-02-27",
        "delong": {"p_value": 0.21}, "challenger": {"run_id": "r2"}, "champion": {"run_id": "r1"}}


def _title(conn, run_id, tid, reason, at="2026-02-01 08:00:00"):
    conn.execute("INSERT INTO champion (target, horizon, run_id, trial_id, promoted_at, reason) VALUES ('AAPL', 1, ?, ?, ?, ?)", (run_id, tid, at, reason))
    conn.commit()


def _archive(conn, run_id, role, at, duel, algo="LightGBM"):
    conn.execute("INSERT INTO model_archive (target, horizon, run_id, role, decided_at, algo, duel_json) VALUES ('AAPL', 1, ?, ?, ?, ?, ?)",
                 (run_id, role, at, algo, json.dumps(duel) if duel is not None else None))
    conn.commit()


def _text(conn, target="AAPL"):
    return "\n".join(champion_why.lines(champion_why.explain(conn, target, 1, now=NOW)))


def test_a_title_won_in_a_duel_names_the_opponent_the_rule_and_the_doubt(conn):
    _archive(conn, "r1", "replaced_champion", "2026-02-01 08:00:00", DUEL)
    _title(conn, "r2", _run(conn, "r2"), "won_duel")
    _archive(conn, "r3", "rejected_challenger", "2026-03-01 09:00:00", {**DUEL, "challenger_score": 0.5, "champion_score": 0.55}, algo="MLP")
    text = _text(conn)
    assert "XGBoost (r2)" in text and "depuis le 2026-02-01, soit 37 jour(s)" in text
    assert "Contre : LightGBM (r1)." in text and "AUC 0,561 contre 0,532" in text
    assert "p = 0,210, l'écart peut venir du hasard" in text
    assert "1 challenger(s) refusé(s), le dernier le 2026-03-01 (MLP, r3, AUC 0,500 contre 0,550)" in text


def test_a_first_title_has_no_opponent(conn):
    _title(conn, "r2", _run(conn, "r2"), "first")
    out = champion_why.explain(conn, "aapl", 1, now=NOW)
    assert out["opponent"] is None and out["duel"] is None
    assert "aucun duel" in _text(conn) and "aucun challenger refusé" in _text(conn)


def test_a_duel_won_by_another_model_is_not_told_as_this_one(conn):
    """Titre rendu après une synchronisation : la dernière archive parle d'un autre vainqueur."""
    _archive(conn, "r1", "replaced_champion", "2026-02-01 08:00:00", {**DUEL, "challenger": {"run_id": "autre"}})
    _title(conn, "r2", _run(conn, "r2"), "won_duel")
    text = _text(conn)
    assert "Contre" not in text and "Détail du duel : non enregistré sur ce PC." in text


def test_a_model_already_in_place_that_beat_a_challenger_says_so(conn):
    """Cas le plus fréquent de la vraie base : le titre n'était pas écrit, le premier duel gagné l'a écrit."""
    _title(conn, "r2", _run(conn, "r2"), "won_duel")
    _archive(conn, "r9", "rejected_challenger", "2026-02-01 08:00:00", {**DUEL, "challenger": {"run_id": "r9"}, "champion": {"run_id": "r2"},
                                                                        "challenger_score": 0.51, "champion_score": 0.58}, algo="MLP")
    text = _text(conn)
    assert "repoussé un challenger" in text and "Contre : MLP (r9)." in text and "AUC 0,580 contre 0,510" in text


def test_a_mute_champion_replaced_without_duel_keeps_its_name(conn):
    _archive(conn, "r1", "replaced_champion", "2026-02-01 08:00:00", {"rule": "champion muet : remplacé sans duel"})
    _title(conn, "r2", _run(conn, "r2"), "replaced_mute_champion")
    text = _text(conn)
    assert "sans duel" in text and "Contre : LightGBM (r1)." in text and "Règle du duel" not in text


@pytest.mark.parametrize("duel", [None, {}, {"criterion": "live_mcnemar", "shadow_record": {"p_value": None}, "challenger": {"run_id": "r2"}}])
def test_missing_fields_never_break_the_answer(conn, duel):
    _archive(conn, "r1", "replaced_champion", "2026-02-01 08:00:00", duel)
    _title(conn, "r2", _run(conn, "r2"), "won_duel")
    assert "XGBoost (r2)" in _text(conn)


def test_command_reads_without_writing_and_suggests_close_names(tmp_path, monkeypatch):
    db = tmp_path / "p.db"
    monkeypatch.setenv("PATRICK_DB_PATH", str(db))
    conn = trackdb.connect(str(db))
    _title(conn, "r2", _run(conn, "r2"), "first")
    conn.execute("DELETE FROM schema_version WHERE version = (SELECT MAX(version) FROM schema_version)")      # base plus ancienne que le code
    conn.commit()
    before = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()
    ok = CliRunner().invoke(app, ["why", "AAPL", "1"])
    assert ok.exit_code == 0 and "XGBoost (r2)" in ok.output
    assert CliRunner().invoke(app, ["why", "AAPLE", "1"]).output.count("AAPL") >= 2
    missing = CliRunner().invoke(app, ["why", "AAPL", "5"])
    assert missing.exit_code == 1 and "horizon" in missing.output
    assert conn.execute("SELECT MAX(version) FROM schema_version").fetchone() == before
    conn.close()
