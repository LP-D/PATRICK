"""IV22 : le rapport HTML sort d'un gabarit ; les deux schémas de validation s'écrivent, et tout texte venu de la base est échappé."""
from __future__ import annotations

import json
from unittest import mock

import pytest

from patrick.tracking import report

HOSTILE = "<script>alert('x')</script>"


def _render(config: dict, job_stats: dict | None) -> str:
    trial = {"trial_id": 1, "regime": HOSTILE, "algo": "LightGBM", "sampler": "SMOTE", "n_features": 12, "selector": "shap", "params": {},
             "is_best": True, "test_metrics": {"F1_dir": 0.51234, "n_train": 900.0, "effective_n_train": 90.0}, "holdout_metrics": {}}
    run = {"run_id": "r1", "snapshot_id": HOSTILE, "job_id": "j", "config_json": json.dumps(config), "lib_versions": None, "target": "^T",
           "horizon": 5, "status": "done", "config_hash": "h", "git_sha": "g", "seed": 1, "started_at": None, "finished_at": None, "n_trials": None}
    paths = {"n_paths": 5, "median": 0.5, "q05": 0.4, "q95": 0.6, "std": 0.05}
    fdr = {"alpha": 0.1, "n_tested": 2, "n_raw_significant": 1, "n_bh_significant": 0,
           "results": {"^T": {"p_value": 0.02, "adjusted_p_value": 0.2, "rank": 1, "significant": False}}}
    with (mock.patch.object(report.trackdb, "connect"), mock.patch.object(report.trackdb, "get_run", return_value=run),
          mock.patch.object(report, "_trials_for_run", return_value=[trial]), mock.patch.object(report, "_job_stats_for_run", return_value=job_stats),
          mock.patch.object(report.history, "_path_distribution_for_trial", return_value=paths),
          mock.patch.object(report.history, "_baselines_for_run", return_value=[{"baseline": "persistance", "metrics": {"F1_dir": 0.4}}]),
          mock.patch.object(report.trackholdout, "spearman_test_vs_holdout", return_value={"n_trials": 3, "rho": 0.5, "p_value": 0.2}),
          mock.patch.object(report.trackdb, "list_data_quality_issues", return_value=[]),
          mock.patch.object(report.trackdb, "get_feature_stability", return_value=None),
          mock.patch.object(report.trackstats, "fdr_across_targets", return_value=fdr)):
        return report.generate_report_html("r1")


@pytest.mark.parametrize(("config", "expected"), [
    ({"name": "essai"}, ["walk-forward", "0.5123", "p-value = 0.0300", "IC 90%", "(ratio 10.0%)"]),
    ({"validation": {"scheme": "cpcv", "n_groups": 6, "k_test_groups": 2}}, ["N=6 groupes", "médiane=0.5000", "sans objet en mode CPCV"]),
])
def test_the_report_is_written_for_both_schemes_and_escapes_the_database(config, expected):
    stats = {"holdout": {"F1_dir": 0.5}, "cumulative_trials": 12,
             "diebold_mariano": {"asset_class": "equity", "class_specific": {"p_value": 0.03, "baseline": HOSTILE}, "common": None},
             "pbo": {"n_blocks": 4, "pbo": 0.25, "reliability": {"ok": True, "n_combinations": 9, "ci_low": 0.1, "ci_high": 0.8, "bootstrap_std": 0.2}}}
    page = _render(config, stats)
    for text in expected:
        assert text in page
    assert HOSTILE not in page and "&lt;script&gt;" in page


def test_a_run_without_job_says_so_instead_of_inventing_numbers():
    assert "Non disponible : run lancé hors interface web" in _render({}, None)
