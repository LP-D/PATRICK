"""Phase 2 (inférence programmée quotidienne) -- `scripts/daily_predict.py`.

Deux choses testées, TDD :

1. `find_predictable_candidates` : sélectionne, pour chaque (target, horizon),
   le run `status='done'` le plus récent dont le trial gagnant (`is_best=1`)
   a un `artifact_path` non vide ET dont le fichier existe réellement sur
   disque -- pas seulement "la DB dit qu'il y a un modèle exporté" (audit
   réel sur `~/.patrick/patrick.db` : de nombreuses lignes `trial.artifact_path`
   pointent vers des fichiers qui n'existent plus).
2. `run_daily_predictions` : agrège succès/échecs sur une liste de candidats,
   `predict_live` mocké -- une exception sur un item ne doit JAMAIS empêcher
   le traitement des suivants, et le résumé doit compter les deux
   correctement.

Le script vit dans `patrick/scripts/` (comme `profile_scan_optuna_p3_p4.py`),
hors du package `patrick` -- chargé ici par chemin de fichier
(`importlib.util`), pas par un `import patrick.scripts.daily_predict`
classique (le module n'est pas dans `patrick/patrick/`).
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest
from live_computed_support import mark_up_to_date

from patrick.tracking import db as trackdb

SCRIPT_PATH = Path(__file__).resolve().parents[2] / "scripts" / "daily_predict.py"


def _load_daily_predict_module():
    spec = importlib.util.spec_from_file_location("daily_predict", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    # dataclasses (3.14) resolves type hints via sys.modules[cls.__module__] --
    # must be registered BEFORE exec_module, same as a normal import would do.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


daily_predict = _load_daily_predict_module()


def _make_run_with_trial(conn, run_id, target, horizon, status="done",
                          artifact_path="model.joblib", finished_at=None):
    trackdb.upsert_snapshot(conn, "snap", data_hash="hash", n_tickers=1, n_fred_series=0,
                             fred_source=None)
    trackdb.create_run(conn, run_id, target, horizon, snapshot_id="snap",
                        config_json=json.dumps({"name": run_id}), config_hash="h",
                        git_sha="deadbeef", seed=42)
    trial_id = trackdb.create_trial(conn, run_id, regime="GLOBAL", algo="XGBoost",
                                     sampler="SMOTE", n_features=8, selector="shap")
    trackdb.mark_best_trial(conn, trial_id, artifact_path=artifact_path)
    trackdb.finish_run(conn, run_id, status=status, n_trials=1)
    if finished_at is not None:
        with conn:
            conn.execute("UPDATE run SET finished_at = ? WHERE run_id = ?", (finished_at, run_id))
    return trial_id


# ------------------------------------------------------------------
# 1. find_predictable_candidates
# ------------------------------------------------------------------

def test_find_predictable_candidates_requires_done_status(tmp_path):
    db_path = str(tmp_path / "patrick.db")
    conn = trackdb.connect(db_path)
    model_file = tmp_path / "model_running.joblib"
    model_file.write_bytes(b"fake")
    _make_run_with_trial(conn, "run_running", "^GSPC", 1, status="running",
                          artifact_path=str(model_file))
    conn.close()

    conn = trackdb.connect(db_path)
    candidates = daily_predict.find_predictable_candidates(conn, base_dir=str(tmp_path))
    conn.close()

    assert candidates == []


def test_find_predictable_candidates_requires_artifact_file_to_actually_exist(tmp_path):
    db_path = str(tmp_path / "patrick.db")
    conn = trackdb.connect(db_path)
    # artifact_path recorded in DB, but no file at that path (reproduces the
    # real production DB state found in the audit: stale artifact_path after
    # the runs/ directory was cleaned up).
    _make_run_with_trial(conn, "run_missing_file", "^VIX", 5, status="done",
                          artifact_path="does_not_exist.joblib")
    conn.close()

    conn = trackdb.connect(db_path)
    candidates = daily_predict.find_predictable_candidates(conn, base_dir=str(tmp_path))
    conn.close()

    assert candidates == []


def test_find_predictable_candidates_keeps_most_recent_done_run_per_pair(tmp_path):
    db_path = str(tmp_path / "patrick.db")
    conn = trackdb.connect(db_path)

    old_model = tmp_path / "old.joblib"
    old_model.write_bytes(b"fake")
    new_model = tmp_path / "new.joblib"
    new_model.write_bytes(b"fake")

    _make_run_with_trial(conn, "run_old", "^GSPC", 1, status="done",
                          artifact_path=str(old_model), finished_at="2026-01-01 00:00:00")
    _make_run_with_trial(conn, "run_new", "^GSPC", 1, status="done",
                          artifact_path=str(new_model), finished_at="2026-06-01 00:00:00")
    conn.close()

    conn = trackdb.connect(db_path)
    candidates = daily_predict.find_predictable_candidates(conn, base_dir=str(tmp_path))
    conn.close()

    assert len(candidates) == 1
    assert candidates[0].run_id == "run_new"


def test_find_predictable_candidates_prefers_the_champion_over_a_more_recent_run(tmp_path):
    """Un run plus récent jamais comparé au champion (CPCV de confirmation, sans holdout) ne lui prend pas le signal du jour :
    les fonds et la page des prédictions lisent celui du champion. Un champion sans fichier laisse la place au run le plus récent."""
    db_path = str(tmp_path / "patrick.db")
    conn = trackdb.connect(db_path)
    for name in ("champ", "recent", "other_recent"):
        (tmp_path / f"{name}.joblib").write_bytes(b"fake")
    _make_run_with_trial(conn, "run_champ", "^GSPC", 1, artifact_path=str(tmp_path / "champ.joblib"), finished_at="2026-01-01 00:00:00")
    _make_run_with_trial(conn, "run_recent", "^GSPC", 1, artifact_path=str(tmp_path / "recent.joblib"), finished_at="2026-06-01 00:00:00")
    _make_run_with_trial(conn, "run_lost", "^VIX", 5, artifact_path="perdu.joblib", finished_at="2026-01-01 00:00:00")
    _make_run_with_trial(conn, "run_other", "^VIX", 5, artifact_path=str(tmp_path / "other_recent.joblib"), finished_at="2026-06-01 00:00:00")
    for target, horizon, run_id in (("^GSPC", 1, "run_champ"), ("^VIX", 5, "run_lost")):
        trial_id = conn.execute("SELECT trial_id FROM trial WHERE run_id = ?", (run_id,)).fetchone()[0]
        conn.execute("INSERT INTO champion (target, horizon, run_id, trial_id, reason) VALUES (?, ?, ?, ?, 'first')",
                     (target, horizon, run_id, trial_id))
    conn.commit()

    candidates = {c.target: c.run_id for c in daily_predict.find_predictable_candidates(conn, base_dir=str(tmp_path))}
    conn.close()

    assert candidates == {"^GSPC": "run_champ", "^VIX": "run_other"}


def test_find_predictable_candidates_resolves_relative_artifact_path_against_base_dir(tmp_path):
    db_path = str(tmp_path / "patrick.db")
    conn = trackdb.connect(db_path)
    (tmp_path / "runs" / "mon_run").mkdir(parents=True)
    (tmp_path / "runs" / "mon_run" / "GSPC_1_best_model.joblib").write_bytes(b"fake")
    _make_run_with_trial(conn, "run_gspc", "^GSPC", 1, status="done",
                          artifact_path="runs/mon_run/GSPC_1_best_model.joblib")
    conn.close()

    conn = trackdb.connect(db_path)
    candidates = daily_predict.find_predictable_candidates(conn, base_dir=str(tmp_path))
    conn.close()

    assert len(candidates) == 1
    assert candidates[0].target == "^GSPC"
    assert candidates[0].horizon == 1


# ------------------------------------------------------------------
# 2. run_daily_predictions -- aggregation & per-item error isolation
# ------------------------------------------------------------------

def _candidate(target, horizon, run_id):
    return daily_predict.PredictCandidate(target=target, horizon=horizon, run_id=run_id,
                                           trial_id=1, artifact_path="x.joblib")


def test_run_daily_predictions_counts_success_and_failure_and_does_not_stop_on_error():
    candidates = [_candidate("^FAIL", 1, "run_fail"), _candidate("^OK", 5, "run_ok")]
    calls = []

    def fake_predict_live(run_id, db_path=None):
        calls.append(run_id)
        if run_id == "run_fail":
            raise ValueError("Training pool columns missing from the fresh data")
        return {"run_id": run_id, "trial_id": 1, "ts": "2026-09-05", "y_pred": 2,
                "y_proba": 0.71, "n_outcomes_updated": 0}

    summary = daily_predict.run_daily_predictions(candidates, predict_live_fn=fake_predict_live,
                                                    db_path="unused.db")

    # BOTH candidates were attempted -- the first one raising did not stop the loop.
    assert calls == ["run_fail", "run_ok"]

    assert len(summary.outcomes) == 2
    assert len(summary.successes) == 1
    assert len(summary.failures) == 1
    assert summary.successes[0].candidate.run_id == "run_ok"
    assert summary.failures[0].candidate.run_id == "run_fail"
    assert "Training pool columns missing" in summary.failures[0].error
    assert summary.successes[0].detail["y_pred"] == 2


def test_run_daily_predictions_all_success():
    candidates = [_candidate("^A", 1, "run_a"), _candidate("^B", 2, "run_b")]

    def fake_predict_live(run_id, db_path=None):
        return {"run_id": run_id, "trial_id": 1, "ts": "2026-09-05", "y_pred": 0,
                "y_proba": 0.5, "n_outcomes_updated": 0}

    summary = daily_predict.run_daily_predictions(candidates, predict_live_fn=fake_predict_live)
    assert len(summary.successes) == 2
    assert len(summary.failures) == 0


def test_run_daily_predictions_all_failure_still_reports_each_one():
    candidates = [_candidate("^A", 1, "run_a"), _candidate("^B", 2, "run_b")]

    def fake_predict_live(run_id, db_path=None):
        raise RuntimeError(f"boom on {run_id}")

    summary = daily_predict.run_daily_predictions(candidates, predict_live_fn=fake_predict_live)
    assert len(summary.successes) == 0
    assert len(summary.failures) == 2
    assert {f.candidate.run_id for f in summary.failures} == {"run_a", "run_b"}
    assert summary.failures[0].error == "boom on run_a"
    assert summary.failures[1].error == "boom on run_b"


def test_run_daily_predictions_empty_candidate_list():
    summary = daily_predict.run_daily_predictions([], predict_live_fn=lambda run_id, db_path=None: {})
    assert summary.outcomes == []
    assert summary.successes == []
    assert summary.failures == []


# ------------------------------------------------------------------
# Drift policy of 2026-09-26: the nightly job re-measures stale PSIs
# ------------------------------------------------------------------

def test_nightly_drift_remeasures_only_stale_or_unmeasured_pairs(tmp_path):
    import datetime as dt

    db_path = str(tmp_path / "patrick.db")
    conn = trackdb.connect(db_path)
    with conn:
        conn.execute("INSERT INTO drift_psi_history (symbol, horizon, feature, computed_at, psi) "
                     "VALUES ('^GSPC', 1, 'f', '2026-09-24 22:10:00', 0.01)")
        conn.execute("INSERT INTO drift_psi_history (symbol, horizon, feature, computed_at, psi) "
                     "VALUES ('^VIX', 5, 'f', '2026-09-01 22:10:00', 0.01)")
    conn.close()
    cands = [daily_predict.PredictCandidate("^GSPC", 1, "r1", 1, "a"),
             daily_predict.PredictCandidate("^VIX", 5, "r2", 2, "b"),
             daily_predict.PredictCandidate("BTC-USD", 20, "r3", 3, "c"),
             daily_predict.PredictCandidate("GC=F", 5, "r4", 4, "d")]
    measured = []

    def fake_measure(target, horizon, db_path=None):
        measured.append((target, horizon))
        if target == "GC=F":
            raise RuntimeError("no reference")
        return {"f": {"psi": 0.1}}

    report = daily_predict.remeasure_stale_drift(cands, db_path=db_path, measure_fn=fake_measure,
                                                 today=dt.date(2026, 9, 26), limit=10)
    assert measured == [("BTC-USD", 20), ("GC=F", 5), ("^VIX", 5)]      # ^GSPC measured 2 days ago; never-measured pairs first
    assert report == {"measured": 2, "failed": 1, "skipped_fresh": 1, "deferred": 0}

    measured.clear()
    report = daily_predict.remeasure_stale_drift(cands, db_path=db_path, measure_fn=fake_measure,
                                                 today=dt.date(2026, 9, 26), limit=1)
    assert measured == [("BTC-USD", 20)] and report["deferred"] == 2    # a pair never measured is not starved by a re-due one


def test_main_runs_the_fund_autopilots_after_the_predictions(tmp_path, monkeypatch):
    mod = daily_predict
    db_path = str(tmp_path / "p.db")
    trackdb.connect(db_path).close()
    calls: list[str] = []
    cand = mod.PredictCandidate("^GSPC", 5, "run1", 1, "a.joblib")
    monkeypatch.setattr(mod, "find_predictable_candidates", lambda conn: [cand])
    monkeypatch.setattr(mod, "run_daily_predictions", lambda candidates, db_path=None, on_item=None: (
        calls.append("predictions"), mod.RunSummary())[1])
    monkeypatch.setattr(mod, "run_autopilots", lambda path=None: calls.append("autopilot") or [])

    code = mod.main(["--db-path", db_path, "--no-drift"])

    assert code == 0 and calls == ["predictions", "autopilot"]


def test_main_survives_a_failing_autopilot(tmp_path, monkeypatch):
    mod = daily_predict
    db_path = str(tmp_path / "p.db")
    trackdb.connect(db_path).close()
    cand = mod.PredictCandidate("^GSPC", 5, "run1", 1, "a.joblib")
    monkeypatch.setattr(mod, "find_predictable_candidates", lambda conn: [cand])
    monkeypatch.setattr(mod, "run_daily_predictions", lambda candidates, db_path=None, on_item=None: mod.RunSummary())

    def failing(path=None):
        raise RuntimeError("boum")
    monkeypatch.setattr(mod, "run_autopilots", failing)

    assert mod.main(["--db-path", db_path, "--no-drift"]) == 0              # le code de sortie reste celui des prédictions


def test_main_predicts_what_the_funds_need_then_runs_their_cycle_then_the_rest(tmp_path, monkeypatch):
    mod = daily_predict
    db_path = str(tmp_path / "p.db")
    trackdb.connect(db_path).close()
    needed, other = mod.PredictCandidate("AAA", 1, "run_a", 1, "a.joblib"), mod.PredictCandidate("BBB", 5, "run_b", 2, "b.joblib")
    events: list = []
    monkeypatch.setattr(mod, "find_predictable_candidates", lambda conn: [other, needed])
    monkeypatch.setattr(mod, "split_for_funds", lambda candidates, db_path=None: ([needed], [other]))
    monkeypatch.setattr(mod, "run_daily_predictions", lambda candidates, db_path=None, on_item=None: (
        events.append(("predictions", [c.target for c in candidates])), mod.RunSummary())[1])
    monkeypatch.setattr(mod, "run_autopilots", lambda path=None: events.append("autopilot") or [])

    code = mod.main(["--db-path", db_path, "--no-drift"])

    assert code == 0 and events == [("predictions", ["AAA"]), "autopilot", ("predictions", ["BBB"])]


def test_main_exit_code_counts_the_failures_of_both_batches(tmp_path, monkeypatch):
    mod = daily_predict
    db_path = str(tmp_path / "p.db")
    trackdb.connect(db_path).close()
    first, rest = mod.PredictCandidate("AAA", 1, "run_a", 1, "a.joblib"), mod.PredictCandidate("BBB", 5, "run_b", 2, "b.joblib")
    monkeypatch.setattr(mod, "find_predictable_candidates", lambda conn: [first, rest])
    monkeypatch.setattr(mod, "split_for_funds", lambda candidates, db_path=None: ([first], [rest]))
    monkeypatch.setattr(mod, "run_autopilots", lambda path=None: [])

    def fake(candidates, db_path=None, on_item=None):
        summary = mod.RunSummary()
        summary.add(mod.PredictOutcome(candidate=candidates[0], ok=candidates[0].target != "BBB", error="x"))      # le second lot échoue
        return summary
    monkeypatch.setattr(mod, "run_daily_predictions", fake)

    assert mod.main(["--db-path", db_path, "--no-drift"]) == 1


def _two_batches(tmp_path, monkeypatch):
    mod = daily_predict
    db_path = str(tmp_path / "p.db")
    trackdb.connect(db_path).close()
    needed, other = mod.PredictCandidate("AAA", 1, "run_a", 1, "a.joblib"), mod.PredictCandidate("BBB", 5, "run_b", 2, "b.joblib")
    events: list = []
    monkeypatch.setattr(mod, "find_predictable_candidates", lambda conn: [other, needed])
    monkeypatch.setattr(mod, "split_for_funds", lambda candidates, db_path=None: ([needed], [other]))
    monkeypatch.setattr(mod, "run_daily_predictions", lambda candidates, db_path=None, on_item=None, once_per_close=None: (
        events.append(("predictions", [c.target for c in candidates])), mod.RunSummary())[1])
    monkeypatch.setattr(mod, "run_autopilots", lambda path=None: events.append("autopilot") or [])
    monkeypatch.setattr(mod, "remeasure_stale_drift", lambda *a, **k: events.append("drift") or {
        "measured": 0, "failed": 0, "skipped_fresh": 0, "deferred": 0})
    return mod, db_path, events


def test_funds_only_stops_after_the_fund_cycle(tmp_path, monkeypatch):
    mod, db_path, events = _two_batches(tmp_path, monkeypatch)

    assert mod.main(["--db-path", db_path, "--funds-only"]) == 0

    assert events == [("predictions", ["AAA"]), "autopilot"]                      # ni le reste, ni la dérive


def test_the_funds_stamp_is_written_only_when_the_fund_cycle_completed(tmp_path, monkeypatch):
    """La tâche de nuit relance une fois la phase des fonds si ce marqueur manque (phase interrompue avant le cycle, 21/11)."""
    import datetime as dt
    import json

    mod, db_path, _events = _two_batches(tmp_path, monkeypatch)
    stamp = tmp_path / "funds-cycle.json"

    assert mod.main(["--db-path", db_path, "--funds-only", "--funds-stamp", str(stamp)]) == 0
    written = json.loads(stamp.read_text(encoding="utf-8"))
    assert written["day"] == dt.datetime.now().astimezone().date().isoformat() and written["pid"] > 0

    stamp.unlink()

    def failing(path=None):
        raise RuntimeError("boum")
    monkeypatch.setattr(mod, "run_autopilots", failing)
    mod.main(["--db-path", db_path, "--funds-only", "--funds-stamp", str(stamp)])
    assert not stamp.exists()                                                     # cycle en échec : pas de marqueur


def test_skip_funds_predicts_only_the_rest_without_a_fund_cycle(tmp_path, monkeypatch):
    mod, db_path, events = _two_batches(tmp_path, monkeypatch)

    assert mod.main(["--db-path", db_path, "--skip-funds"]) == 0

    assert events == [("predictions", ["BBB"]), "drift"]                          # le cycle a déjà eu lieu : il ne se relance pas


def test_funds_only_and_skip_funds_exclude_each_other(tmp_path, monkeypatch):
    mod, db_path, _ = _two_batches(tmp_path, monkeypatch)

    with pytest.raises(SystemExit):
        mod.main(["--db-path", db_path, "--funds-only", "--skip-funds"])


# --- une passe complète par jour : la nuit ne refait pas ce que l'app vient de faire (2026-11-20) ----------------------

def _app_finished_a_pass(hours_ago: float = 3) -> None:
    import datetime as dt

    from patrick.live import refresh as live_refresh

    finished = (dt.datetime.now(dt.UTC) - dt.timedelta(hours=hours_ago)).isoformat()
    live_refresh.pass_state_path().write_text(json.dumps(
        {"running": False, "finished_at": finished, "finished_source": "app", "total": 2, "done": 2}), encoding="utf-8")


def test_the_night_skips_the_predictions_the_app_just_made_but_still_runs_the_fund_cycle_and_the_rest(tmp_path, monkeypatch, capsys):
    mod, db_path, events = _two_batches(tmp_path, monkeypatch)
    mark_up_to_date(db_path, "run_a", "run_b")
    _app_finished_a_pass()

    assert mod.main(["--db-path", db_path]) == 0

    assert events == ["autopilot", "drift"]
    assert "Prédictions non refaites" in capsys.readouterr().out


def test_the_night_predicts_again_after_a_recent_app_pass_when_a_market_closed_since(tmp_path, monkeypatch):
    """ADR 0049 : une passe de l'app finie à 17 h ne dispense pas la nuit de calculer les clôtures du soir."""
    mod, db_path, events = _two_batches(tmp_path, monkeypatch)
    mark_up_to_date(db_path, "run_a")                                            # run_b n'a pas la dernière clôture
    _app_finished_a_pass()

    assert mod.main(["--db-path", db_path]) == 0

    assert events == [("predictions", ["AAA"]), "autopilot", ("predictions", ["BBB"]), "drift"]


