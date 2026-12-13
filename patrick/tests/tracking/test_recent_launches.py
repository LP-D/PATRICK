"""Les derniers lancements terminés (`tracking/recent_launches.py`) : un lancement = un job. Ses runs ne suffisent pas à le raconter : le
modèle battu par celui en service est élagué à la fin du lancement, run et prédictions compris."""
import json

import pytest

from patrick.tracking import db, recent_launches, side_hits

SIDES = {"up": {"hit": 0.56, "n": 80, "base": 0.54}, "down": {"hit": 0.48, "n": 70, "base": 0.46}}


@pytest.fixture
def conn(tmp_path):
    side_hits._cache.clear()
    c = db.connect(tmp_path / "patrick.db")
    c.execute("PRAGMA foreign_keys = OFF")                         # pas de ligne snapshot : sans objet ici
    yield c
    c.close()
    side_hits._cache.clear()


def _dm(stat: float, p: float, sample: str = "holdout", baseline: str = "BASELINE_persistence") -> dict:
    return {"sample": sample, "class_specific": {"dm_stat": stat, "p_value": p, "baseline": baseline}, "common": None}


def _duel(decision: str = "promoted_first", auc: float | None = None) -> dict:
    """`auc` : les chiffres notés par le moteur avant le duel (absents des lancements d'avant le 13/12/2026)."""
    tested = {} if auc is None else {"tested": {"run_id": "x", "panel": {"AUC_dir": auc, "Brier_up": 0.25}, "sides": SIDES}}
    return {"decision": decision, **tested}


def _job(conn, job="j1", *, finished="2026-12-01 09:00:00", champions=None, kept=None, dm=None, status="done", error=None, **more):
    result = {"champions": {str(h): d for h, d in (champions or {}).items()}, "final_best": {"horizon": kept, "AUC_dir": 0.53} if kept else None,
              "diebold_mariano": dm, "holdout": {"AUC_dir": 0.48, "Brier_up": 0.26} if dm else None, **more}
    conn.execute("INSERT INTO job (job_id, config_json, status, created_at, finished_at, error, result_json) VALUES (?, ?, ?, '2026-12-01 08:00:00', ?, ?, ?)",
                 (job, json.dumps({"name": f"NOM_{job}", "objective": {"target_symbol": "^GSPC"}}), status, finished, error,
                  json.dumps(result) if status == "done" else None))


def _run(conn, run_id, *, job="j1", horizon=5, started="2026-12-01 08:00:00", status="done", auc=0.52, champion=False):
    """Un run encore en base, avec ses mesures et ses prédictions."""
    conn.execute("INSERT INTO run (run_id, started_at, finished_at, status, target, horizon, snapshot_id, config_json, config_hash, git_sha, seed, "
                 "lib_versions, n_trials, job_id) VALUES (?, ?, ?, ?, '^GSPC', ?, 's', '{}', 'h', 'x', 1, '{}', 5, ?)",
                 (run_id, started, started, status, horizon, job))
    if status != "done":
        return
    trial = conn.execute("INSERT INTO trial (run_id, regime, algo, sampler, n_features, selector, params_json, is_best) "
                         "VALUES (?, 'wf', 'XGBoost', 'none', 5, 'mi', '{}', 1)", (run_id,)).lastrowid
    for metric, value in (("AUC_dir", auc), ("Brier_up", 0.25)):
        conn.execute("INSERT INTO fold_metric (trial_id, fold_index, split, metric, value) VALUES (?, 0, 'test', ?, ?)", (trial, metric, value))
    conn.executemany("INSERT INTO prediction (trial_id, ts, fold_index, split, y_true, y_pred, p_up) VALUES (?, ?, 0, 'test', ?, 2, ?)",
                     [(trial, f"{i:04d}", 2.0 if i % 3 else 1.0, 0.4 + (i % 10) / 50) for i in range(120)])
    if champion:
        conn.execute("INSERT INTO champion (target, horizon, run_id, trial_id, promoted_at, reason) VALUES ('^GSPC', ?, ?, ?, 'x', 'x')",
                     (horizon, run_id, trial))


def test_an_empty_database_has_no_launch(conn):
    assert recent_launches.recent(conn) == ([], True)


def test_a_launch_whose_models_all_lost_keeps_its_figures_without_any_run(conn):
    """Le cas le plus fréquent : tout est élagué. Le résumé du lancement garde les chiffres notés avant le duel."""
    _job(conn, champions={1: _duel("champion_wins", auc=0.51), 10: _duel("champion_wins", auc=0.55)}, kept=10, dm=_dm(1.2, 0.2))
    (launch,), ready = recent_launches.recent(conn, cached_only=True)
    assert ready and launch["status"] == "done" and launch["name"] == "NOM_j1" and launch["target"] == "^GSPC"
    assert [(h["horizon"], h["run_id"], h["in_service"], h["panel"]["AUC_dir"]) for h in launch["horizons"]] == [(1, None, False, 0.51), (10, None, False, 0.55)]
    assert launch["kept"]["horizon"] == 10 and launch["kept"]["sides"] == SIDES and launch["beaten"] is True


