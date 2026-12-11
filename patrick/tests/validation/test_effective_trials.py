"""I40, A7 (200 idées, 2026-12-08) : nombre effectif d'essais (grappes ONC, Li et Ji) et son emploi dans Sidak et le DSR."""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from patrick.tracking import db as trackdb
from patrick.tracking import stats as trackstats
from patrick.validation import effective_trials as et


def _groups(n_trials: int, n_groups: int, noise: float, seed: int = 0, n_obs: int = 400) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    base = rng.normal(size=(n_obs, n_groups))
    return pd.DataFrame({f"t{i}": base[:, i % n_groups] + noise * rng.normal(size=n_obs) for i in range(n_trials)})


def test_independent_trials_count_one_each():
    out = et.effective_trials(pd.DataFrame(np.random.default_rng(1).normal(size=(400, 15))))
    assert out == {"n": 15, "onc": 15, "li_ji": pytest.approx(15.0, abs=1e-6)}


def test_identical_trials_are_a_single_bet():
    out = et.effective_trials(_groups(12, 1, 0.0))
    assert out["onc"] == 1 and out["li_ji"] == pytest.approx(1.0)


def test_clusters_of_near_copies_are_found():
    out = et.effective_trials(_groups(40, 4, 0.1))
    assert out["onc"] == 4
    assert 4 <= out["li_ji"] < 40


def test_one_strongly_correlated_block_is_one_cluster():
    assert et.effective_trials(_groups(25, 1, 0.5))["onc"] == 1


def test_a_pair_without_common_dates_counts_as_independent():
    frame = pd.DataFrame({"a": [*np.arange(50.0), *[np.nan] * 50], "b": [*[np.nan] * 50, *np.arange(50.0)]})
    assert et.correlation(frame)[0, 1] == 0.0


def test_too_many_trials_are_sampled_and_scaled_conservatively():
    out = et.effective_trials(_groups(60, 3, 0.1), max_trials=30)
    assert out["n"] == 60 and out["onc"] == 6          # 3 grappes sur l'échantillon de 30, ramenées à 60 essais


def _run_with_scan(conn, run_id, frame: pd.DataFrame, target="^A", horizon=5):
    trackdb.upsert_snapshot(conn, "snap", "h", 0, 0, None)
    trackdb.create_run(conn, run_id, target=target, horizon=horizon, snapshot_id="snap",
                       config_json=json.dumps({"validation": {"scheme": "walkforward"}}), config_hash="c", git_sha="g", seed=42)
    dates = [d.strftime("%Y-%m-%d") for d in pd.bdate_range("2020-01-01", periods=len(frame))]
    for col in frame.columns:
        tid = trackdb.create_trial(conn, run_id, "GLOBAL", f"algo_{col}", "none", 5, "shap")
        p = 1 / (1 + np.exp(-frame[col].to_numpy()))
        trackdb.add_predictions(conn, tid, fold_index=1, split="test", ts=dates, y_true=[0] * len(dates), y_pred=[0] * len(dates),
                                y_proba=p, p_up=p)
    trackdb.finish_run(conn, run_id, status="done")


def test_effective_cumulative_trials_scales_the_registry_count_by_the_runs_clusters(conn):
    _run_with_scan(conn, "r1", _groups(20, 2, 0.05))
    trackdb.register_trials(conn, "^A", 5, "optuna", 80, run_id="r1")        # + les 20 essais du scan, inscrits à leur création
    out = trackstats.effective_cumulative_trials(conn, "^A", 5, "r1")
    assert out["raw"] == 100 and out["run_trials"] == 20 and out["run_clusters"] == 2
    assert out["effective"] == int(np.ceil(100 * out["li_ji"] / 20)) and out["effective"] < 100


def test_without_scan_predictions_the_raw_count_is_kept(conn):
    trackdb.upsert_snapshot(conn, "snap", "h", 0, 0, None)
    trackdb.create_run(conn, "r0", target="^B", horizon=5, snapshot_id="snap", config_json="{}", config_hash="c", git_sha="g", seed=1)
    trackdb.register_trials(conn, "^B", 5, "scan", 7, run_id="r0")
    assert trackstats.effective_cumulative_trials(conn, "^B", 5, "r0") == {
        "raw": 7, "effective": 7, "ratio": None, "run_trials": None, "run_clusters": None, "li_ji": None}


def _dm_run(conn, run_id, target, p_value, p_up=None, horizon=5):
    trackdb.upsert_snapshot(conn, "snap", "h", 0, 0, None)
    trackdb.create_run(conn, run_id, target=target, horizon=horizon, snapshot_id="snap",
                       config_json=json.dumps({"validation": {"scheme": "walkforward"}}), config_hash="c", git_sha="g", seed=42)
    if p_up is not None:
        tid = trackdb.create_trial(conn, run_id, "GLOBAL", "XGBoost", "none", 5, "shap")
        conn.execute("UPDATE trial SET is_best = 1 WHERE trial_id = ?", (tid,))
        dates = [d.strftime("%Y-%m-%d") for d in pd.bdate_range("2024-01-01", periods=len(p_up))]
        trackdb.add_predictions(conn, tid, fold_index=0, split="holdout", ts=dates, y_true=[0] * len(dates),
                                y_pred=[0] * len(dates), y_proba=p_up, p_up=p_up)
    trackdb.finish_run(conn, run_id, status="done")
    trackdb.save_dm_result(conn, run_id, {"baseline": "BASELINE_persistence", "dm_stat": -2.0, "p_value": p_value},
                           kind="class_specific", sample="holdout")


def test_sidak_uses_the_effective_number_of_runs_of_a_target(conn):
    """A7 : trois runs d'une cible aux prédictions holdout identiques sont UN pari ; Sidak ne les multiplie plus par trois."""
    p_up = np.random.default_rng(3).uniform(0.3, 0.7, 120)
    for i, h in enumerate((1, 5, 10)):
        _dm_run(conn, f"r{i}", "^A", 0.03, p_up=p_up, horizon=h)
    eff = trackstats.fdr_across_targets(conn, alpha=0.10, test="zero_one")["results"]["^A"]
    raw = trackstats.fdr_across_targets(conn, alpha=0.10, test="zero_one", sidak="raw")["results"]["^A"]
    assert eff["k_effective"] == pytest.approx(1.0)
    assert eff["p_value"] == pytest.approx(0.015)                   # p unilatéral, sans multiplication
    assert raw["p_value"] == pytest.approx(1 - (1 - 0.015) ** 3) and raw["k_effective"] is None


def test_runs_without_holdout_predictions_keep_the_raw_sidak(conn):
    for i in range(3):
        _dm_run(conn, f"r{i}", "^A", 0.03, horizon=(1, 5, 10)[i])
    r = trackstats.fdr_across_targets(conn, alpha=0.10, test="zero_one")["results"]["^A"]
    assert r["k_effective"] == pytest.approx(3.0)
    assert r["p_value"] == pytest.approx(1 - (1 - 0.015) ** 3)


def test_targets_out_of_reach_of_bh_are_not_measured(conn):
    for i in range(2):
        _dm_run(conn, f"r{i}", "^A", 0.6, horizon=(1, 5)[i])
    assert trackstats.fdr_across_targets(conn, alpha=0.10, test="zero_one")["results"]["^A"]["k_effective"] is None
