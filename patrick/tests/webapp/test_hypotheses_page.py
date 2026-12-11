"""I44 et D42 (200 idées, 2026-12-11) : hypothèse saisie au lancement, figée dans la configuration, verdict au holdout."""
from __future__ import annotations

from test_webapp_forms import _minimal_form

from patrick.analysis import hypotheses as H
from patrick.config.schema import ObjectiveConfig, Preregistration, RunConfig
from patrick.tracking import db as trackdb
from patrick.webapp import forms


def test_the_launch_form_records_a_hypothesis_only_when_one_is_written():
    base = {"prereg_metric": "Brier_up", "prereg_comparator": "<=", "prereg_threshold": "0,245"}
    cfg, errors = forms.build_config_dict(_minimal_form(**base, prereg_hypothesis="  Le VIX aide à 5 jours  "), target_symbol="^GSPC", name="x")
    assert not errors
    pre = cfg["preregistration"]
    assert (pre["hypothesis"], pre["metric"], pre["comparator"], pre["threshold"]) == ("Le VIX aide à 5 jours", "Brier_up", "<=", 0.245)
    assert pre["registered_at"]
    cfg2, _ = forms.build_config_dict(_minimal_form(**base), target_symbol="^GSPC", name="x")
    assert "preregistration" not in cfg2


def test_verdicts_read_the_holdout_of_the_selected_trial(tmp_path):
    conn = trackdb.connect(str(tmp_path / "p.db"))
    trackdb.upsert_snapshot(conn, "s", "h", 0, 0, "api")
    for run_id, auc, with_holdout in (("ok", 0.56, True), ("ko", 0.50, True), ("wait", None, False)):
        cfg = RunConfig(objective=ObjectiveConfig(target_symbol="^GSPC"),
                        preregistration=Preregistration(hypothesis=run_id, threshold=0.53))
        trackdb.create_run(conn, run_id, "^GSPC", 5, "s", cfg.model_dump_json(), "h", "abc", 42)
        tid = trackdb.create_trial(conn, run_id, "global", "LightGBM", "none", 10, "shap")
        trackdb.mark_best_trial(conn, tid)
        if with_holdout:
            trackdb.add_fold_metrics(conn, tid, 0, "holdout", {"AUC_dir": auc})
    plain = RunConfig(objective=ObjectiveConfig(target_symbol="^GSPC"))
    trackdb.create_run(conn, "plain", "^GSPC", 5, "s", plain.model_dump_json(), "h", "abc", 42)
    got = {r["run_id"]: r["verdict"] for r in H.list_hypotheses(conn)}
    assert got == {"ok": "confirmed", "ko": "refuted", "wait": "pending"}


def test_the_page_and_its_json_answer_on_an_empty_database(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from patrick.webapp.app import app

    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "patrick.db"))
    client = TestClient(app)
    page = client.get("/hypotheses")
    assert page.status_code == 200 and "Hypothèses" in page.text
    assert client.get("/api/hypotheses").json() == []