def test_force_predictions_redoes_them_despite_a_recent_pass(tmp_path, monkeypatch):
    mod, db_path, events = _two_batches(tmp_path, monkeypatch)
    _app_finished_a_pass()

    assert mod.main(["--db-path", db_path, "--force-predictions"]) == 0

    assert events == [("predictions", ["AAA"]), "autopilot", ("predictions", ["BBB"]), "drift"]


def test_an_old_app_pass_does_not_stop_the_night_and_the_night_leaves_its_marker(tmp_path, monkeypatch):
    from patrick.live import refresh as live_refresh

    mod, db_path, events = _two_batches(tmp_path, monkeypatch)
    _app_finished_a_pass(hours_ago=20)

    assert mod.main(["--db-path", db_path]) == 0

    marker = live_refresh.read_pass_state()
    assert events == [("predictions", ["AAA"]), "autopilot", ("predictions", ["BBB"]), "drift"]
    assert marker["running"] is False and marker["finished_source"] == "nightly" and marker["total"] == 2
    assert live_refresh.recent_pass() is not None                                # l'app lancée ce matin ne refera pas la passe


def test_the_halves_of_a_pass_are_always_made_and_never_mark_a_complete_pass(tmp_path, monkeypatch):
    from patrick.live import refresh as live_refresh

    mod, db_path, events = _two_batches(tmp_path, monkeypatch)
    _app_finished_a_pass()
    before = live_refresh.read_pass_state()

    assert mod.main(["--db-path", db_path, "--funds-only"]) == 0
    assert mod.main(["--db-path", db_path, "--skip-funds"]) == 0

    assert events == [("predictions", ["AAA"]), "autopilot", ("predictions", ["BBB"]), "drift"]
    assert live_refresh.read_pass_state() == before


