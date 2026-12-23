"""Paquet 10 des 200 idées : affichage d'un run -- bandeau « niveau de preuve » (D1), AUC corrigée du biais du gagnant (D2), fiabilité
pli par pli (D3), confusion 4×4 lue par direction (D4), logits du PBO (D5), table de l'ensemble de confiance (D6), entonnoir des essais
(D7), frise des lectures du holdout (D8), carte des Jaccard pli × pli (D9), diff des configurations (D11), carte de régimes des
champions (D19) et coût de calcul (D48)."""
from __future__ import annotations

import json

import numpy as np
import pytest
from fastapi.testclient import TestClient
from page_support import FullPageClient

from patrick.config.schema import RunConfig
from patrick.core import compute_cost
from patrick.selection.stability import feature_selection_stability
from patrick.tracking import champions as trackchampions
from patrick.tracking import config_diff
from patrick.tracking import db as trackdb
from patrick.tracking import stats as trackstats
from patrick.validation.pbo import compute_pbo, logit_histogram
from patrick.validation.winner_bias import deflated_auc
from patrick.webapp import forms

# --- fonctions pures ------------------------------------------------------------------------------------------------------------------


def test_the_logit_histogram_counts_every_partition_and_the_overfit_ones():
    perf = np.random.default_rng(0).normal(size=(6, 8))
    hist = logit_histogram(perf)
    pbo = compute_pbo(perf)
    assert hist["n"] == pbo["n_combinations"] == sum(hist["counts"]) == 70
    assert hist["n_overfit"] / hist["n"] == pytest.approx(pbo["pbo"], abs=1e-4)          # même partition que le PBO
    assert len(hist["edges"]) == len(hist["counts"]) + 1 and hist["edges"][0] == -4.0
    assert logit_histogram(np.ones((1, 4))) is None


def test_the_jaccard_matrix_is_symmetric_with_ones_on_the_diagonal():
    out = feature_selection_stability({2: ["a", "b"], 1: ["a", "b", "c"], 3: ["d"]})
    pw = out["pairwise_matrix"]
    assert pw["folds"] == [1, 2, 3]
    m = np.array(pw["matrix"])
    assert (np.diag(m) == 1).all() and (m == m.T).all()
    assert m[0, 1] == pytest.approx(2 / 3, abs=1e-4) and m[0, 2] == 0.0
    assert np.mean([m[0, 1], m[0, 2], m[1, 2]]) == pytest.approx(out["mean_jaccard"], abs=1e-4)      # arrondi à 4 décimales


def test_config_differences_list_only_the_keys_that_change():
    a = {"name": "a", "validation": {"n_wf_folds": 4, "scheme": "walkforward"}, "models": {"algos": ["XGBoost"]}}
    b = {"name": "b", "validation": {"n_wf_folds": 6, "scheme": "walkforward"}, "models": {"algos": ["XGBoost"]}, "extra": True}
    diff = {d["path"]: d["cells"] for d in config_diff.differences([a, b])}
    assert diff == {"name": ["a", "b"], "validation.n_wf_folds": ["4", "6"], "extra": ["—", "true"]}
    assert config_diff.differences([a]) == [] and config_diff.differences([a, a]) == []
    text = config_diff.unified(a, b, "a", "b")
    assert "-  n_wf_folds: 4" in text and "+  n_wf_folds: 6" in text
    assert config_diff.unified(a, a) == ""


def test_compute_cost_measures_cpu_and_peak_memory():
    before = compute_cost.cpu_seconds()
    sum(i * i for i in range(300_000))
    assert compute_cost.cpu_seconds() >= before
    peak = compute_cost.peak_rss_mb()
    assert peak is None or peak > 10


# --- base -----------------------------------------------------------------------------------------------------------------------------


def _run(conn, run_id="r1", target="^TEST", horizon=5, config=None):
    trackdb.upsert_snapshot(conn, "snap", "h", None, None, None)
    trackdb.create_run(conn, run_id, target=target, horizon=horizon, snapshot_id="snap", config_json=json.dumps(config or {}),
                       config_hash="h", git_sha="s", seed=1)


