"""Section « Second regard » d'un run (VF8 à VF11, VF13) : valeurs recalculées à part, et rien de montré quand ce serait trompeur."""
from __future__ import annotations

import json

import joblib
import numpy as np
import pandas as pd
import pytest
from analysis_support import seed_run
from test_sec_tests import _FakeValueModel, add_rival, crown

from patrick.analysis import registry
from patrick.tracking import db as trackdb
from patrick.validation.diebold_mariano import diebold_mariano


@pytest.fixture(autouse=True)
def fresh():
    registry.clear_cache()
    yield
    registry.clear_cache()


def look(conn, run_id):
    registry.clear_cache()
    out = registry.build(conn, run_id, "second_look", {}, db_key="t")
    json.dumps(out, allow_nan=False)
    return out


def test_the_brier_score_is_split_into_its_three_parts(tmp_path, monkeypatch):
    conn, info = seed_run(tmp_path, monkeypatch, horizon=1)
    out = look(conn, info["run_id"])
    assert [s["sample"] for s in out["corp"]["samples"]] == ["test", "holdout"]
    for s in out["corp"]["samples"]:
        assert s["score"] == pytest.approx(s["mcb"] - s["dsc"] + s["unc"]) and s["mcb_null"] > 0 and s["ece"] >= 0
    hold = next(s for s in registry.build(conn, info["run_id"], "calibration", {}, db_key="t")["splits"].items() if s[0] == "holdout")[1]
    assert out["corp"]["samples"][1]["ece"] == pytest.approx(hold["quantile"]["ece"])
    assert out["fixed_b"] == {"available": False, "reason": "short_horizon", "min_horizon": 10}
    assert out["pit"] == {"available": False, "reason": "not_value"} and out["equivalence"]["reason"] == "no_rival"
    cov = out["coverage"]
    assert [r["method"] for r in cov["rows"]] == ["adaptive", "pid"] and all(0.7 < r["coverage"] < 0.95 for r in cov["rows"])
    conn.close()


def test_two_indistinct_models_are_not_called_equivalent(tmp_path, monkeypatch):
    conn, info = seed_run(tmp_path, monkeypatch, horizon=1)
    add_rival(conn, info, skill=0.5)
    crown(conn, info, info["run_id"])
    before = [tuple(r) for r in conn.execute("SELECT * FROM champion")]
    for run_id in (info["run_id"], "rival"):
        eq = look(conn, run_id)["equivalence"]
        row = eq["rows"][0]
        assert eq["champion_run"] == info["run_id"] and row["run_id"] == "rival" and row["ci"][0] < row["gap"] < row["ci"][1]
        assert row["verdict"] in ("undecided", "different") and row["p_equivalence"] > 0.05
    assert [tuple(r) for r in conn.execute("SELECT * FROM champion")] == before
    conn.close()


def test_fixed_b_sits_next_to_the_test_in_use_from_ten_sessions_on(tmp_path, monkeypatch):
    conn, info = seed_run(tmp_path, monkeypatch, horizon=10)
    fb = look(conn, info["run_id"])["fixed_b"]
    rows = conn.execute("SELECT split, y_true, p_up FROM prediction WHERE trial_id = ? AND split IN ('test', 'holdout') ORDER BY ts", (info["trial_id"],)).fetchall()
    rate = np.mean([r[1] >= 2 for r in rows if r[0] == "test"])
    up, p = np.array([r[1] >= 2 for r in rows if r[0] == "holdout"], dtype=float), np.array([r[2] for r in rows if r[0] == "holdout"])
    assert fb["rate"] == pytest.approx(rate) and fb["gain"] == pytest.approx(np.mean((rate - up) ** 2 - (p - up) ** 2))
    now = diebold_mariano((p - up) ** 2, (rate - up) ** 2, 10)["p_value"]
    assert fb["p_current"] == (pytest.approx(now) if np.isfinite(now) else None)
    assert fb["p_fixed_b"] is None or 0 <= fb["p_fixed_b"] <= 1
    conn.close()


def test_the_forecast_distribution_is_judged_on_live_signals_only(tmp_path, monkeypatch):
    conn, info = seed_run(tmp_path, monkeypatch, live=0, horizon=1)
    path, tid = tmp_path / "m.joblib", info["trial_id"]
    joblib.dump({"model": _FakeValueModel(np.random.default_rng(0).normal(0, 0.011, 500))}, path)
    conn.execute("UPDATE trial SET artifact_path = ? WHERE trial_id = ?", (str(path), tid))
    fwd = info["prices"].shift(-1) / info["prices"] - 1
    days = fwd.dropna().index[-40:]
    conn.execute("DELETE FROM prediction WHERE trial_id = ? AND ts >= ?", (tid, str(days[0].date())))
    ts = [f"{d:%Y-%m-%d} 00:00:00" for d in days]
    trackdb.add_predictions(conn, tid, 0, "live", ts, [float(fwd[d] > 0) for d in days], [2.0] * 40, [0.6] * 40, p_up=[0.6] * 40, y_value=[0.0] * 40)
    conn.commit()
    pit = look(conn, info["run_id"])["pit"]
    assert pit["measurable"] and pit["n"] == 40 and sum(pit["shares"]) == pytest.approx(1) and 0 <= pit["berkowitz"] <= 1
    conn.execute("DELETE FROM prediction WHERE trial_id = ? AND split = 'live' AND ts > ?", (tid, ts[9]))
    assert look(conn, info["run_id"])["pit"] == {"available": True, "measurable": False, "n": 10, "need": 15}
    conn.close()


def _live(conn, info, n, p_of):
    """`n` signaux réels jugés, un par jour, hausse un jour sur deux."""
    conn.execute("DELETE FROM prediction WHERE trial_id = ? AND split = 'live'", (info["trial_id"],))
    up = [float(i % 2) for i in range(n)]
    ts = [f"{d:%Y-%m-%d} 00:00:00" for d in pd.bdate_range("2030-01-01", periods=n)]
    p = [p_of(u) for u in up]
    trackdb.add_predictions(conn, info["trial_id"], 0, "live", ts, up, [2.0] * n, p, p_up=p)
    conn.commit()


def test_live_signals_are_only_read_on_the_dates_set_in_advance(tmp_path, monkeypatch):
    conn, info = seed_run(tmp_path, monkeypatch, live=0, horizon=1)
    assert look(conn, info["run_id"])["looks"] == {"available": False, "reason": "no_judged"}
    rng = np.random.default_rng(3)
    good = lambda u: float(np.clip(0.5 + 0.25 * (2 * u - 1) + rng.normal(0, 0.1), 0.01, 0.99))
    _live(conn, info, 20, good)
    early = look(conn, info["run_id"])["looks"]
    assert early["n"] == 20 and early["rows"] == [] and early["crossed"] is None
    _live(conn, info, 62, good)
    now = look(conn, info["run_id"])["looks"]
    assert [r["n"] for r in now["rows"]] == [21, 42]                 # le 62e signal ne déclenche rien avant le 63e
    assert now["rows"][0]["bound"] > now["rows"][1]["bound"] > 4
    _live(conn, info, 300, good)
    full = look(conn, info["run_id"])["looks"]
    assert [r["n"] for r in full["rows"]] == [21 * k for k in range(1, 13)] and full["n"] == 252
    assert full["crossed"] and full["rows"][-1]["gain"] > 0
    _live(conn, info, 300, lambda u: float(rng.uniform(0.2, 0.8)))
    assert look(conn, info["run_id"])["looks"]["crossed"] is None
    conn.close()
