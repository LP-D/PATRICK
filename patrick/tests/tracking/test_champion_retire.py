"""Retrait du titre des champions à cible macro : seules leurs lignes de `champion` partent, et rien ne les ramène."""
from __future__ import annotations

import json
import shutil

import pytest

from patrick.sync import merge
from patrick.tracking import champion_retire, champions, db


def _champion(conn, run_id: str, target: str, source: str) -> None:
    db.upsert_snapshot(conn, "snap", "h", 0, 0, "api")
    db.create_run(conn, run_id, target, 1, "snap", json.dumps({"objective": {"target_symbol": target, "target_source": source}}), "h", "s", 1)
    db.finish_run(conn, run_id, status="done", n_trials=1)
    trial = db.create_trial(conn, run_id, "GLOBAL", "MLP", "none", 5, "shap")
    db.mark_best_trial(conn, trial)
    with conn:
        conn.execute("UPDATE trial SET artifact_path = ? WHERE trial_id = ?", (f"/m/{run_id}.joblib", trial))
    champions.promote(conn, target, 1, run_id, trial, reason="first")


@pytest.fixture
def base(tmp_path):
    path = str(tmp_path / "patrick.db")
    conn = db.connect(path)
    for run_id, target, source in (("r_dgs2", "DGS2", "fred"), ("r_dgs10", "DGS10", "fred"), ("r_aapl", "AAPL", "yfinance")):
        _champion(conn, run_id, target, source)
    yield conn, path
    conn.close()


def _titles(conn) -> list[tuple]:
    return conn.execute("SELECT * FROM champion ORDER BY target").fetchall()


def test_only_the_macro_titles_leave_and_the_file_gives_them_back(base):
    conn, path = base
    before = _titles(conn)
    assert [r["target"] for r in champion_retire.plan(conn)] == ["DGS10", "DGS2"]

    done = champion_retire.apply(conn, path, 2)

    assert done["retired"] == 2 and done["left"] == 1 and [r[0] for r in _titles(conn)] == ["AAPL"]
    assert conn.execute("SELECT (SELECT COUNT(*) FROM run), (SELECT COUNT(*) FROM trial)").fetchone() == (3, 3)
    assert champion_retire.restore(conn, done["undo"]) == 2 and _titles(conn) == before


def test_nothing_is_written_when_the_count_is_not_the_expected_one(base):
    conn, path = base
    before = _titles(conn)
    with pytest.raises(ValueError, match="2 titre"):
        champion_retire.apply(conn, path, 3)
    assert _titles(conn) == before and not conn.in_transaction


def test_init_does_not_crown_a_macro_target_again(base):
    conn, path = base
    champion_retire.apply(conn, path, 2)
    assert [p["target"] for p in champions.plan_initialization(conn)] == ["AAPL"]


def test_the_other_pc_does_not_bring_a_macro_title_back(base, tmp_path):
    conn, path = base
    other = str(tmp_path / "autre.db")
    conn.commit()
    shutil.copy(path, other)
    remote = db.connect(other)
    _champion(remote, "r_dgs30", "DGS30", "fred")                       # run inconnu ici : fusion complète
    _champion(remote, "r_msft", "MSFT", "yfinance")
    remote.close()
    champion_retire.apply(conn, path, 2)
    with conn:                                                          # titre annoncé par un lot, run déjà ici
        conn.execute("INSERT INTO sync_champion_pending (target, horizon, run_id, promoted_at, reason) "
                     "VALUES ('DGS2', 1, 'r_dgs2', '2030-01-01', 'won_duel')")

    merge.merge_databases(path, other)
    merge.apply_pending_champions(path)

    assert [r[0] for r in _titles(conn)] == ["AAPL", "MSFT"]
    assert conn.execute("SELECT COUNT(*) FROM sync_champion_pending WHERE target LIKE 'DGS%'").fetchone() == (0,)