def test_holdout_access_log_orders_reads_and_places_them_on_the_strip(conn):
    _run(conn)
    assert trackstats.holdout_access_log(conn, "^TEST", 5)["rows"] == []
    for when, purpose in (("2026-01-01 10:00:00", "final_eval"), ("2026-01-11 10:00:00", "champion_duel_challenger"),
                          ("2026-01-06 10:00:00", "diagnostic")):
        trackdb.record_holdout_access(conn, "^TEST", 5, purpose, run_id="r1", n_rows=250)
        conn.execute("UPDATE holdout_access SET accessed_at = ? WHERE access_id = (SELECT MAX(access_id) FROM holdout_access)", (when,))
    conn.commit()
    trackdb.record_holdout_access(conn, "^TEST", 20, "final_eval", run_id="r1")       # autre horizon : pas dans la frise
    log = trackstats.holdout_access_log(conn, "^TEST", 5)
    assert [r["purpose"] for r in log["rows"]] == ["final_eval", "diagnostic", "champion_duel_challenger"]
    assert [r["pos"] for r in log["rows"]] == [0.0, 50.0, 100.0]
    assert (log["first"][:10], log["last"][:10], log["truncated"]) == ("2026-01-01", "2026-01-11", False)
    assert trackstats.holdout_access_log(conn, "^TEST", 5, limit=2)["truncated"] is True


def test_compute_cost_and_jaccard_matrix_are_stored_and_read_back(conn):
    from patrick.tracking import history
    _run(conn)
    trackdb.finish_run(conn, "r1", status="done", n_trials=1)
    conn.execute("UPDATE run SET started_at = datetime(finished_at, '-100 seconds') WHERE run_id = 'r1'")
    conn.commit()
    assert history.phase_breakdown_for_run(conn, "r1")["cpu_s"] is None                # run antérieur : rien d'inventé
    trackdb.record_compute_cost(conn, "r1", 250.04, 812.5)
    pb = history.phase_breakdown_for_run(conn, "r1")
    assert (pb["cpu_s"], pb["peak_rss_mb"], pb["cores"]) == (250.0, 812.5, 2.5)
    stab = feature_selection_stability({1: ["a"], 2: ["a", "b"]})
    trackdb.save_feature_stability(conn, "r1", stab["mean_jaccard"], 2, stab["selection_freq"], stab["pairwise_matrix"])
    assert trackdb.get_feature_stability(conn, "r1")["pairwise"] == {"folds": [1, 2], "matrix": [[1.0, 0.5], [0.5, 1.0]],
                                                                     "mean_rank_spearman": 1.0, "consecutive_rank_spearman": [1.0],  # I45
                                                                     "fold_features": [["a"], ["a", "b"]]}                          # VI9
    trackdb.save_feature_stability(conn, "r1", stab["mean_jaccard"], 2, stab["selection_freq"])
    assert trackdb.get_feature_stability(conn, "r1")["pairwise"] is None


def test_winner_bias_of_a_trial_uses_its_holdout_rows_and_the_readers(conn):
    _run(conn)
    tid = trackdb.create_trial(conn, "r1", "GLOBAL", "XGBoost", "none", 3, "shap")
    y = [3, 0] * 200
    days = [str(d) + " 00:00:00" for d in np.arange(np.datetime64("2024-01-01"), np.datetime64("2024-01-01") + np.timedelta64(400, "D"))]
    trackdb.add_predictions(conn, tid, 0, "holdout", days, y, y)
    assert trackchampions.winner_bias(conn, tid, "^TEST", 5, None) is None
    expected = deflated_auc(0.6, 400, 5, 0.5, 4)
    assert trackchampions.winner_bias(conn, tid, "^TEST", 5, 0.6, n_readers=4) == expected
    assert expected["adjusted"] < 0.6 and expected["n_readers"] == 4
    for run_id in ("a", "b", "c"):
        trackdb.record_holdout_access(conn, "^TEST", 5, "final_eval", run_id=run_id)
    assert trackchampions.winner_bias(conn, tid, "^TEST", 5, 0.6)["n_readers"] == 3     # lecteurs lus dans le registre


# --- pages ----------------------------------------------------------------------------------------------------------------------------


@pytest.fixture
def web(tmp_path, monkeypatch):
    db_path = str(tmp_path / "patrick.db")
    monkeypatch.setenv("PATRICK_DB_PATH", db_path)
    monkeypatch.setenv("PATRICK_STORE_ROOT", str(tmp_path / "store"))
    connection = trackdb.connect(db_path)
    yield connection
    connection.close()