def test_a_disk_full_night_is_not_marked_as_a_complete_pass(tmp_path, monkeypatch):
    from patrick.live import refresh as live_refresh

    mod, db_path, _ = _two_batches(tmp_path, monkeypatch)
    monkeypatch.setattr(mod, "run_daily_predictions", lambda candidates, db_path=None, on_item=None: mod.RunSummary(aborted="Disque plein"))

    assert mod.main(["--db-path", db_path]) == mod.EXIT_DISK_FULL

    assert "finished_at" not in live_refresh.read_pass_state() and live_refresh.read_pass_state()["running"] is False


# ------------------------------------------------------------------
# 18/12/2026 : la passe du 14/12 a duré jusqu'au 18/12 et Windows a refusé trois nuits (ni sauvegarde ni cycle des fonds). Heure limite,
# et les modèles les plus en retard d'abord : ce qui n'a pas été fait passe en tête la nuit suivante.
# ------------------------------------------------------------------

def test_the_pass_stops_cleanly_at_the_time_limit():
    import datetime as dt
    limit = dt.datetime(2026, 12, 19, 21, 30, tzinfo=dt.UTC)
    times = iter([limit - dt.timedelta(minutes=2), limit - dt.timedelta(minutes=1), limit])
    calls = []

    def fake(run_id, db_path=None):
        calls.append(run_id)
        return {"y_pred": 1}

    summary = daily_predict.run_daily_predictions([_candidate("^A", 1, "a"), _candidate("^B", 1, "b"), _candidate("^C", 1, "c")],
                                                    predict_live_fn=fake, stop_at=limit, clock=lambda: next(times))
    assert calls == ["a", "b"] and len(summary.successes) == 2 and not summary.failures
    assert summary.stopped and "1 prédiction(s) reportée(s)" in summary.stopped and summary.aborted is None


