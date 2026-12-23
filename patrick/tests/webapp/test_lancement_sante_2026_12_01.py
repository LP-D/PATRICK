"""Demandes du 01/12/2026 : jauge « Avancement » tirée du temps restant, galerie de profils réduite, runs conseillés en liste roulante de 50,
lignes « À faire » qui ne comptent que ce qui attend une action, contrôles de /sante corrigés, journal technique allégé."""
from __future__ import annotations

import json
import warnings

import numpy as np
import pandas as pd
import pytest

from patrick.config import dl_profiles, training_profiles
from patrick.tracking import db, health
from patrick.tracking import home as trackhome
from patrick.tracking import jobs as jobs_db
from patrick.webapp import forms, launch_batches, run_manager


def _cfg(target: str, horizons=(1,), **extra) -> dict:
    cfg = forms.default_config_dict()
    cfg["objective"].update(target_symbol=target, horizons=list(horizons))
    cfg.update(extra)
    return cfg


def _run(conn, run_id: str, target: str, horizon: int, status: str = "done", started: str | None = None) -> None:
    db.create_run(conn, run_id, target, horizon, "snap", json.dumps(_cfg(target, (horizon,))), "c", "s", 42)
    if status != "running":
        db.finish_run(conn, run_id, status=status, n_trials=1, error="interrupted: the worker died" if status == "failed" else None)
    if started:
        conn.execute("UPDATE run SET started_at = ?, finished_at = ? WHERE run_id = ?", (started, started, run_id))
        conn.commit()


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "p.db"))
    connection = db.connect(str(tmp_path / "p.db"))
    db.upsert_snapshot(connection, "snap", "h", None, None, None)
    yield connection
    connection.close()


# --------------------------------------------------------------------------- jauge « Avancement »

def test_the_gauge_follows_the_time_left_not_the_folds():
    # FCHI_11 : 13 min écoulées, 11 évaluations sur 78 ; un reste de 80 min donne 14 %, pas 14 % puis 100 % d'un coup
    out = run_manager.progress_percent("running", 13 * 60, 80 * 60, 11, 78)
    assert out == {"progress_pct": pytest.approx(100 * 13 / 93, abs=0.01), "progress_basis": "time"}
    assert run_manager.progress_percent("running", 3600, 0, 78, 78)["progress_pct"] == run_manager.PROGRESS_RUNNING_CAP
    assert run_manager.progress_percent("running", 60, None, 3, 10) == {"progress_pct": 30.0, "progress_basis": "evaluations"}
    assert run_manager.progress_percent("running", 60, None, 0, 10) == {"progress_pct": None, "progress_basis": None}
    assert run_manager.progress_percent("done", 60, None, 0, 0)["progress_pct"] == 100.0
    assert run_manager.progress_percent("queued", 0, None, 0, 0)["progress_pct"] is None


# --------------------------------------------------------------------------- profils

def test_the_gallery_keeps_the_five_steps_in_order_and_old_profiles_still_resolve():
    shown = [p.key for p in training_profiles.gallery(training_profiles.PROFILES, training_profiles.GALLERY)]
    assert shown[:5] == ["quick", "standard", "regimes", "deep", "max"]
    assert all(training_profiles.get(k) is not None for k in training_profiles.GALLERY)
    assert training_profiles.get("robust") is not None                  # anciens liens `?profile=robust`, runs passés reconnus
    assert set(dl_profiles.GALLERY) <= set(dl_profiles.BY_KEY)


def test_each_shown_profile_says_its_time_per_horizon():
    from patrick.webapp.i18n.core import STRINGS

    for key in (*training_profiles.GALLERY, *dl_profiles.GALLERY):
        fr = STRINGS[f"prof_{key}_desc"]["fr"]
        assert "par horizon" in fr and len(fr) <= 150, key


# --------------------------------------------------------------------------- runs conseillés : liste roulante

def _item(target, value, relaunched=0, result=0.55):
    return {"target": target, "value": value, "score": 50, "relaunched": relaunched, "result": result}


