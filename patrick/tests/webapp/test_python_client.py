"""I43 (200 idées, 2026-12-11) : client Python léger de l'API JSON."""
from __future__ import annotations

from fastapi.testclient import TestClient

from patrick.client import PatrickClient
from patrick.config.schema import ObjectiveConfig, RunConfig
from patrick.tracking import db as trackdb


def test_the_client_lists_runs_and_reads_trials_and_predictions_without_sql(tmp_path, monkeypatch):
    db = tmp_path / "patrick.db"
    monkeypatch.setenv("PATRICK_DB_PATH", str(db))
    conn = trackdb.connect(str(db))
    trackdb.upsert_snapshot(conn, "s", "h", 0, 0, "api")
    cfg = RunConfig(objective=ObjectiveConfig(target_symbol="^GSPC"))
    for run_id, h in (("r5", 5), ("r1", 1)):
        trackdb.create_run(conn, run_id, "^GSPC", h, "s", cfg.model_dump_json(), "h", "abc", 42)
        tid = trackdb.create_trial(conn, run_id, "global", "LightGBM", "none", 10, "shap")
        trackdb.mark_best_trial(conn, tid)
        trackdb.add_predictions(conn, tid, 0, "test", ["2024-01-02", "2024-01-03"], [2, 0], [2, 1], p_up=[0.6, 0.4])
    conn.close()
    from patrick.webapp.app import app

    pc = PatrickClient(base_url="", session=TestClient(app))
    runs = pc.runs(horizon=5)
    assert list(runs["run_id"]) == ["r5"] and runs.loc[0, "algo"] == "LightGBM"
    assert len(pc.runs()) == 2
    assert pc.trials("r5")["algo"].tolist() == ["LightGBM"]
    preds = pc.predictions("r5")
    assert len(preds) == 2
    assert pc.hypotheses().empty