def test_the_stalest_series_go_first_and_a_series_keeps_its_models_together(tmp_path):
    db_path = str(tmp_path / "p.db")
    conn = trackdb.connect(db_path)
    trials = {}
    for run_id, target, horizon in (("a1", "AAA", 1), ("a5", "AAA", 5), ("av", "AAA__val", 1), ("b1", "BBB", 1), ("c1", "CCC", 1)):
        trials[run_id] = _make_run_with_trial(conn, run_id, target, horizon)
    for run_id, ts in (("a1", "2026-12-17"), ("a5", "2026-12-17"), ("av", "2026-12-17"), ("b1", "2026-12-14")):   # CCC : jamais prédit
        conn.execute("INSERT INTO prediction (trial_id, ts, split, y_pred) VALUES (?, ?, 'live', 1)", (trials[run_id], ts))
    conn.commit()
    conn.close()
    cands = [daily_predict.PredictCandidate(t, h, r, trials[r], "x") for r, t, h in
             (("a1", "AAA", 1), ("a5", "AAA", 5), ("av", "AAA__val", 1), ("b1", "BBB", 1), ("c1", "CCC", 1))]

    ordered = daily_predict.order_stalest_first(cands, db_path)

    assert [c.run_id for c in ordered] == ["c1", "b1", "a1", "a5", "av"]