def test_the_rolling_list_puts_never_relaunched_targets_first_and_revisits_the_worst_twice_as_often():
    items = [_item("A", 9.0, relaunched=1), _item("B", 1.0), _item("C", 5.0, relaunched=1, result=0.47), _item("D", 4.0, relaunched=2)]
    launch_batches.mark_worst(items)
    assert [i["target"] for i in items if i["worst"]] == ["C"]
    ranked = [i["target"] for i in sorted(items, key=launch_batches.rolling_order)]
    assert ranked == ["C", "B", "A", "D"]           # C : pire résultat, une relance compte pour moitié ; B jamais relancée ; puis A, D


def test_nobody_is_worst_when_every_target_has_a_signal():
    items = [_item(t, 1.0, result=0.60 + i / 100) for i, t in enumerate("ABCDE")]
    launch_batches.mark_worst(items)
    assert not any(i["worst"] for i in items)


def test_relaunch_history_counts_per_target_and_remembers_a_lost_idea(conn):
    _run(conn, "p1", "^VIX", 5)
    conn.execute("INSERT INTO relaunch_log(job_id, parent_run_id, suggestion_key, source, created_at) VALUES ('j1', 'p1', 'overfit', 'batch', '2026-11-24 10:00:00')")
    conn.execute("INSERT INTO relaunch_log(job_id, parent_run_id, suggestion_key, source, created_at) VALUES ('j2', 'p1', 'seed_check', 'batch', '2026-11-25 10:00:00')")
    conn.execute("INSERT INTO duel_outcome(job_id, run_id, target, horizon, decision) VALUES ('j2', 'x', '^VIX', 5, 'champion_wins')")
    conn.commit()
    past = launch_batches.relaunch_history(conn)
    assert past["^VIX"]["n"] == 2 and past["^VIX"]["last_key"] == "seed_check" and past["^VIX"]["last_lost"] is True


def test_a_lost_idea_stays_out_until_a_champion_it_faced_is_replaced(conn):
    _run(conn, "p1", "^VIX", 5)
    for job, key in (("j1", "overfit"), ("j2", "seed_check")):
        conn.execute("INSERT INTO relaunch_log(job_id, parent_run_id, suggestion_key, source, created_at) VALUES (?, 'p1', ?, 'batch', '2026-11-24 10:00:00')",
                     (job, key))
        conn.execute("INSERT INTO duel_outcome(job_id, run_id, target, horizon, decision, decided_at) "
                     "VALUES (?, 'x', '^VIX', 5, 'champion_wins', '2026-11-28 10:00:00')", (job,))

    def champion(horizon: int, promoted_at: str) -> None:
        conn.execute("INSERT OR REPLACE INTO champion(target, horizon, run_id, trial_id, promoted_at, reason) VALUES ('^VIX', ?, 'p1', 1, ?, 'won_duel')",
                     (horizon, promoted_at))
        conn.commit()

    champion(5, "2026-11-26 10:00:00")          # promu après le lancement des jobs, mais avant les duels : c'est bien lui qui les a battus
    champion(1, "2026-12-05 10:00:00")          # un autre horizon, jamais disputé par ces jobs
    assert launch_batches.relaunch_history(conn)["^VIX"]["failed"] == {"overfit", "seed_check"}
    champion(5, "2026-12-05 10:00:00")          # nouveau champion : les idées redeviennent essayables
    assert launch_batches.relaunch_history(conn)["^VIX"]["failed"] == set()


def test_the_batch_never_relaunches_a_cpcv_confirmation_nor_the_idea_that_just_lost():
    S = type("S", (), {})

    def s(key):
        o = S()
        o.key, o.available, o.manual = key, True, False
        return o
    advice = {"suggestions": [s("confirm_cpcv"), s("overfit"), s("seed_check")]}
    assert launch_batches.best_suggestion(advice).key == "confirm_cpcv"                     # la page du run la propose toujours
    assert launch_batches.best_suggestion(advice, exclude=launch_batches.NOT_IN_BATCH).key == "overfit"
    assert launch_batches.best_suggestion(advice, exclude=launch_batches.NOT_IN_BATCH | {"overfit"}).key == "seed_check"
    assert launch_batches.best_suggestion(advice, key="confirm_cpcv").key == "confirm_cpcv"   # une clé demandée explicitement reste lançable


