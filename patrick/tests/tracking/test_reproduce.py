"""I32 (200 idées, 2026-12-11) : `patrick reproduce` rejoue un run dans une base neuve et compare ses résultats au bit près."""
from __future__ import annotations

import pytest

from patrick.config.schema import ObjectiveConfig, RunConfig
from patrick.tracking import db as trackdb
from patrick.tracking import reproduce as repro


def _fill(conn, run_id, p_shift=0.0):
    cfg = RunConfig(objective=ObjectiveConfig(target_symbol="^GSPC"))
    trackdb.upsert_snapshot(conn, "snap1", "h", 0, 0, "api")
    trackdb.create_run(conn, run_id, "^GSPC", 5, "snap1", cfg.model_dump_json(), "h", "abc", 42)
    tid = trackdb.create_trial(conn, run_id, "global", "LightGBM", "none", 10, "shap")
    trackdb.mark_best_trial(conn, tid)
    trackdb.add_fold_metrics(conn, tid, 0, "test", {"AUC_dir": 0.53, "Brier_up": 0.249})
    trackdb.add_predictions(conn, tid, 0, "test", ["2024-01-02", "2024-01-03"], [2, 0], [2, 1], p_up=[0.6 + p_shift, 0.4])


def test_the_same_results_under_another_run_id_are_identical_and_a_changed_probability_is_reported(tmp_path):
    a = trackdb.connect(str(tmp_path / "a.db"))
    b = trackdb.connect(str(tmp_path / "b.db"))
    _fill(a, "run-a")
    _fill(b, "run-b")
    assert repro.compare_runs(a, "run-a", b, "run-b") == {"identical": True, "differences": []}
    _fill(b, "run-c", p_shift=1e-3)
    out = repro.compare_runs(a, "run-a", b, "run-c")
    assert not out["identical"] and [d["artifact"] for d in out["differences"]] == ["predictions"]
    assert out["differences"][0]["max_abs_diff"] == pytest.approx(1e-3)


def test_reproduce_replays_the_stored_config_on_its_snapshot_in_a_fresh_folder(tmp_path):
    src = trackdb.connect(str(tmp_path / "src.db"))
    _fill(src, "run-a")
    seen = {}

    def fake_run(config, snapshot_id=None, db_path=None):
        seen.update(snapshot=snapshot_id, out_dir=config.output.dir, db=db_path)
        _fill(trackdb.connect(db_path), "replay-1")

    work = tmp_path / "work"
    out = repro.reproduce(src, "run-a", str(work), run_fn=fake_run)
    assert out["identical"] and out["replay_run_id"] == "replay-1"
    assert seen == {"snapshot": "snap1", "out_dir": str(work), "db": str(work / "patrick.db")}
    with pytest.raises(ValueError, match="pas vide"):
        repro.reproduce(src, "run-a", str(work), run_fn=fake_run)


def test_stability_replays_each_seed_apart_and_logs_the_holdout_reads(tmp_path, monkeypatch):
    """AM27 (lot J) : une base et un dossier par graine, vrai cache intact, lectures du contrôle final inscrites dans la base d'origine."""
    import os

    monkeypatch.setenv("PATRICK_FEATURE_CACHE_ROOT", "le-vrai-cache")
    src = trackdb.connect(str(tmp_path / "src.db"))
    _fill(src, "run-a")
    seen = []

    def fake_run(config, snapshot_id=None, db_path=None):
        seen.append((config.output.seed, snapshot_id, os.environ["PATRICK_FEATURE_CACHE_ROOT"]))
        new = trackdb.connect(db_path)
        _fill(new, f"r{config.output.seed}")
        tid = new.execute("SELECT trial_id FROM trial").fetchone()[0]
        new.execute("UPDATE fold_metric SET value = 0.5 + ? WHERE metric = 'AUC_dir'", (0.01 * len(seen),))
        if len(seen) == 3:
            new.execute("UPDATE prediction SET y_pred = 0 WHERE ts = '2024-01-02'")
        trackdb.add_predictions(new, tid, 0, "holdout", ["2025-01-02"], [2], [2], p_up=[0.6])
        new.commit()
        new.close()

    work = tmp_path / "work"
    out = repro.stability(src, "run-a", str(work), n_seeds=3, run_fn=fake_run)
    seeds = [s for s, *_ in seen]
    assert seeds == [seeds[0], seeds[0] + 1, seeds[0] + 2]
    assert {s for _, s, _ in seen} == {"snap1"} and all(str(work) in cache for *_, cache in seen)
    assert os.environ["PATRICK_FEATURE_CACHE_ROOT"] == "le-vrai-cache"
    assert out["spread"]["AUC_dir"]["mean"] == pytest.approx(0.52) and out["spread"]["AUC_dir"]["sd"] == pytest.approx(0.01)
    assert out["same_direction"] == pytest.approx((1 + 0.5 + 0.5) / 3)
    assert src.execute("SELECT purpose, COUNT(*) FROM holdout_access GROUP BY purpose").fetchall() == [("diagnostic", 3)]
    assert src.execute("SELECT COUNT(*) FROM run").fetchone()[0] == 1
    with pytest.raises(ValueError, match="pas vide"):
        repro.stability(src, "run-a", str(work), run_fn=fake_run)
