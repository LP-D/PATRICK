"""I49 (200 idées, 2026-12-11) : différences entre deux runs."""
from __future__ import annotations

from patrick.analysis import run_diff
from patrick.config.schema import ObjectiveConfig, RunConfig
from patrick.tracking import db as trackdb


def _run(conn, run_id, n_features, p_up, feats):
    cfg = RunConfig(objective=ObjectiveConfig(target_symbol="^GSPC"))
    cfg.selection.n_features_grid = [n_features]
    trackdb.create_run(conn, run_id, "^GSPC", 5, "snap1", cfg.model_dump_json(), "h", "abc", 42)
    tid = trackdb.create_trial(conn, run_id, "global", "LightGBM", "none", n_features, "shap")
    trackdb.mark_best_trial(conn, tid)
    trackdb.add_fold_metrics(conn, tid, 0, "test", {"AUC_dir": 0.50 + p_up[0] / 10})
    trackdb.add_predictions(conn, tid, 0, "test", ["2024-01-02", "2024-01-03", "2024-01-04"], [2, 0, 2],
                            [2 if p > 0.5 else 1 for p in p_up], p_up=p_up)
    with conn:
        conn.executemany("INSERT INTO feature_stability (run_id, feature, selection_freq) VALUES (?, ?, ?)",
                         [(run_id, f, fr) for f, fr in feats.items()])


def test_the_report_names_config_keys_features_metrics_and_dates_where_the_runs_disagree(tmp_path):
    conn = trackdb.connect(str(tmp_path / "p.db"))
    trackdb.upsert_snapshot(conn, "snap1", "h", 0, 0, "api")
    _run(conn, "A", 10, [0.6, 0.45, 0.52], {"x": 1.0, "y": 0.8, "z": 0.2})
    _run(conn, "B", 20, [0.7, 0.55, 0.48], {"x": 0.9, "w": 0.6})
    out = run_diff.diff_runs(conn, "A", "B")
    assert out["same_target"]
    assert any(r["key"] == "selection.n_features_grid" for r in out["config_diff"])
    assert out["features"] == {"only_a": ["y"], "only_b": ["w"], "common": ["x"], "jaccard": 1 / 3}
    auc = next(r for r in out["metrics"] if r["metric"] == "AUC_dir")
    assert round(auc["delta"], 6) == 0.01
    p = out["predictions"]
    assert p["n_common"] == 3 and round(p["share_direction_differs"], 6) == round(2 / 3, 6)
    assert [d["ts"] for d in p["opposite_dates"]] == ["2024-01-03", "2024-01-04"]     # plus fort désaccord d'abord