# --------------------------------------------------------------------------- lignes « À faire »

def test_a_failure_redone_since_or_already_queued_no_longer_needs_action(conn):
    _run(conn, "LRCX_10_h1_a", "LRCX", 1, "failed", started="2026-11-21 23:01:00")
    _run(conn, "LRCX_10_h2_b", "LRCX", 2, "failed", started="2026-11-21 23:01:00")
    _run(conn, "LRCX_10_h3_c", "LRCX", 3, "failed", started="2026-11-21 23:01:00")
    _run(conn, "LRCX_12_h1_d", "LRCX", 1, "done", started="2026-11-25 10:00:00")         # h1 refait depuis
    jobs_db.enqueue_job(conn, json.dumps(_cfg("LRCX", (2,))))                               # h2 déjà relancé
    failures = [{"id": r, "target": "LRCX", "kind": "orphaned", "at": "2026-11-21 23:01"} for r in ("LRCX_10_h1_a", "LRCX_10_h2_b", "LRCX_10_h3_c")]
    left = trackhome.unresolved_failures(conn, failures)
    assert [f["id"] for f in left] == ["LRCX_10_h3_c"]


def test_a_reinforcement_failure_is_resolved_by_a_later_rl_run_of_the_target(conn):
    job = jobs_db.enqueue_job(conn, json.dumps({"kind": "rl", "objective": {"target_symbol": "AF.PA"}}))
    conn.execute("UPDATE job SET status = 'error', finished_at = '2026-11-18 01:13:00' WHERE job_id = ?", (job,))
    conn.commit()
    failure = [{"id": job, "target": "AF.PA", "kind": "negative_price", "at": "2026-11-18 01:13"}]
    assert len(trackhome.unresolved_failures(conn, failure)) == 1
    later = jobs_db.enqueue_job(conn, json.dumps({"kind": "rl", "objective": {"target_symbol": "AF.PA"}}))
    assert trackhome.unresolved_failures(conn, failure) == []                              # relancé (en file)
    conn.execute("UPDATE job SET status = 'done', finished_at = '2026-12-02 10:00:00' WHERE job_id = ?", (later,))
    conn.commit()
    assert trackhome.unresolved_failures(conn, failure) == []                              # refait


def test_only_suspect_runs_that_still_matter_are_counted():
    macro = {"run_id": "m", "target": "DGS10", "horizon": 5, "status": "done", "suspect": "cible macro (FRED) retirée : x", "started_at": "2026-10-01"}
    old = {"run_id": "o", "target": "^VIX", "horizon": 5, "status": "done", "suspect": "F1_dir 1.00 ≥ 0.80", "started_at": "2026-10-01"}
    sane = {"run_id": "s", "target": "^VIX", "horizon": 5, "status": "done", "suspect": None, "started_at": "2026-11-01"}
    live = {"run_id": "l", "target": "GC=F", "horizon": 1, "status": "done", "suspect": "AUC_dir 0.90 ≥ 0.85", "started_at": "2026-10-01"}
    queued = {"run_id": "q", "target": "SI=F", "horizon": 3, "status": "done", "suspect": "AUC_dir 0.90 ≥ 0.85", "started_at": "2026-10-01"}
    pending = {"pairs": {("SI=F", 3)}, "rl": set()}
    assert [r["run_id"] for r in trackhome.actionable_suspects([macro, old, sane, live, queued], pending)] == ["l"]


# --------------------------------------------------------------------------- /sante

def test_a_task_without_a_next_run_is_listed_but_not_judged():
    assert health._is_recurring({"next_run": "01/12/2026 23:00:00"}) and not health._is_recurring({"next_run": "N/A"})


