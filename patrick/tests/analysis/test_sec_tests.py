"""Section « Tests complémentaires » d'un run (lot J du 2026-12-23) : englobement, diagramme de Murphy, CRPS du réel."""
from __future__ import annotations

import json

import joblib
import numpy as np
import pytest
from analysis_support import seed_run

from patrick.analysis import registry
from patrick.tracking import db as trackdb


@pytest.fixture
def seeded(tmp_path, monkeypatch):
    registry.clear_cache()
    conn, info = seed_run(tmp_path, monkeypatch)
    yield conn, info
    registry.clear_cache()
    conn.close()


def add_rival(conn, info, run_id="rival", skill=0.5, seed=5):
    """Un second run de la même paire, avec ses propres probabilités sur le même contrôle final."""
    cfg = conn.execute("SELECT config_json FROM run WHERE run_id = ?", (info["run_id"],)).fetchone()[0]
    trackdb.create_run(conn, run_id, "TST", info["horizon"], info["snapshot_id"], cfg, "h2", "sha", 1)
    tid = trackdb.create_trial(conn, run_id, "GLOBAL", "LightGBM", "none", 8, "shap")
    trackdb.mark_best_trial(conn, tid)
    a = info["hold_start"]
    up = info["up_true"].to_numpy()[a:]
    rng = np.random.default_rng(seed)
    says_up = np.where(rng.random(len(up)) < skill, up, ~up)
    p = np.where(says_up, 0.62, 0.38)
    trackdb.add_predictions(conn, tid, 0, "holdout", info["dates"][a:], info["yt"].to_numpy()[a:], np.where(says_up, 2, 1), np.full(len(up), 0.6), p_up=p)
    trackdb.finish_run(conn, run_id, status="done", n_trials=1)
    return tid


def crown(conn, info, run_id):
    conn.execute("INSERT OR REPLACE INTO champion (target, horizon, run_id, trial_id, reason) SELECT 'TST', ?, run_id, trial_id, 'test' FROM trial "
                 "WHERE run_id = ? AND is_best = 1", (info["horizon"], run_id))
    conn.commit()


def build(conn, run_id):
    out = registry.build(conn, run_id, "extra_tests", {}, db_key="t")
    json.dumps(out, allow_nan=False)
    return out


def test_a_run_alone_has_nothing_to_be_compared_with(seeded):
    conn, info = seeded
    out = build(conn, info["run_id"])
    assert out["available"] and out["pair"] == {"available": False, "reason": "no_rival"}
    assert out["crps"] == {"available": False, "reason": "not_value"}


def test_a_challenger_is_compared_with_the_champion(seeded):
    conn, info = seeded
    add_rival(conn, info, skill=0.75)
    crown(conn, info, info["run_id"])
    pair = build(conn, "rival")["pair"]
    assert pair["available"] and pair["champion_run"] == info["run_id"] and pair["is_champion"] is False
    row = pair["encompassing"][0]
    assert row["run_id"] == "rival" and row["p_value"] < 0.05 and 0 < row["weight"] <= 1
    assert len(pair["murphy"]["theta"]) == len(pair["murphy"]["score_a"]) == 99


def test_the_champion_page_lists_its_rivals_with_a_holm_correction(seeded):
    conn, info = seeded
    add_rival(conn, info, "r1", skill=0.75, seed=5)
    add_rival(conn, info, "r2", skill=0.5, seed=6)
    crown(conn, info, info["run_id"])
    pair = build(conn, info["run_id"])["pair"]
    assert pair["is_champion"] and {r["run_id"] for r in pair["encompassing"]} == {"r1", "r2"}
    for r in pair["encompassing"]:
        assert r["p_holm"] >= r["p_value"]