def test_a_beaten_model_from_before_the_note_is_read_in_the_archive(conn):
    _job(conn, champions={1: _duel("champion_wins"), 10: _duel("champion_wins")}, kept=10)
    conn.execute("INSERT INTO duel_outcome (job_id, run_id, target, horizon, decision) VALUES ('j1', 'battu', '^GSPC', 1, 'champion_wins')")
    conn.execute("INSERT INTO model_archive (target, horizon, run_id, role, wf_metrics_json, config_json) VALUES ('^GSPC', 1, 'battu', 'rejected_challenger', ?, '{}')",
                 (json.dumps({"AUC_dir": 0.515, "Brier_up": 0.249}),))
    first, kept = recent_launches.recent(conn)[0][0]["horizons"]
    assert first["panel"]["AUC_dir"] == 0.515 and first["sides"] is None           # ses prédictions n'existent plus
    assert kept["panel"] == {"AUC_dir": 0.53}                                      # ni run ni archive (autre PC) : l'AUC du résumé


def test_a_launch_from_before_the_note_reads_its_surviving_runs(conn):
    _job(conn, champions={1: _duel(), 5: _duel("challenger_wins")}, kept=5)
    _run(conn, "a", horizon=1, auc=0.51)
    _run(conn, "b", horizon=5, auc=0.56)
    (launch,), ready = recent_launches.recent(conn, cached_only=True)
    assert ready is False and [h["run_id"] for h in launch["horizons"]] == ["a", "b"] and launch["n_trials"] == 5
    (launch,), ready = recent_launches.recent(conn)
    assert ready and all(h["sides"]["up"] and h["in_service"] for h in launch["horizons"]) and launch["kept"]["panel"]["AUC_dir"] == 0.56
    assert recent_launches.recent(conn, cached_only=True)[1] is True


def test_a_resumed_launch_that_lost_against_its_own_models_is_in_service(conn):
    """Repris après coupure, le second passage affronte les modèles du premier, déjà en service : leurs runs le disent."""
    _job(conn, champions={5: _duel("champion_wins", auc=0.52)}, kept=5)
    _run(conn, "interrompu", started="2026-12-01 07:00:00", status="failed")
    _run(conn, "premier", champion=True)
    launch = recent_launches.recent(conn)[0][0]
    assert [(h["run_id"], h["in_service"]) for h in launch["horizons"]] == [("premier", True)]


@pytest.mark.parametrize("stat, p, beats", [(-2.9, 0.004, True), (2.9, 0.004, False), (-1.7, 0.09, True), (-1.0, 0.32, False), (0.0, 1.0, False)])
def test_the_verdict_reads_the_one_sided_p_value(conn, stat, p, beats):
    """Statistique négative = le modèle se trompe MOINS ; une p bilatérale de 0,004 dans le mauvais sens n'est pas une victoire."""
    _job(conn, champions={5: _duel(auc=0.5)}, kept=5, dm=_dm(stat, p, baseline="BASELINE_momentum_20"))
    final = recent_launches.recent(conn)[0][0]["final"]
    assert final["beats"] is beats and final["baseline"] == "momentum_20" and final["panel"]["AUC_dir"] == 0.48


@pytest.mark.parametrize("dm", [None, _dm(-3.0, 0.001, sample="last_wf_fold"), {"sample": "holdout", "class_specific": None, "common": {}}])
def test_without_a_comparison_on_the_final_period_there_is_no_verdict(conn, dm):
    _job(conn, champions={5: _duel(auc=0.5)}, kept=5, dm=dm)
    assert recent_launches.recent(conn)[0][0]["final"] is None


def test_a_failed_or_stopped_launch_keeps_its_place_without_figures(conn):
    _job(conn, "rate", status="error", error="boum", finished="2026-12-02 09:00:00")
    _job(conn, "arrete", status="error", error=db.USER_STOPPED_ERROR, finished="2026-12-03 09:00:00")
    _run(conn, "partiel", job="arrete")
    launches = recent_launches.recent(conn)[0]
    assert [(x["name"], x["status"], x["kept"], x["final"]) for x in launches] == [("NOM_arrete", "stopped", None, None), ("NOM_rate", "failed", None, None)]


def test_the_latest_comes_first_and_running_or_rl_jobs_are_left_out(conn):
    for i in range(9):
        _job(conn, f"j{i}", finished=f"2026-12-0{i + 1} 09:00:00", champions={5: _duel(auc=0.5)}, kept=5)
    conn.execute("INSERT INTO job (job_id, config_json, status, finished_at) VALUES ('rl', '{\"kind\":\"rl\",\"name\":\"R\"}', 'done', '2026-12-10 09:00:00')")
    conn.execute("INSERT INTO job (job_id, config_json, status) VALUES ('live', '{\"name\":\"L\"}', 'running')")
    assert [x["name"] for x in recent_launches.recent(conn, limit=6)[0]] == [f"NOM_j{i}" for i in range(8, 2, -1)]


def test_only_the_files_still_on_disk_are_offered(conn, tmp_path):
    here = tmp_path / "essais.xlsx"
    here.write_bytes(b"x")
    _job(conn, champions={5: _duel(auc=0.5)}, kept=5, artifacts={"leaderboard_xlsx": str(here), "leaderboard_csv": str(tmp_path / "absent.csv")})
    assert recent_launches.recent(conn)[0][0]["files"] == ["leaderboard_xlsx"]


def test_kept_run_id_is_the_kept_horizon_then_any_survivor(conn):
    _job(conn, "j1", kept=5)
    _run(conn, "a", horizon=1)
    _run(conn, "b", horizon=5)
    _job(conn, "j2", kept=5)
    _run(conn, "c", job="j2", horizon=1)
    _job(conn, "j3", kept=5)
    assert [recent_launches.kept_run_id(conn, j) for j in ("j1", "j2", "j3", "absent")] == ["b", "c", None, None]