def _page_run(conn, run_id="p10", target="^TEST", horizon=1, name="p10", folds=3):
    config = RunConfig.model_validate({"name": name, "objective": {"target_symbol": target, "horizons": [horizon], "regimes": ["GLOBAL"]},
                                       "validation": {"n_wf_folds": folds}}).model_dump(mode="json")
    _run(conn, run_id, target, horizon, config)
    trackdb.finish_run(conn, run_id, status="done", n_trials=1)
    tid = trackdb.create_trial(conn, run_id, "GLOBAL", "XGBoost", "SMOTE", 3, "shap")
    trackdb.add_fold_metrics(conn, tid, 1, "test", {"F1_dir": 0.55})
    trackdb.add_fold_metrics(conn, tid, 0, "holdout", {"F1_dir": 0.6, "AUC_dir": 0.62, "Brier_up": 0.23, "MCC_4cls": 0.05,
                                                        "Acc_dir_p": 0.56})
    trackdb.mark_best_trial(conn, tid)
    rng = np.random.default_rng(3)
    y = rng.integers(0, 4, 300)
    days = [str(d) + " 00:00:00" for d in np.arange(np.datetime64("2025-01-01"), np.datetime64("2025-01-01") + np.timedelta64(300, "D"))]
    trackdb.add_predictions(conn, tid, 0, "holdout", days, y.astype(float), y.astype(float), p_up=list(rng.random(300)))
    return tid


def test_the_run_page_shows_the_packet_10_blocks(web):
    tid = _page_run(web)
    for k, (when, purpose) in enumerate((("2026-01-01 10:00:00", "final_eval"), ("2026-02-01 10:00:00", "champion_duel_champion"))):
        trackdb.record_holdout_access(web, "^TEST", 1, purpose, run_id="p10" if k == 0 else "other", holdout_start="2025-01-01",
                                      holdout_end="2025-10-27", n_rows=300)
        web.execute("UPDATE holdout_access SET accessed_at = ? WHERE access_id = (SELECT MAX(access_id) FROM holdout_access)", (when,))
    web.commit()
    stab = feature_selection_stability({1: ["a", "b"], 2: ["a"], 3: ["a", "c"]})
    trackdb.save_feature_stability(web, "p10", stab["mean_jaccard"], 3, stab["selection_freq"], stab["pairwise_matrix"])
    trackdb.record_compute_cost(web, "p10", 125.0, 640.0)
    assert tid

    html = TestClient(app_client()).get("/runs/p10/detail").text
    assert "predictions_pop.js" in html                                                      # AF33 : les chiffres du bandeau sont en bulle
    assert "data-evidence" in html and "/fragments/run-evidence/p10" in html                  # D1 : bandeau, DSR et MCS chargés après
    assert "AUC du holdout, biais du gagnant retiré" in html                                # D2 : 2 runs ont lu ce holdout
    assert "Frise des 2 lectures du holdout de cette cible (2026-01-01 → 2026-02-01)" in html   # D8
    assert "duel : champion" in html and "évaluation finale" in html and "ha-this-row" in html
    assert 'class="jacc-map"' in html and "pli 3" in html and "--j: 0.5" in html               # D9
    assert "125 s de CPU" in html and "640 Mo" in html                                       # D48


def test_family_weights_by_fold_follow_the_selector_rank_and_sum_to_one():
    """VI9 : sur n variables retenues, la 1re pèse n et la dernière 1 ; les poids d'un pli somment à 1 ; familles triées par poids."""
    from patrick.analysis.sec_meta import families_by_fold, feature_family
    a, b, c = "^GSPC_ret_5d", "^VIX_vol_21d", "CL=F_rsi_14"            # momentum, volatilité réalisée, oscillateur
    assert (feature_family(a), feature_family(b), feature_family(c)) == ("momentum", "volatility", "oscillator")
    stab = feature_selection_stability({1: [a, b], 2: [b, a, c], 3: []})
    out = families_by_fold(stab["pairwise_matrix"])
    assert out["folds"] == [1, 2, 3] and out["n_features"] == [2, 3, 0]
    by_fam = {f["family"]: f["shares"] for f in out["families"]}
    assert by_fam["momentum"] == [pytest.approx(2 / 3, abs=1e-4), pytest.approx(2 / 6, abs=1e-4), 0.0]
    assert by_fam["volatility"] == [pytest.approx(1 / 3, abs=1e-4), pytest.approx(3 / 6, abs=1e-4), 0.0]
    assert by_fam["oscillator"] == [0.0, pytest.approx(1 / 6, abs=1e-4), 0.0]
    for k in range(2):
        assert sum(shares[k] for shares in by_fam.values()) == pytest.approx(1.0, abs=1e-3)
    assert [f["family"] for f in out["families"]] == ["momentum", "volatility", "oscillator"]
    assert out["max"] == pytest.approx(2 / 3, abs=1e-4)
    old = {k: v for k, v in stab["pairwise_matrix"].items() if k != "fold_features"}        # run d'avant le 19/12 : rien d'inventé
    assert families_by_fold(old) is None and families_by_fold(None) is None


