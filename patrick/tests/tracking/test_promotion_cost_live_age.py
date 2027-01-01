"""Coût d'un champion remplacé (VF21) et réussite selon l'âge du modèle (VF22)."""
from __future__ import annotations

import json
import sqlite3

import numpy as np
import pytest

from patrick.tracking import live_age, promotion_cost


def _jobs_db() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.executescript("CREATE TABLE job (job_id, config_json, started_at, finished_at); CREATE TABLE duel_outcome (job_id, decision);"
                       "CREATE TABLE machine_idle (started_at, ended_at);")
    return conn


def test_job_minutes_are_shared_between_horizons_and_first_promotions_left_out():
    conn = _jobs_db()
    cfg = json.dumps({"models": {"algos": ["XGBoost", "LightGBM"]}})
    conn.execute("INSERT INTO job VALUES ('a', ?, '2026-12-01 10:00:00', '2026-12-01 11:00:00')", (cfg,))
    conn.executemany("INSERT INTO duel_outcome VALUES ('a', ?)", [("challenger_wins",), ("champion_wins",), ("promoted_first",), ("promoted_first",)])
    conn.execute("INSERT INTO job VALUES ('b', ?, '2026-12-01 12:00:00', '2026-12-01 13:00:00')", (json.dumps({"models": {"algos": ["GRU"]}}),))
    conn.execute("INSERT INTO duel_outcome VALUES ('b', 'champion_wins')")
    conn.execute("INSERT INTO machine_idle VALUES ('2026-12-01 12:30:00', '2026-12-01 12:50:00')")
    out = promotion_cost.measure(conn)
    assert out["total"]["minutes"] == pytest.approx(30 + 40)         # moitié des horizons de `a` en duel ; 20 min de pause ôtées de `b`
    assert out["total"]["per_win"] == pytest.approx(70)
    kinds = {r["key"]: r for r in out["by_kind"]}
    assert kinds["arbres et classiques"]["per_win"] == pytest.approx(30)
    assert kinds["réseaux"]["per_win"] is None and out["by_kind"][-1]["key"] == "réseaux"


def test_cost_interval_contains_the_ratio():
    out = promotion_cost.summary([{"minutes": 30.0 + i % 5, "duels": 4, "wins": i % 3} for i in range(60)])
    assert out["lo"] < out["per_win"] < out["hi"]


def test_age_buckets_have_no_hole():
    assert [live_age.bucket(a) for a in (0, 5, 6, 10, 11, 20, 21, 40, 41, 300)] == [
        "0-5", "0-5", "6-10", "6-10", "11-20", "11-20", "21-40", "21-40", "41+", "41+"]


def test_gap_is_read_within_each_week():
    """Les modèles âgés ne sont jugés presque que les mauvaises semaines : la comparaison brute les accuse, celle à semaine égale non."""
    rows = []
    for w in range(8):
        rate, n_old = (0.3, 300) if w % 2 else (0.7, 50)
        for age, n in ((20, n_old), (2, 350 - n_old)):
            rows += [{"week": f"2026-11-{w + 10}", "age": age, "horizon": 1, "hit": int(i < round(rate * n))} for i in range(n)]
    raw = np.mean([r["hit"] for r in rows if r["age"] > 10]) - np.mean([r["hit"] for r in rows if r["age"] <= 10])
    gap = live_age.weekly_gap(rows)
    assert raw < -0.2
    assert gap["weeks"] == 8 and gap["gap"] == pytest.approx(0, abs=1e-9) and gap["lo"] <= 0 <= gap["hi"]
    assert live_age.weekly_gap(rows[:700])["lo"] is None             # deux semaines : pas d'intervalle


def test_age_starts_after_the_last_learned_day_and_the_horizon(tmp_path):
    from patrick.tracking import db as trackdb

    conn = trackdb.connect(str(tmp_path / "p.db"))
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute("INSERT INTO champion (target, horizon, run_id, trial_id, promoted_at, reason) VALUES ('X', 5, 'r', 1, '2026-12-01', 'x')")
    add = "INSERT INTO prediction (trial_id, ts, path_id, split, y_pred, y_true, live_backfill) VALUES (1, ?, -1, ?, ?, ?, ?)"
    conn.executemany(add, [("2026-11-02", "holdout", 3, 3, 0),
                           ("2026-11-10", "live", 3, 1.0, 0),         # 6 séances après, moins 5 d'horizon : âge 1, juste
                           ("2026-11-24", "live", 3, 0.0, 0),         # 16 séances après : âge 11, faux
                           ("2026-11-25", "live", 3, 1.0, 1)])        # barre de rattrapage : écartée
    out = live_age.measure(conn)
    assert out["n"] == 2
    assert [(b["key"], b["rate"]) for b in out["buckets"]] == [("0-5", 1.0), ("11-20", 0.0)]
