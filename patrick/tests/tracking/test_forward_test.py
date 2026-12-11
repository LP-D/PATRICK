"""I36 (200 idées, 2026-12-11) : holdout gelé glissant, les seuls jours réels postérieurs à la promotion."""
from __future__ import annotations

from patrick.config.schema import ObjectiveConfig, RunConfig
from patrick.tracking import db as trackdb
from patrick.tracking import live_record


def test_only_live_judgements_after_the_promotion_count(tmp_path):
    conn = trackdb.connect(str(tmp_path / "p.db"))
    trackdb.upsert_snapshot(conn, "s", "h", 0, 0, "api")
    cfg = RunConfig(objective=ObjectiveConfig(target_symbol="^GSPC"))
    trackdb.create_run(conn, "r1", "^GSPC", 1, "s", cfg.model_dump_json(), "h", "abc", 42)
    tid = trackdb.create_trial(conn, "r1", "GLOBAL", "LightGBM", "none", 10, "shap")
    trackdb.mark_best_trial(conn, tid)
    assert live_record.forward_test(conn, "^GSPC", 1)["reason"] == "pas de champion"
    with conn:
        conn.execute("INSERT INTO champion (target, horizon, run_id, trial_id, promoted_at, reason) "
                     "VALUES ('^GSPC', 1, 'r1', ?, '2024-01-10', 'duel')", (tid,))
    before = ["2024-01-08", "2024-01-09"]
    after = ["2024-01-11", "2024-01-12", "2024-01-15", "2024-01-16"]
    trackdb.add_predictions(conn, tid, 0, "live", before, [0.0, 0.0], [3, 3], p_up=[0.9, 0.9])        # fausses, avant : ignorées
    trackdb.add_predictions(conn, tid, 0, "live", after, [1.0, 0.0, 1.0, None], [3, 0, 0, 3], p_up=[0.6, 0.4, 0.4, 0.6])
    out = live_record.forward_test(conn, "^GSPC", 1)
    assert (out["n"], out["hits"], out["base_rate_up"]) == (3, 2, 2 / 3)       # la dernière n'est pas encore jugée
    assert not out["enough"] and abs(out["brier_up"] - (0.16 + 0.16 + 0.36) / 3) < 1e-9