def test_the_run_page_shows_family_weights_by_fold_or_says_they_are_not_recorded(web):
    _page_run(web)
    stab = feature_selection_stability({1: ["^GSPC_ret_5d", "^VIX_vol_21d"], 2: ["^VIX_vol_21d"], 3: ["^GSPC_ret_5d"]})
    trackdb.save_feature_stability(web, "p10", stab["mean_jaccard"], 3, stab["selection_freq"], stab["pairwise_matrix"])
    client = TestClient(app_client())
    html = client.get("/runs/p10/detail").text
    assert 'class="fam-map"' in html and "Rendements passés" in html and "Volatilité réalisée" in html
    plain = html.replace("\u202f", " ").replace("\xa0", " ")              # espace insécable avant « % » (format français)
    assert "67 %" in plain and "100 %" in plain and "Poids de chaque famille" in html
    assert "non enregistré pour ce run" not in html
    en = client.get("/runs/p10/detail?lang=en").text
    assert "Past returns" in en and "Weight of each family" in en and "67%" in en
    old = {k: v for k, v in stab["pairwise_matrix"].items() if k != "fold_features"}
    trackdb.save_feature_stability(web, "p10", stab["mean_jaccard"], 3, stab["selection_freq"], old)
    html = client.get("/runs/p10/detail").text
    assert 'class="fam-map"' not in html and "non enregistré pour ce run" in html


def test_a_run_without_measures_says_so_rather_than_inventing_them(web):
    _page_run(web)
    html = TestClient(app_client()).get("/runs/p10/detail").text
    assert "Coût de calcul non mesuré" in html
    assert "biais du gagnant retiré" not in html                                            # un seul lecteur : rien à corriger
    assert "ha-frise" not in html and "jacc-map" not in html


def test_the_evidence_fragment_and_the_champion_regime_map_answer(web):
    _page_run(web)
    html = FullPageClient(app_client()).get("/fragments/run-evidence/p10").text
    assert "DSR" in html or "Sharpe" in html
    assert FullPageClient(app_client()).get("/fragments/run-evidence/inconnu").status_code == 404
    symbol = next(iter(forms.TARGET_SOURCE_BY_SYMBOL))
    regimes = FullPageClient(app_client()).get(f"/fragments/champion-regimes/{symbol}").text
    assert "Aucun champion pour cet actif." in regimes
    assert FullPageClient(app_client()).get("/fragments/champion-regimes/PAS_UN_ACTIF").status_code == 404


def test_the_compare_page_lists_the_configuration_keys_that_differ(web):
    _page_run(web, "c1", name="premier", folds=3)
    _page_run(web, "c2", name="second", folds=5)
    html = TestClient(app_client()).get("/compare-runs?run_ids=c1&run_ids=c2").text
    assert 'id="config-diff"' in html and "validation.n_wf_folds" in html
    assert "Diff unifié des deux YAML complets" in html and "cfg-add" in html


def app_client():
    from patrick.webapp.app import app
    return app


def test_the_regime_map_is_only_requested_when_its_block_is_opened(web):
    symbol = next(iter(forms.TARGET_SOURCE_BY_SYMBOL))
    page = TestClient(app_client()).get(f"/targets/{symbol}").text
    assert 'data-lazy-open="/fragments/champion-regimes/' in page                           # D19 : ~5 s par champion
    assert 'data-lazy-url="/fragments/champion-regimes/' not in page
