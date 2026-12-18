"""ADR 0044 (18/12/2026) : un holdout à une seule direction (toutes hausses ou toutes baisses) n'est pas une fuite. Le F1 de direction y vaut
exactement 1,00 pour un modèle qui annonce toujours le sens présent : 82 runs, presque tous à l'horizon 252, étaient marqués suspects,
comptés dans « À faire » et relancés par le conseiller (règle « fuite »), sans fin. Ils ne sont plus suspects ; le duel les dit
« holdout non évaluable »."""
from __future__ import annotations

import json

import pytest

from patrick.tracking import data_health, holdout_diagnostic, home, retrain_advisor
from patrick.tracking import db as trackdb
from patrick.validation import suspicion
from patrick.webapp import forms

ONE_DIRECTION = {"F1_dir": 1.0, "Acc_dir": 1.0, "Acc_dir_p": 1.0, "Brier_up": 0.0003, "ECE_up": 0.01, "MCC_4cls": 0.12}
LEAK = {"F1_dir": 1.0, "Acc_dir": 1.0, "Acc_dir_p": 1.0, "AUC_dir": 0.99, "Brier_up": 0.01, "MCC_4cls": 0.9}
TEST = {"F1_dir": 0.55, "AUC_dir": 0.55, "AUC_ovr_4cls": 0.54, "Acc_dir_p": 0.55, "Brier_up": 0.249}


def _run(conn, run_id: str, target: str, holdout: dict) -> int:
    cfg = forms.default_config_dict()
    cfg["objective"].update(target_symbol=target, horizons=[252])
    trackdb.upsert_snapshot(conn, "snap", "h", None, None, None)
    trackdb.create_run(conn, run_id, target, 252, "snap", json.dumps(cfg), "c", "s", 42)
    trackdb.finish_run(conn, run_id, status="done", n_trials=1)
    tid = trackdb.create_trial(conn, run_id, "GLOBAL", "RandomForest", "none", 8, "shap")
    trackdb.mark_best_trial(conn, tid)
    trackdb.add_fold_metrics(conn, tid, 0, "test", TEST)
    trackdb.add_fold_metrics(conn, tid, 0, "holdout", holdout)
    holdout_diagnostic.write_holdout_diagnostic(conn, tid, holdout)
    return tid


@pytest.fixture
def runs(conn):
    _run(conn, "SYK_29_h252_a", "SYK", ONE_DIRECTION)
    _run(conn, "BSX_10_h252_b", "BSX", LEAK)
    return conn


def test_the_signature_needs_the_direction_accuracy_not_the_brier():
    assert suspicion.one_direction(ONE_DIRECTION)
    assert not suspicion.one_direction(LEAK)
    # un run d'avant `direction_metrics` (Brier sans AUC_dir ni Acc_dir_p) n'est pas pris pour un holdout à une direction
    assert not suspicion.one_direction({"F1_dir": 0.9, "Brier_up": 0.1})
    assert suspicion.suspect_reason({"F1_dir": 0.9, "Brier_up": 0.1}) is not None
    assert suspicion.suspect_reason(ONE_DIRECTION) is None
    assert suspicion.suspect_reason(LEAK) == "F1_dir 1.00 ≥ 0.80"
    # une AUC impossible reste suspecte même sur un holdout étrange
    assert suspicion.suspect_reason({**ONE_DIRECTION, "AUC_ovr_4cls": 0.97}) is not None


def test_a_one_direction_run_is_not_counted_in_a_faire(runs):
    listed = {r["run_id"]: r for r in trackdb.list_all_runs(runs, with_balance=False)}
    assert listed["SYK_29_h252_a"]["suspect"] is None
    assert listed["BSX_10_h252_b"]["suspect"]
    actionable = home.actionable_suspects(list(listed.values()), {"pairs": set(), "rl": set()})
    assert [r["run_id"] for r in actionable] == ["BSX_10_h252_b"]


def test_the_data_quality_page_lists_only_the_leak(runs):
    assert [r["run_id"] for r in data_health.suspect_runs(runs)] == ["BSX_10_h252_b"]


def test_the_advisor_no_longer_sees_a_leak_and_ignores_the_blind_holdout(runs):
    advice = retrain_advisor.advise_run(runs, "SYK_29_h252_a", limit=20)
    diag = advice["diagnosis"]
    assert diag.holdout_one_direction and diag.suspect is None
    assert (diag.f1_holdout, diag.auc_holdout, diag.brier_holdout, diag.ece_holdout) == (None, None, None, None)
    leak = retrain_advisor.advise_run(runs, "BSX_10_h252_b", limit=20)
    assert leak["diagnosis"].suspect                                          # une vraie fuite reste diagnostiquée
    # ADR 0045 : h252 est descriptif, le conseiller n'y propose plus aucune relance.
    assert advice["suggestions"] == [] and leak["suggestions"] == []


def test_the_run_page_says_the_holdout_cannot_judge_without_calling_it_suspect(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from patrick.webapp.app import app

    db_path = str(tmp_path / "page.db")
    monkeypatch.setenv("PATRICK_DB_PATH", db_path)
    conn = trackdb.connect(db_path)
    _run(conn, "SYK_29_h252_a", "SYK", ONE_DIRECTION)
    conn.close()
    html = TestClient(app).get("/runs/SYK_29_h252_a/detail").text
    assert "data-one-direction" in html and "Holdout non évaluable." in html
    assert "Résultat suspect." not in html


def test_a_relaunch_that_only_met_one_direction_holdouts_counts_as_lost(conn):
    """Le lot conseillé ne reprend pas telle quelle une proposition qui n'a pu être jugée nulle part : elle retomberait sur le même holdout."""
    from patrick.webapp import launch_batches

    _run(conn, "SYK_29_h252_a", "SYK", ONE_DIRECTION)
    _run(conn, "BSX_10_h252_b", "BSX", LEAK)
    for job, parent, at in (("j1", "SYK_29_h252_a", "2026-12-18 10:00:00"), ("j2", "BSX_10_h252_b", "2026-12-18 11:00:00")):
        conn.execute("INSERT INTO relaunch_log(job_id, parent_run_id, suggestion_key, source, created_at) VALUES (?, ?, 'overfit', 'batch', ?)",
                     (job, parent, at))
    conn.execute("INSERT INTO duel_outcome(job_id, run_id, target, horizon, decision) VALUES ('j1', 'x', 'SYK', 252, 'holdout_not_evaluable')")
    conn.execute("INSERT INTO duel_outcome(job_id, run_id, target, horizon, decision) VALUES ('j2', 'y', 'BSX', 252, 'holdout_not_evaluable')")
    conn.execute("INSERT INTO duel_outcome(job_id, run_id, target, horizon, decision) VALUES ('j2', 'z', 'BSX', 5, 'challenger_wins')")
    conn.commit()
    past = launch_batches.relaunch_history(conn)
    assert past["SYK"]["last_lost"] is True
    assert past["BSX"]["last_lost"] is False          # un horizon a donné un nouveau champion