def test_the_final_check_crps_comes_from_the_run_itself(tmp_path, monkeypatch):
    registry.clear_cache()
    conn, info = seed_run(tmp_path, monkeypatch, live=0, horizon=1)
    assert build(conn, info["run_id"])["crps_holdout"] == {"available": False}         # run d'avant : rien n'a été gardé
    trackdb.add_fold_metrics(conn, info["trial_id"], 0, "holdout", {"CRPS": 0.004, "CRPS_ref": 0.005})
    registry.clear_cache()
    out = build(conn, info["run_id"])["crps_holdout"]
    assert out["available"] and out["skill"] == pytest.approx(0.2)
    registry.clear_cache()
    conn.close()


def test_live_crps_waits_for_fifteen_blocks_then_compares_with_history(tmp_path, monkeypatch):
    registry.clear_cache()
    conn, info = seed_run(tmp_path, monkeypatch, live=0, horizon=1)
    path = tmp_path / "m.joblib"
    joblib.dump({"model": _FakeValueModel(np.random.default_rng(0).normal(0, 0.011, 500))}, path)
    conn.execute("UPDATE trial SET artifact_path = ? WHERE trial_id = ?", (str(path), info["trial_id"]))
    prices = info["prices"]
    fwd = prices.shift(-1) / prices - 1
    days = fwd.dropna().index[-40:]
    conn.execute("DELETE FROM prediction WHERE trial_id = ? AND ts >= ?", (info["trial_id"], str(days[0].date())))
    ts = [f"{d:%Y-%m-%d} 00:00:00" for d in days]
    ups = [float(fwd[d] > 0) for d in days]
    trackdb.add_predictions(conn, info["trial_id"], 0, "live", ts, ups, [2.0] * 40, [0.6] * 40, p_up=[0.6] * 40, y_value=[0.0] * 40)
    conn.commit()
    crps = build(conn, info["run_id"])["crps"]
    assert crps["available"] and crps["n"] == 40 and crps["measurable"]
    want = np.mean([_crps(fwd[d], _FakeValueModel(np.random.default_rng(0).normal(0, 0.011, 500)).residuals_) for d in days])
    assert crps["crps"] == pytest.approx(want)
    assert abs(crps["skill"]) < 0.1                     # même loi que l'historique : ni mieux ni moins bien
    conn.execute("DELETE FROM prediction WHERE trial_id = ? AND split = 'live' AND ts > ?", (info["trial_id"], ts[9]))
    registry.clear_cache()
    few = build(conn, info["run_id"])["crps"]
    assert few["available"] and not few["measurable"] and few["n"] == 10 and few["crps"] is None
    registry.clear_cache()
    conn.close()


def test_volatility_shift_and_e_value_on_a_seeded_run(seeded):
    conn, info = seeded
    out = build(conn, info["run_id"])
    vol = out["volatility"]
    assert vol["available"] and [s["sample"] for s in vol["samples"]] == ["holdout", "test"]
    assert all(len(s["levels"]) == 3 for s in vol["samples"])
    assert out["shift"]["available"] and out["shift"]["p_value"] < 0.05          # compétence de 0,6 : le décalage la détruit
    assert out["e_value"] == {"available": False, "reason": "no_judged"}
    conn.execute("UPDATE prediction SET y_true = 1 WHERE split = 'live'")
    registry.clear_cache()
    e = build(conn, info["run_id"])["e_value"]
    assert e["available"] and e["n"] == 3 and e["current"] > 1
    conn.execute("UPDATE prediction SET live_backfill = 1 WHERE split = 'live'")          # barres reconstituées : jamais comptées
    registry.clear_cache()
    assert build(conn, info["run_id"])["e_value"]["available"] is False


def test_the_shift_placebo_is_not_shown_with_too_few_blocks(tmp_path, monkeypatch):
    registry.clear_cache()
    conn, info = seed_run(tmp_path, monkeypatch, horizon=10)
    out = build(conn, info["run_id"])["shift"]
    assert out["available"] is False and out["reason"] == "blocks" and out["blocks"] < 30
    registry.clear_cache()
    conn.close()


class _FakeValueModel:
    is_value_model = True
    quantile_models_ = None

    def __init__(self, residuals):
        self.residuals_ = residuals


def _crps(y, r):
    return np.abs(r - y).mean() - 0.5 * np.abs(r[:, None] - r[None, :]).mean()