def test_the_night_bounds_the_other_predictions_and_orders_them_stalest_first(tmp_path, monkeypatch):
    mod = daily_predict
    db_path = str(tmp_path / "p.db")
    trackdb.connect(db_path).close()
    fresh, stale = mod.PredictCandidate("AAA", 1, "run_a", 1, "a.joblib"), mod.PredictCandidate("BBB", 5, "run_b", 2, "b.joblib")
    seen: dict = {}
    fund = mod.PredictCandidate("FFF", 1, "run_f", 3, "f.joblib")
    monkeypatch.setattr(mod, "find_predictable_candidates", lambda conn: [fund, fresh, stale])
    monkeypatch.setattr(mod, "split_for_funds", lambda candidates, db_path=None: ([fund], [fresh, stale]))
    monkeypatch.setattr(mod, "order_stalest_first", lambda candidates, db_path=None: list(reversed(candidates)))

    def fake(candidates, db_path=None, on_item=None, stop_at=None):
        seen.update(order=[c.target for c in candidates], stop_at=stop_at)
        return mod.RunSummary(stopped="Heure limite atteinte")
    monkeypatch.setattr(mod, "run_daily_predictions", fake)

    code = mod.main(["--db-path", db_path, "--no-drift", "--skip-funds", "--stop-at", "2026-12-19T21:30:00+01:00"])

    assert code == 0 and seen["order"] == ["BBB", "AAA"]
    assert seen["stop_at"].isoformat() == "2026-12-19T21:30:00+01:00"


# --- ADR 0049 : un calcul par modèle après chaque clôture ----------------------------------------------------------------

def test_force_predictions_recomputes_everything_in_each_half_of_the_night(tmp_path, monkeypatch):
    mod, db_path, _ = _two_batches(tmp_path, monkeypatch)
    asked = []
    monkeypatch.setattr(mod, "run_daily_predictions", lambda candidates, **k: asked.append(k.get("once_per_close")) or mod.RunSummary())

    for half in ("--funds-only", "--skip-funds"):
        mod.main(["--db-path", db_path, half])
        mod.main(["--db-path", db_path, half, "--force-predictions"])

    assert asked == [None, False, None, False]                                   # None : la règle par défaut, un calcul par clôture


def test_the_summary_tells_how_many_models_were_already_up_to_date(capsys):
    done = daily_predict.PredictOutcome(_candidate("^A", 1, "a"), False, skipped=True, up_to_date=True)
    daily_predict.print_summary(daily_predict.RunSummary(outcomes=[done, daily_predict.PredictOutcome(_candidate("^B", 1, "b"), True, detail={})]))
    out = capsys.readouterr().out
    assert "1 succès / 0 échec(s) sur 2" in out and "1 déjà calculé(s) depuis la dernière clôture" in out
