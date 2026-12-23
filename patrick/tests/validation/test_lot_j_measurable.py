"""Lot J, groupe 2 : ce qui est mesurable, l'écart détectable, les intervalles simultanés, les DM manquants, l'horizon égal, l'âge des données."""
from __future__ import annotations

import numpy as np
import pytest
from judge_support import HORIZONS, ar1, world
from scipy.stats import norm

from patrick.analysis import registry
from patrick.tracking import class_overview
from patrick.validation import feasibility
from patrick.validation.metric_panel import (
    bootstrap_intervals,
    simultaneous_auc_intervals,
)


def test_fifteen_blocks_is_the_limit():
    assert feasibility.is_measurable(300, 20) and not feasibility.is_measurable(299, 20)
    assert feasibility.detectable_auc(299, 20) is None


def test_the_detectable_auc_is_detected_four_times_out_of_five():
    from patrick.validation.winner_bias import auc_standard_error
    n, auc = 300, feasibility.detectable_auc(300, 1)
    assert 0.56 < auc < 0.62
    rng, hits, sep = np.random.default_rng(0), 0, np.sqrt(2) * norm.ppf(auc)
    se = auc_standard_error(0.5, n / 2, n / 2)
    for _ in range(600):
        a = np.concatenate([rng.normal(sep, 1, n // 2), rng.normal(0, 1, n // 2)])
        ranks = a.argsort().argsort() + 1
        got = (ranks[: n // 2].sum() - (n / 2) * (n / 2 + 1) / 2) / (n / 2) ** 2
        hits += got > 0.5 + norm.ppf(0.95) * se
    assert hits / 600 == pytest.approx(0.80, abs=0.05)
    assert feasibility.detectable_auc(300, 5) > auc                       # moins de blocs : il faut un écart plus grand


def test_simultaneous_intervals_contain_the_pointwise_ones():
    w = world(np.random.default_rng(2), b1=0.4, b2=0.2)
    joint = simultaneous_auc_intervals(w["y"], {"a": w["p1"], "b": w["p2"], "c": w["p12"]})
    alone = bootstrap_intervals(np.where(w["y"] > 0, 2, 1), np.full(260, 2), w["p1"])["AUC_dir"]
    assert joint["a"]["value"] == pytest.approx(alone["value"], abs=1e-4)
    assert joint["a"]["hi"] - joint["a"]["lo"] > alone["hi"] - alone["lo"]
    assert simultaneous_auc_intervals(np.ones(100), {"a": np.random.rand(100)}) == {}


def coverage(h: int, reps: int, seed: int) -> float:
    """Part des tirages où les 5 intervalles contiennent TOUS leur vraie AUC (0,5 : cinq modèles persistants qui ne savent rien)."""
    rng, ok = np.random.default_rng(seed), 0
    for i in range(reps):
        y = world(rng, h=h, b1=0.0)["y"]
        base = ar1(rng, 260)
        scores = {str(k): norm.cdf(0.6 * base + 0.8 * ar1(rng, 260)) for k in range(5)}
        res = simultaneous_auc_intervals(y, scores, h, seed=i)
        ok += bool(res) and all(r["lo"] <= 0.5 <= r["hi"] for r in res.values())
    return ok / reps


def test_joint_coverage_short():
    assert coverage(1, 200, 0) >= 0.90


@pytest.mark.slow
@pytest.mark.parametrize("h", HORIZONS)
def test_joint_coverage_long(h):
    assert coverage(h, 1500, 1) >= 0.935


def _run(target, horizon, auc, run_id):
    return {"target": target, "horizon": horizon, "started_at": "2026-01-01", "status": "done", "run_id": run_id,
            "panel": {"AUC_dir": auc, "Brier_up": 0.25, "MCC_4cls": 0.0, "Acc_dir_p": 0.5}}


def test_assets_are_compared_at_the_same_horizon(tmp_path):
    from patrick.tracking import db as trackdb
    from patrick.webapp import forms
    conn = trackdb.connect(str(tmp_path / "p.db"))
    runs = [_run("BTC-USD", 1, 0.53, "b1"), _run("BTC-USD", 252, 0.90, "b252"), _run("ETH-USD", 1, 0.55, "e1")]
    stats = class_overview.model_stats_by_asset(conn, runs)
    page = class_overview.class_page(conn, "crypto", forms.TARGET_GROUPS, 10, stats=stats)
    rows = {r["symbol"]: r for g in page["groups"] for r in g["rows"]}
    assert page["kpi"]["ref_horizon"] == 1 and rows["BTC-USD"]["best_run"] == "b1" and rows["ETH-USD"]["best_run"] == "e1"
    sides = [stats[a]["directional"] for a in ("BTC-USD", "ETH-USD")]
    assert class_overview.common_horizon(sides) == 1
    assert class_overview._at_horizon(sides[0], 1)[1] == "b1" and class_overview._at_horizon(sides[1], 252) == (None, None)


def test_an_old_cached_summary_without_horizons_still_displays():
    old = {"best": {"AUC_dir": 0.6}, "best_run": "x"}
    assert class_overview.common_horizon([old]) is None
    assert class_overview._at_horizon(old, None) == ({"AUC_dir": 0.6}, "x")


def test_the_last_learned_day_is_the_last_holdout_row(tmp_path, monkeypatch):
    from analysis_support import seed_run

    from patrick.analysis import model_registry
    from patrick.tracking import champions
    registry.clear_cache()
    conn, info = seed_run(tmp_path, monkeypatch)
    assert champions.training_data_end(conn, [info["trial_id"], 999]) == {info["trial_id"]: info["dates"][-1]}
    out = registry.build(conn, info["run_id"], "overview", {})
    assert out["data_end"] == info["dates"][-1] and out["headline"]["holdout"]["measurable"] is True
    conn.execute("UPDATE trial SET artifact_path = 'x.joblib' WHERE trial_id = ?", (info["trial_id"],))
    item = model_registry.overview(conn)["items"][0]
    assert item["data_end"] == info["dates"][-1] and item["data_age_days"] > 0
    registry.clear_cache()
    conn.close()


def test_a_holdout_of_too_few_blocks_is_not_measurable(tmp_path, monkeypatch):
    from analysis_support import seed_run
    registry.clear_cache()
    conn, info = seed_run(tmp_path, monkeypatch, horizon=30)
    ho = registry.build(conn, info["run_id"], "overview", {})["headline"]["holdout"]
    assert ho["measurable"] is False and ho["blocks"] < 15
    registry.clear_cache()
    conn.close()


def test_the_power_endpoint_says_unmeasurable_at_long_horizons(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from patrick.webapp.app import app
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "p.db"))
    got = TestClient(app).get("/api/horizon-power?holdout_months=15").json()["horizons"]
    assert got["1"]["auc"] < got["5"]["auc"] and got["252"]["auc"] is None
