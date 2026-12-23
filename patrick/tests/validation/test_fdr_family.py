"""F05 -- the Benjamini-Hochberg family must contain EVERY target that was
tested, not only those that happen to carry a Diebold-Mariano p-value.

Before the fix, `tracking/stats.py::fdr_across_targets` built the family from
`dm_result` alone. DM is never computed in CPCV mode, so every CPCV-only
target silently left the family: m shrank, and with it every other target's
BH threshold (k/m * alpha) grew. Trying 20 targets in CPCV and 1 in
walk-forward was scored as if a single target had been tried.

A target without a p-value enters the family with p = 1 ("untestable"):
it can never be declared significant, but it counts in m -- the conservative
treatment of an unobserved test.

F05b (found in the same query): the per-target p-value was the MIN over
every run of that target. The minimum of k p-values is not uniform under
H0 (P(min <= p) = 1 - (1 - p)^k); re-running a target until one DM run
comes out significant was invisible. The per-target p-value is now the
Sidak-adjusted minimum 1 - (1 - p_min)^k (conservative under the positive
dependence between runs of the same target).
"""
from __future__ import annotations

import json

import pytest

from patrick.tracking import db as trackdb
from patrick.tracking import stats as trackstats


def _run(conn, run_id, target, scheme="walkforward", status="done", p_value=None):
    trackdb.upsert_snapshot(conn, "snap", "h", 0, 0, None)
    config = {"validation": {"scheme": scheme}}
    trackdb.create_run(conn, run_id, target=target, horizon=5, snapshot_id="snap",
                        config_json=json.dumps(config), config_hash="c", git_sha="g", seed=42)
    trackdb.finish_run(conn, run_id, status=status)
    if p_value is not None:
        trackdb.save_dm_result(conn, run_id, {"baseline": "BASELINE_persistence", "dm_stat": -2.0,
                                               "p_value": p_value}, kind="class_specific", sample="holdout")


def test_cpcv_only_targets_count_in_the_bh_family(conn):
    _run(conn, "wf", "^A", p_value=0.02)
    for i in range(4):
        _run(conn, f"cpcv{i}", f"^C{i}", scheme="cpcv")
    fdr = trackstats.fdr_across_targets(conn, alpha=0.10)
    assert fdr["n_tested"] == 5
    assert fdr["n_untestable"] == 4
    assert fdr["results"]["^A"]["adjusted_p_value"] == pytest.approx(0.05)     # p unilatéral (corrigé le 2026-10-07) : p bilatéral / 2 quand dm_stat < 0 (0,01), x m = 5
    for i in range(4):
        r = fdr["results"][f"^C{i}"]
        assert r["untestable"] and not r["significant"]


def test_family_excludes_targets_whose_runs_never_completed(conn):
    _run(conn, "wf", "^A", p_value=0.02)
    _run(conn, "crashed", "^B", status="failed")
    fdr = trackstats.fdr_across_targets(conn)
    assert fdr["n_tested"] == 1
    assert "^B" not in fdr["results"]


def test_repeated_runs_of_a_target_are_sidak_adjusted_not_min_picked(conn):
    for i, p in enumerate((0.03, 0.40, 0.70)):
        _run(conn, f"r{i}", "^A", p_value=p)
    fdr = trackstats.fdr_across_targets(conn, alpha=0.10)
    r = fdr["results"]["^A"]
    assert r["best_run_p_value"] == pytest.approx(0.015)     # p unilatéral (corrigé le 2026-10-07) : p bilatéral / 2 quand dm_stat < 0
    assert r["n_runs_with_p_value"] == 3
    assert r["p_value"] == pytest.approx(1 - (1 - 0.015) ** 3)


def test_no_p_value_anywhere_is_reported_as_not_computable(conn):
    _run(conn, "c", "^C", scheme="cpcv")
    fdr = trackstats.fdr_across_targets(conn)
    assert fdr["n_with_p_value"] == 0
    assert fdr["n_bh_significant"] == 0


# --- ADR 0036 : le DM sur le Brier dans la famille, le 0/1 en repli -----------------------------------------------------

def _brier(conn, run_id, p_value, dm_stat=-2.0):
    trackdb.save_dm_brier(conn, run_id, {"baseline": "train_up_rate", "brier_model": 0.23, "brier_baseline": 0.25,
                                         "dm_stat": dm_stat, "p_value": p_value, "n_obs": 240})


