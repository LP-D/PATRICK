"""Les derniers lancements terminés (`tracking/recent_launches.py`) : un lancement = un job, un run par horizon."""
import json

import pytest

from patrick.tracking import db, recent_launches, side_hits


@pytest.fixture
def conn(tmp_path):
    side_hits._cache.clear()
    c = db.connect(tmp_path / "patrick.db")
    c.execute("PRAGMA foreign_keys = OFF")                         # pas de ligne snapshot : sans objet ici
    yield c
    c.close()
    side_hits._cache.clear()


def _run(conn, run_id, *, job="j1", horizon=5, started="2026-12-01 08:00:00", status="done", auc=0.52, final=None, champion=False, error=None,
         predictions=True):
    """`final` = (statistique DM, p bilatérale) : ce run est l'horizon retenu, comparé à sa référence sur le contrôle final."""
    conn.execute("INSERT INTO run (run_id, started_at, finished_at, status, target, horizon, snapshot_id, config_json, config_hash, git_sha, seed, "
                 "lib_versions, n_trials, job_id, error) VALUES (?, ?, ?, ?, '^GSPC', ?, 's', ?, 'h', 'x', 1, '{}', 5, ?, ?)",
                 (run_id, started, started, status, horizon, json.dumps({"name": f"NOM_{job}"}), job, error))
    if status != "done":
        return
    trial = conn.execute("INSERT INTO trial (run_id, regime, algo, sampler, n_features, selector, params_json, is_best) "
                         "VALUES (?, 'wf', 'XGBoost', 'none', 5, 'mi', '{}', 1)", (run_id,)).lastrowid
    for split, value in (("test", auc), ("holdout", auc - 0.03)):
        for metric, v in (("AUC_dir", value), ("Brier_up", 0.25)):
            conn.execute("INSERT INTO fold_metric (trial_id, fold_index, split, metric, value) VALUES (?, 0, ?, ?, ?)", (trial, split, metric, v))
    if predictions:
        conn.executemany("INSERT INTO prediction (trial_id, ts, fold_index, split, y_true, y_pred, p_up) VALUES (?, ?, 0, 'test', ?, 2, ?)",
                         [(trial, f"{i:04d}", 2.0 if i % 3 else 1.0, 0.4 + (i % 10) / 50) for i in range(120)])
    if final:
        conn.execute("INSERT INTO dm_result (run_id, kind, baseline, dm_stat, p_value, computed_at, sample, n_obs) "
                     "VALUES (?, 'class_specific', 'BASELINE_persistence', ?, ?, 'x', 'holdout', 300)", (run_id, *final))
    if champion:
        conn.execute("INSERT INTO champion (target, horizon, run_id, trial_id, promoted_at, reason) VALUES ('^GSPC', ?, ?, ?, 'x', 'x')",
                     (horizon, run_id, trial))


def test_an_empty_database_has_no_launch(conn):
    assert recent_launches.recent(conn) == ([], True)


def test_one_launch_gathers_its_horizons_and_keeps_the_one_checked_at_the_end(conn):
    _run(conn, "a", horizon=10, auc=0.60, champion=True)
    _run(conn, "b", horizon=1, auc=0.51, final=(-2.9, 0.004))
    (launch,), ready = recent_launches.recent(conn)
    assert ready and launch["name"] == "NOM_j1" and launch["status"] == "done"
    assert [h["horizon"] for h in launch["horizons"]] == [1, 10]                  # dans l'ordre des horizons, pas des runs
    assert launch["kept"]["run_id"] == "b"                                        # comparé à la référence, même si « a » a une meilleure AUC
    assert launch["final"]["beats"] is True and launch["final"]["panel"]["AUC_dir"] == pytest.approx(0.48)
    assert [h["champion"] for h in launch["horizons"]] == [False, True]
    assert all(h["sides"]["up"] for h in launch["horizons"])


@pytest.mark.parametrize("stat, p, beats", [(-2.9, 0.004, True), (2.9, 0.004, False), (-1.7, 0.09, True), (-1.0, 0.32, False), (0.0, 1.0, False)])
def test_the_verdict_reads_the_one_sided_p_value(conn, stat, p, beats):
    """Statistique négative = le modèle se trompe MOINS ; une p bilatérale de 0,004 dans le mauvais sens n'est pas une victoire."""
    _run(conn, "a", final=(stat, p))
    assert recent_launches.recent(conn)[0][0]["final"]["beats"] is beats


def test_without_a_final_check_the_best_auc_is_shown_and_no_verdict(conn):
    _run(conn, "a", horizon=1, auc=0.51)
    _run(conn, "b", horizon=5, auc=0.56)
    launch = recent_launches.recent(conn)[0][0]
    assert launch["final"] is None and launch["kept"]["run_id"] == "b"


def test_a_resumed_launch_counts_once_and_forgets_its_interrupted_runs(conn):
    _run(conn, "old1", horizon=1, started="2026-12-01 08:00:00", status="failed", error="coupure")
    _run(conn, "old5", horizon=5, started="2026-12-01 08:00:01", status="failed", error="coupure")
    _run(conn, "new1", horizon=1, started="2026-12-01 10:00:00")
    _run(conn, "new5", horizon=5, started="2026-12-01 10:00:01")
    launches, _ = recent_launches.recent(conn)
    assert len(launches) == 1 and launches[0]["status"] == "done"
    assert [h["run_id"] for h in launches[0]["horizons"]] == ["new1", "new5"]


def test_a_launch_still_running_is_not_a_result(conn):
    _run(conn, "done", job="j1", started="2026-12-01 08:00:00")
    _run(conn, "partial", job="j2", horizon=1, started="2026-12-02 08:00:00")      # premier horizon fini, le second tourne
    _run(conn, "live", job="j2", horizon=5, started="2026-12-02 09:00:00", status="running")
    assert [launch["name"] for launch in recent_launches.recent(conn)[0]] == ["NOM_j1"]


def test_a_failed_launch_keeps_its_place_without_figures(conn):
    _run(conn, "a", status="failed", error="boum")
    launch = recent_launches.recent(conn)[0][0]
    assert launch["status"] == "failed" and launch["final"] is None and launch["kept"]["run_id"] == "a" and launch["kept"]["sides"] is None


def test_the_latest_comes_first_and_the_list_is_bounded(conn):
    for i in range(9):
        _run(conn, f"r{i}", job=f"j{i}", started=f"2026-12-0{i + 1} 08:00:00", predictions=False)
    names = [launch["name"] for launch in recent_launches.recent(conn, limit=6)[0]]
    assert names == [f"NOM_j{i}" for i in range(8, 2, -1)]


def test_cached_only_never_reads_the_predictions_and_says_so(conn):
    _run(conn, "a")
    launches, ready = recent_launches.recent(conn, cached_only=True)
    assert ready is False and len(launches) == 1
    recent_launches.recent(conn)
    launches, ready = recent_launches.recent(conn, cached_only=True)
    assert ready is True and launches[0]["horizons"][0]["sides"]["up"]


def test_kept_run_id_is_the_checked_horizon_then_the_last_finished_run(conn):
    _run(conn, "a", horizon=1, started="2026-12-01 08:00:00", final=(0.1, 0.9))
    _run(conn, "b", horizon=5, started="2026-12-01 09:00:00")
    _run(conn, "c", job="j2", horizon=1, started="2026-12-02 08:00:00")
    _run(conn, "d", job="j2", horizon=5, started="2026-12-02 09:00:00")
    _run(conn, "e", job="j3", status="failed")
    assert [recent_launches.kept_run_id(conn, j) for j in ("j1", "j2", "j3", "absent")] == ["a", "d", None, None]
