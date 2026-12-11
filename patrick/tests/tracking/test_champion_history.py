"""D26 : frise des champions d'une cible, reconstruite à partir du champion en titre et de l'archive des champions détrônés."""
from __future__ import annotations

import datetime as dt
import json

from patrick.tracking import champion_history
from patrick.tracking import db as trackdb


def _run(conn, run_id, target="AAPL", horizon=1, algo="XGBoost", finished="2026-01-01 10:00:00"):
    trackdb.upsert_snapshot(conn, "s", "h", None, None, None)
    trackdb.create_run(conn, run_id, target=target, horizon=horizon, snapshot_id="s", config_json="{}", config_hash="c", git_sha="g", seed=1)
    tid = trackdb.create_trial(conn, run_id, "GLOBAL", algo, "none", 3, "shap")
    conn.execute("UPDATE run SET finished_at = ? WHERE run_id = ?", (finished, run_id))
    conn.commit()
    return tid


def test_reigns_follow_each_other_and_the_current_champion_ends_the_list(conn):
    _run(conn, "r1", algo="LightGBM")
    _run(conn, "r2", algo="XGBoost")
    t3 = _run(conn, "r3", algo="CatBoost")
    conn.executemany("INSERT INTO model_archive (target, horizon, run_id, role, decided_at, algo, run_finished_at, duel_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", [
        ("AAPL", 1, "r1", "replaced_champion", "2026-02-01 08:00:00", "LightGBM", "2026-01-01 10:00:00", json.dumps({"rule": "AUC_dir strictly greater"})),
        ("AAPL", 1, "r2", "replaced_champion", "2026-03-01 08:00:00", "XGBoost", "2026-01-20 10:00:00", None),
        ("AAPL", 1, "rx", "rejected_challenger", "2026-02-15 08:00:00", "MLP", None, None),          # jamais champion : ignoré
    ])
    conn.execute("INSERT INTO champion (target, horizon, run_id, trial_id, promoted_at, reason) VALUES ('AAPL', 1, 'r3', ?, '2026-03-01 08:00:00', 'won_duel')", (t3,))
    conn.commit()

    out = champion_history.history(conn, "AAPL", now=dt.datetime(2026, 3, 11, tzinfo=dt.UTC))

    reigns = out[1]
    assert [(r["algo"], r["start"], r["end"], r["days"], r["current"]) for r in reigns] == [
        ("LightGBM", "2026-01-01", "2026-02-01", 30, False),
        ("XGBoost", "2026-02-01", "2026-03-01", 28, False),
        ("CatBoost", "2026-03-01", None, 9, True)]
    assert reigns[0]["lost_by"] == "AUC_dir strictly greater" and reigns[1]["lost_by"] is None


def test_an_asset_without_champion_has_no_history(conn):
    assert champion_history.history(conn, "MSFT") == {}


def test_each_replacement_shows_its_criterion_gap_and_delong_test(conn):
    """D41 : le critère et l'écart du duel perdu, le DeLong enregistré et le nombre de blocs indépendants du holdout ; un remplacement
    que DeLong ne tranche pas (p ≥ 0,05) est marqué « dans le bruit »."""
    _run(conn, "r1", algo="LightGBM")
    _run(conn, "r2", algo="XGBoost")
    t3 = _run(conn, "r3", algo="CatBoost")
    base = {"rule": "AUC_dir strictly greater", "criterion": "AUC_dir+Brier_up", "holdout_start": "2025-01-01", "holdout_end": "2025-12-31"}
    conn.executemany("INSERT INTO model_archive (target, horizon, run_id, role, decided_at, algo, run_finished_at, duel_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", [
        ("AAPL", 20, "r1", "replaced_champion", "2026-02-01 08:00:00", "LightGBM", "2026-01-01 10:00:00",
         json.dumps({**base, "challenger_score": 0.561, "champion_score": 0.552, "delong": {"p_value": 0.41}})),
        ("AAPL", 20, "r2", "replaced_champion", "2026-03-01 08:00:00", "XGBoost", "2026-01-20 10:00:00",
         json.dumps({**base, "challenger_score": 0.64, "champion_score": 0.561, "delong": {"p_value": 0.003}})),
    ])
    conn.execute("INSERT INTO champion (target, horizon, run_id, trial_id, promoted_at, reason) VALUES ('AAPL', 20, 'r3', ?, '2026-03-01 08:00:00', 'won_duel')", (t3,))
    conn.commit()

    reigns = champion_history.history(conn, "AAPL", now=dt.datetime(2026, 3, 11, tzinfo=dt.UTC))[20]
    first, second, current = reigns
    assert first["criterion"] == "AUC_dir+Brier_up" and abs(first["gap"] - 0.009) < 1e-9
    assert first["delong_p"] == 0.41 and first["noise"] is True and first["n_blocks"] == 261 // 20
    assert second["noise"] is False and current["gap"] is None and current["noise"] is None
    assert champion_history.noise_summary(reigns) == {"replaced": 2, "tested": 2, "noise": 1}


def test_a_duel_without_delong_is_reported_as_untested():
    detail = champion_history.duel_detail({"criterion": "IC+R2_oos", "challenger_score": -0.02, "champion_score": -0.025}, 5)
    assert detail["noise"] is None and detail["delong_p"] is None and abs(detail["gap"] - 0.005) < 1e-9


def test_a_title_lost_to_a_shadow_better_in_live_use_says_so():
    """ADR 0038 : promotion d'une ombre (`champions.promote_ahead_shadows`) : pas d'écart de holdout ni de DeLong, le McNemar du réel."""
    from patrick.tracking import champions

    detail = champion_history.duel_detail({"rule": champions.RULE_SHADOW_LIVE, "criterion": "live_mcnemar",
                                           "shadow_record": {"p_value": 0.0021, "verdict": "shadow_ahead"}}, 5)
    assert detail["shadow_live_p"] == 0.0021 and detail["gap"] is None and detail["noise"] is None
    assert champion_history.duel_detail({"criterion": "AUC_dir+Brier_up"}, 5)["shadow_live_p"] is None


def test_each_reign_says_whether_its_model_beat_the_linear_baseline_when_it_took_the_title(conn):
    """A35 : `duel_outcome.beats_linear` (migration 0065) du duel où le run a pris le titre ; None sans mesure."""
    _run(conn, "r1", algo="LightGBM")
    t2 = _run(conn, "r2", algo="XGBoost")
    conn.execute("INSERT INTO model_archive (target, horizon, run_id, role, decided_at, algo, run_finished_at, duel_json) "
                 "VALUES ('AAPL', 1, 'r1', 'replaced_champion', '2026-02-01 08:00:00', 'LightGBM', '2026-01-01 10:00:00', NULL)")
    conn.execute("INSERT INTO champion (target, horizon, run_id, trial_id, promoted_at, reason) VALUES ('AAPL', 1, 'r2', ?, '2026-02-01 08:00:00', 'won_duel')", (t2,))
    conn.execute("INSERT INTO duel_outcome (run_id, target, horizon, decision, linear_score, beats_linear) "
                 "VALUES ('r2', 'AAPL', 1, 'challenger_wins', 0.56, 0)")
    conn.commit()

    reigns = champion_history.history(conn, "AAPL", now=dt.datetime(2026, 3, 1, tzinfo=dt.UTC))[1]

    assert [r["beats_linear"] for r in reigns] == [None, False]