def test_a_heartbeat_written_during_the_checks_is_never_in_the_future(conn, monkeypatch):
    from datetime import UTC, datetime, timedelta

    now = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    conn.execute("INSERT OR REPLACE INTO worker_heartbeat (id, pid, updated_at) VALUES (1, 1234, ?)",
                 ((now + timedelta(seconds=24)).strftime("%Y-%m-%d %H:%M:%S"),))
    jobs_db.enqueue_job(conn, json.dumps(_cfg("^VIX")))
    monkeypatch.setattr(health.jobs_db, "worker_is_alive", lambda _conn: True)
    item = health._worker(conn, now)
    assert item["value"] == 0.0 and item["status"] == "ok"


# --------------------------------------------------------------------------- journal technique et prédictions du jour

def test_egarch_on_a_series_without_train_history_is_silent_nan(capsys):
    from patrick.features import vol_models

    idx = pd.bdate_range("2015-01-01", periods=400)
    series = pd.Series(np.r_[np.full(300, np.nan), 100 * np.exp(np.cumsum(np.random.default_rng(0).normal(0, 0.01, 100)))], index=idx)
    out = vol_models.egarch_conditional_vol(series, fit_end_idx=200)
    assert out.isna().all() and "[WARN]" not in capsys.readouterr().out


def test_library_noise_is_filtered_and_children_inherit_it(monkeypatch):
    from patrick.core import noise

    monkeypatch.setattr(noise, "_installed", False)
    monkeypatch.setenv("PYTHONWARNINGS", "")
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        noise.install()
        warnings.warn("Setting the shape on a NumPy array has been deprecated in NumPy 2.5.", DeprecationWarning, stacklevel=1)
        warnings.warn("something real", UserWarning, stacklevel=1)
    assert [str(w.message) for w in caught] == ["something real"]
    import os
    assert "Setting the shape on a NumPy array" in os.environ["PYTHONWARNINGS"]


def test_a_champion_replaced_during_the_pass_is_skipped_not_failed():
    from patrick.live import refresh

    cand = refresh.PredictCandidate(target="GD", horizon=2, run_id="gone", trial_id=1, artifact_path="x")

    def predict(run_id, db_path=None):
        raise ValueError(f"Run not found: {run_id}")
    summary = refresh.run_daily_predictions([cand], predict_live_fn=predict)
    assert summary.failures == [] and summary.successes == [] and summary.outcomes[0].skipped


def test_drift_is_measured_once_a_week_from_the_pool_the_prediction_built(conn):
    from patrick.live import drift_measure

    rng = np.random.default_rng(1)
    pool = pd.DataFrame({"f1": rng.normal(size=60), "f2": rng.normal(size=60)}, index=pd.bdate_range("2026-09-01", periods=60))
    from patrick.validation import drift

    db.save_drift_reference(conn, "^VIX", 5, "f1", drift.decile_reference(rng.normal(size=500)))
    assert drift_measure.record_if_due(conn, "^VIX", 5, pool, ["f1", "f2"]) == 1           # f2 n'a pas de référence
    assert drift_measure.record_if_due(conn, "^VIX", 5, pool, ["f1", "f2"]) is None        # déjà mesurée cette semaine
    assert conn.execute("SELECT COUNT(*) FROM drift_psi_history WHERE symbol = '^VIX'").fetchone()[0] == 1


def test_two_lines_that_would_relaunch_the_same_target_and_horizons_are_one():
    from patrick.webapp import todo_actions

    a = todo_actions._item("BSX_1_h1_x", state="todo", target="BSX", horizons=(1, 2), n_runs=2, factor=1.0)
    b = todo_actions._item("BSX_4_h1_y", state="todo", target="BSX", horizons=(1, 2), n_runs=3, factor=1.0)
    c = todo_actions._item("BSX_7_h20_z", state="todo", target="BSX", horizons=(20,), factor=1.0)
    group = todo_actions._group("derived_target", [a, b, c], True)
    assert [i["source"] for i in group["lines"]] == ["BSX_1_h1_x", "BSX_7_h20_z"] and group["lines"][0]["n_runs"] == 5
