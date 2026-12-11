"""I50 (200 idées, 2026-12-11) : dossier de validation d'un champion, signé par son empreinte."""
from __future__ import annotations

import json

import pytest

from patrick.config.schema import ObjectiveConfig, RunConfig
from patrick.tracking import db as trackdb
from patrick.tracking import validation_dossier as V


def test_the_dossier_gathers_the_promotion_evidence_and_detects_any_later_change(tmp_path):
    conn = trackdb.connect(str(tmp_path / "p.db"))
    trackdb.upsert_snapshot(conn, "s", "h", 0, 0, "api")
    cfg = RunConfig(objective=ObjectiveConfig(target_symbol="^GSPC"))
    trackdb.create_run(conn, "r1", "^GSPC", 5, "s", cfg.model_dump_json(), "h", "abc", 42)
    tid = trackdb.create_trial(conn, "r1", "GLOBAL", "LightGBM", "none", 10, "shap")
    trackdb.mark_best_trial(conn, tid)
    trackdb.add_fold_metrics(conn, tid, 0, "holdout", {"AUC_dir": 0.55, "Brier_up": 0.247})
    with conn:
        conn.execute("INSERT INTO champion (target, horizon, run_id, trial_id, promoted_at, reason, holdout_f1_dir) "
                     "VALUES ('^GSPC', 5, 'r1', ?, '2026-12-01', 'duel gagné', 0.51)", (tid,))
    doc = V.build(conn, "^GSPC", 5, mcs_reps=50)
    body = doc["dossier"]
    assert body["promotion"]["run_id"] == "r1" and body["promotion"]["trial"]["algo"] == "LightGBM"
    assert body["holdout_metrics"] == {"AUC_dir": 0.55, "Brier_up": 0.247}
    assert body["manifest"]["git_sha"] == "abc"
    assert {"pbo", "dsr", "model_set", "duels", "holdout_access"} <= set(body)
    assert V.verify(doc)
    path = tmp_path / "d.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    again = json.loads(path.read_text(encoding="utf-8"))
    assert V.verify(again)
    again["dossier"]["holdout_metrics"]["AUC_dir"] = 0.60
    assert not V.verify(again)
    with pytest.raises(KeyError):
        V.build(conn, "^GSPC", 20)
