"""Paquet 9 des 200 idées : Giacomini-White (I6), intervalles du holdout (I13), placebo par permutation des
étiquettes en blocs (I38), longueur minimale de backtest (I39), et leur passage par la base et la page d'un run."""
from __future__ import annotations

import numpy as np
import pytest
from sklearn.metrics import roc_auc_score

from patrick.tracking import db as trackdb
from patrick.validation.diebold_mariano import diebold_mariano
from patrick.validation.giacomini_white import giacomini_white
from patrick.validation.history_length import (
    expected_max_normal,
    minimum_backtest_length,
)
from patrick.validation.metric_panel import holdout_intervals
from patrick.validation.placebo import block_permutation


def _regime_losses(rng, n, edge=0.25):
    """Pertes 0/1 : le modèle gagne en régime A et perd autant en régime B (régimes de 60 lignes) ; en moyenne, aucun avantage."""
    state = (np.arange(n) // 60) % 2
    p_a = np.where(state == 0, 0.5 - edge, 0.5 + edge)
    return (rng.random(n) < p_a).astype(float), (rng.random(n) < 0.5).astype(float)


# --- I6 : Giacomini-White --------------------------------------------------------------------------------------------------------------


def test_gw_says_untestable_rather_than_guessing():
    assert giacomini_white(np.zeros(15), np.ones(15))["untestable_reason"] == "too_few_observations"
    out = giacomini_white(np.zeros(50), np.ones(50), h=20)
    assert out["untestable_reason"] == "horizon_too_long" and np.isnan(out["p_value"])


def test_gw_holds_its_size_under_the_null():
    rng = np.random.default_rng(0)
    rejections = [giacomini_white(*(rng.random((2, 400)) < 0.5).astype(float))["p_value"] < 0.05 for _ in range(300)]
    assert np.mean(rejections) < 0.10


def test_gw_sees_a_state_dependent_edge_that_dm_misses():
    rng = np.random.default_rng(1)
    gw_hits, dm_hits = 0, 0
    for _ in range(60):
        a, b = _regime_losses(rng, 600)
        gw = giacomini_white(a, b)
        gw_hits += gw["p_value"] < 0.05
        dm_hits += diebold_mariano(a, b)["p_value"] < 0.05
        assert gw["q"] == 2 and gw["n_obs"] > 500
    assert gw_hits > 2 * dm_hits and gw_hits / 60 > 0.4
    a, b = _regime_losses(np.random.default_rng(2), 2000)
    assert giacomini_white(a, b)["slope"] > 0                          # un écart de perte récent tend à durer


def test_gw_drops_a_constant_instrument_and_counts_a_varying_one():
    rng = np.random.default_rng(3)
    a, b = (rng.random((2, 300)) < 0.5).astype(float)
    assert giacomini_white(a, b, instruments=np.ones(300))["q"] == 2
    assert giacomini_white(a, b, instruments=rng.normal(size=300))["q"] == 3


def test_gw_at_a_longer_horizon_uses_non_overlapping_rows():
    rng = np.random.default_rng(4)
    a, b = (rng.random((2, 1000)) < 0.5).astype(float)
    assert giacomini_white(a, b, h=5)["n_obs"] < 1000 // 5


# --- I13 : intervalles du holdout ------------------------------------------------------------------------------------------------------


def _holdout(rng, n, skill=0.3):
    up = rng.random(n) < 0.5
    p_up = np.clip(0.5 + skill * (up - 0.5) + rng.normal(0, 0.2, n), 0.01, 0.99)
    y_true = np.where(up, rng.choice([2, 3], n), rng.choice([0, 1], n))
    y_pred = np.where(p_up >= 0.5, 2, 1)
    return y_true, y_pred, p_up


def test_intervals_surround_the_holdout_values():
    y_true, y_pred, p_up = _holdout(np.random.default_rng(5), 400)
    out = holdout_intervals(y_true, y_pred, p_up, horizon=5)
    up = (y_true >= 2).astype(float)
    assert out["AUC_dir"]["value"] == pytest.approx(roc_auc_score(up, p_up), abs=1e-4)
    assert out["Brier_up"]["value"] == pytest.approx(np.mean((p_up - up) ** 2), abs=1e-4)
    for key in ("AUC_dir", "Brier_up", "F1_dir"):
        ci = out[key]
        assert ci["lo"] <= ci["value"] <= ci["hi"] and ci["n"] == 400


def test_intervals_narrow_with_more_rows_and_need_enough_of_them():
    rng = np.random.default_rng(6)
    small = holdout_intervals(*_holdout(rng, 100))["AUC_dir"]
    large = holdout_intervals(*_holdout(rng, 1600))["AUC_dir"]
    assert large["hi"] - large["lo"] < small["hi"] - small["lo"]
    assert holdout_intervals(*_holdout(rng, 20)) == {}


def test_too_few_independent_blocks_means_no_interval():
    y_true, y_pred, p_up = _holdout(np.random.default_rng(8), 260)
    assert holdout_intervals(y_true, y_pred, p_up, horizon=17) and holdout_intervals(y_true, y_pred, p_up, horizon=20) == {}


def _interval_coverage(h: int, skill: float, reps: int) -> dict[str, float]:
    """Part des holdouts simulés (260 séances, probabilités persistantes, rendements à h jours) dont l'intervalle contient la vraie mesure."""
    from judge_support import world

    def draw(rng, n):
        w = world(rng, n=n, h=h, b1=skill, mu=0.0)
        up = w["y"] > 0
        p = w["p1"] if skill else np.clip(0.5 + 0.12 * w["s2"], 0.01, 0.99)
        return np.where(up, 2, 1), np.where(p >= 0.5, 2, 1), p

    rng = np.random.default_rng(int(100 * skill) + h)
    truth = [holdout_intervals(*draw(rng, 40_000)) for _ in range(8)]
    truth = {k: np.mean([t[k]["value"] for t in truth]) for k in truth[0]}
    found = [holdout_intervals(*draw(rng, 260), horizon=h) for _ in range(reps)]
    return {k: float(np.mean([f[k]["lo"] <= v <= f[k]["hi"] for f in found])) for k, v in truth.items()}


@pytest.mark.parametrize("h", [1, 5, 17])
@pytest.mark.parametrize("skill", [0.0, 0.2])
def test_a_95_percent_interval_covers_about_95_percent(h, skill):
    """Le bootstrap par blocs d'avant couvrait 84 à 90 % : l'intervalle affiché sur la page d'un run ne doit plus promettre plus qu'il ne tient."""
    covered = _interval_coverage(h, skill, 600)
    assert min(covered.values()) >= 0.92, covered


def test_without_probabilities_only_the_f1_interval_remains():
    y_true, y_pred, _ = _holdout(np.random.default_rng(7), 200)
    assert set(holdout_intervals(y_true, y_pred, None)) == {"F1_dir"}


# --- I38 : placebo par permutation en blocs --------------------------------------------------------------------------------------------


def test_a_skilled_holdout_beats_its_block_permutations():
    out = block_permutation(*_holdout(np.random.default_rng(8), 400, skill=0.5), horizon=3, n_perm=200)
    assert out["block"] == 5 and out["n"] == 400
    assert out["AUC_dir"]["p_value"] < 0.01 and out["AUC_dir"]["value"] > out["AUC_dir"]["null_q95"]
    assert out["F1_dir"]["p_value"] < 0.05


def test_a_skill_less_holdout_does_not():
    rng = np.random.default_rng(9)
    p_values = []
    for _ in range(40):
        y_true, y_pred, p_up = _holdout(rng, 200, skill=0.0)
        p_values.append(block_permutation(y_true, y_pred, p_up, n_perm=100)["AUC_dir"]["p_value"])
    assert np.mean(np.asarray(p_values) < 0.05) <= 0.15                # taille proche de 5 % (40 holdouts sans talent)
    assert block_permutation(*_holdout(rng, 20)) == {}


# --- I39 : longueur minimale de backtest -----------------------------------------------------------------------------------------------


def test_minimum_backtest_length_reproduces_bailey_et_al():
    assert minimum_backtest_length(45) == pytest.approx(5.0, abs=0.1)     # 45 essais : 5 ans pour un Sharpe de 1 (article, fig. 2)
    assert minimum_backtest_length(1) == 0.0 and expected_max_normal(1) == 0.0
    assert minimum_backtest_length(10) < minimum_backtest_length(100) < minimum_backtest_length(1000)
    assert minimum_backtest_length(45, target_sharpe=2.0) == pytest.approx(minimum_backtest_length(45) / 4, abs=0.02)
    with pytest.raises(ValueError):
        minimum_backtest_length(10, target_sharpe=0)


# --- base et page d'un run -------------------------------------------------------------------------------------------------------------


def test_save_dm_result_writes_the_giacomini_white_columns(conn):
    trackdb.upsert_snapshot(conn, "snap", "h", 0, 0, None)
    trackdb.create_run(conn, "r", target="^A", horizon=5, snapshot_id="snap", config_json="{}", config_hash="c", git_sha="g", seed=1)
    dm = {"baseline": "BASELINE_persistence", "dm_stat": -1.0, "p_value": 0.2, "n_obs": 300,
          "gw": {"gw_stat": 9.1, "p_value": 0.012, "slope": 0.31}}
    trackdb.save_dm_result(conn, "r", dm, sample="holdout")
    assert conn.execute("SELECT gw_stat, gw_p_value, gw_slope FROM dm_result WHERE run_id = 'r'").fetchone() == (9.1, 0.012, 0.31)
    trackdb.save_dm_result(conn, "r", {**dm, "gw": {"gw_stat": float("nan"), "p_value": float("nan"), "slope": None}}, sample="holdout")
    assert conn.execute("SELECT gw_stat, gw_p_value, gw_slope FROM dm_result WHERE run_id = 'r'").fetchone() == (None, None, None)


def test_the_run_page_shows_the_packet_9_measures(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from patrick.config.schema import RunConfig
    from patrick.webapp.app import app

    db_path = str(tmp_path / "patrick.db")
    monkeypatch.setenv("PATRICK_DB_PATH", db_path)
    config = RunConfig.model_validate({"name": "p9", "objective": {"target_symbol": "^TEST", "horizons": [1],
                                                                    "regimes": ["GLOBAL"]}}).model_dump_json()
    conn = trackdb.connect(db_path)
    trackdb.upsert_snapshot(conn, "snap", "h", None, None, None)
    trackdb.create_run(conn, "p9", target="^TEST", horizon=1, snapshot_id="snap", config_json=config, config_hash="h", git_sha="s",
                       seed=1)
    trackdb.finish_run(conn, "p9", status="done")
    tid = trackdb.create_trial(conn, "p9", "GLOBAL", "XGBoost", "SMOTE", 3, "shap")
    trackdb.add_fold_metrics(conn, tid, 1, "test", {"F1_dir": 0.55})
    trackdb.mark_best_trial(conn, tid)
    days = [str(d) + " 00:00:00" for d in np.arange(np.datetime64("2025-01-01"), np.datetime64("2025-01-01") + np.timedelta64(300, "D"))]
    rng = np.random.default_rng(10)
    y_true, y_pred, p_up = _holdout(rng, 300, skill=0.5)
    trackdb.add_predictions(conn, tid, 0, "holdout", days, y_true.astype(float), y_pred.astype(float), p_up=list(p_up))
    test_days = [str(d) + " 00:00:00" for d in np.arange(np.datetime64("2022-01-01"), np.datetime64("2024-12-31"), np.timedelta64(7, "D"))]
    yt, yp, pu = _holdout(rng, len(test_days))
    trackdb.add_predictions(conn, tid, 1, "test", test_days, yt.astype(float), yp.astype(float), p_up=list(pu))
    trackdb.save_dm_result(conn, "p9", {"baseline": "BASELINE_persistence", "dm_stat": -1.0, "p_value": 0.3, "n_obs": 300,
                                        "gw": {"gw_stat": 12.0, "p_value": 0.004, "slope": 0.2}}, sample="holdout")
    conn.close()

    html = TestClient(app).get("/runs/p9/detail").text
    for label in ("Giacomini-White", "p = 0.0040", "Holdout : intervalle à 95 %", "Holdout : placebo par permutation",
                  "Historique minimal (MinBTL)"):
        assert label in html, label
    conn = trackdb.connect(db_path)
    conn.execute("UPDATE run SET horizon = 60")                        # 300 séances = 5 périodes indépendantes : on le dit, sans chiffre
    conn.commit()
    conn.close()
    assert "non mesurable" in TestClient(app).get("/runs/p9/detail").text
    assert "dépend de l&#39;état" in html                              # GW significatif : l'avantage dépend de l'état