def test_a_run_with_a_brier_test_is_judged_on_it_not_on_its_zero_one_test(conn):
    _run(conn, "r1", "^A", p_value=0.80)           # 0/1 : rien
    _brier(conn, "r1", 0.02)                       # Brier : p unilatérale 0,01
    fdr = trackstats.fdr_across_targets(conn, alpha=0.10)
    r = fdr["results"]["^A"]
    assert r["best_run_p_value"] == pytest.approx(0.01)
    assert r["n_runs_with_p_value"] == 1           # une p-value par run, jamais les deux
    assert r["test_used"] == "brier" and r["baseline"] == "taux de hausse de l'entraînement"
    assert fdr["test"] == "brier" and fdr["n_by_test"] == {"brier": 1, "zero_one": 0}


def test_a_run_without_a_brier_test_falls_back_to_zero_one(conn):
    _run(conn, "old", "^A", p_value=0.02)          # run d'avant le Brier
    _run(conn, "new", "^A", p_value=0.90)
    _brier(conn, "new", 0.60)
    fdr = trackstats.fdr_across_targets(conn, alpha=0.10)
    r = fdr["results"]["^A"]
    assert r["n_runs_with_p_value"] == 2           # Sidak sur les deux runs, chacun avec SON test
    assert r["best_run_p_value"] == pytest.approx(0.01)
    assert r["test_used"] == "zero_one"


def test_a_brier_test_saying_worse_is_not_a_discovery(conn):
    _run(conn, "r1", "^A", p_value=0.50)
    _brier(conn, "r1", 0.001, dm_stat=3.4)         # significativement PIRE que le taux de base
    r = trackstats.fdr_across_targets(conn, alpha=0.10)["results"]["^A"]
    assert r["best_run_p_value"] == pytest.approx(1 - 0.0005)
    assert not r["significant"]


def test_a_brier_only_run_enters_the_family_and_zero_one_mode_ignores_it(conn):
    _run(conn, "r1", "^A")                          # pas de DM 0/1 calculable
    _brier(conn, "r1", 0.02)
    assert not trackstats.fdr_across_targets(conn)["results"]["^A"]["untestable"]
    old = trackstats.fdr_across_targets(conn, test="zero_one")
    assert old["results"]["^A"]["untestable"] and old["test"] == "zero_one"
    assert trackstats.fdr_across_targets(conn, kind="common")["results"]["^A"]["untestable"]   # « common » reste en 0/1
    with pytest.raises(ValueError):
        trackstats.fdr_across_targets(conn, test="auc")


def test_the_run_page_names_the_test_and_baseline_behind_the_bh_rank(tmp_path, monkeypatch):
    from page_support import FullPageClient as TestClient

    from patrick.webapp.app import app

    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "patrick.db"))
    conn = trackdb.connect(str(tmp_path / "patrick.db"))
    _run(conn, "run1", "^VIX", p_value=0.80)
    _brier(conn, "run1", 0.02)
    conn.close()
    html_ = TestClient(app).get("/runs/run1/detail").text
    assert "DM sur le Brier de P(hausse)" in html_
    assert "taux de hausse de l&#39;entraînement" in html_ or "taux de hausse de l'entraînement" in html_


def test_the_second_reading_leaves_untested_targets_out_and_changes_nothing_else(conn):
    """CO30 (lot J) : les cibles sans test pèsent dans la lecture officielle ; la seconde lecture dit ce que cette prudence coûte."""
    from patrick.tracking import stat_health

    _run(conn, "wf", "^A", p_value=0.10)                      # unilatérale 0,05 : x 5 cibles = 0,25 ; seule = 0,05
    for i in range(4):
        _run(conn, f"cpcv{i}", f"^C{i}", scheme="cpcv")
    official = trackstats.fdr_across_targets(conn, alpha=0.10)
    second = trackstats.fdr_across_targets(conn, alpha=0.10, testable_only=True)
    assert official["n_tested"] == 5 and official["n_bh_significant"] == 0
    assert second["n_tested"] == 1 and second["n_untestable"] == 0 and second["n_bh_significant"] == 1
    fam = stat_health.overview(conn)["families"][0]
    assert (fam["n_bh"], fam["n_bh_testable"], fam["n_untestable"]) == (0, 1, 4)
