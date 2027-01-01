"""Phase 7 (interface) -- test de fumée FastAPI des nouvelles pages
d'historique (`/runs`, `/runs/{id}`, `/targets/{ticker}`, `/universe`) : rend
les gabarits Jinja pour de vrai sur une base pré-remplie directement (pas de
run pipeline réel, contrairement à `test_webapp_smoke.py`) -- rapide, suffit à
détecter une erreur de gabarit/route."""
from __future__ import annotations

import json
import re

from fastapi.testclient import TestClient

from patrick.tracking import db
from patrick.tracking import history as trackhistory
from patrick.webapp.app import app
from patrick.webapp.forms import default_config_dict


def _menu(html: str, run_id: str) -> set[str]:
    """Ce que le menu d'actions propose pour ce run (`data-run-menu` de sa ligne, PE6)."""
    row = re.search(rf'<tr class="history-row[^>]*data-run-id="{re.escape(run_id)}".*?</tr>', html, re.DOTALL).group(0)
    return set(re.search(r'data-run-menu="([^"]*)"', row).group(1).split())


def _seed_db(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "patrick.db"))
    conn = db.connect(str(tmp_path / "patrick.db"))
    config = default_config_dict()
    config["name"] = "vix_smoke"
    config["objective"].update({"target_symbol": "^VIX", "horizons": [5], "regimes": ["GLOBAL"]})
    config["models"]["algos"] = ["RandomForest"]
    config["sampler"]["candidates"] = ["SMOTE"]
    db.upsert_snapshot(conn, "snap1", "hash1", None, None, None)
    db.create_run(conn, "run1", "^VIX", 5, "snap1", json.dumps(config), "cfghash", "sha", 42)
    trial_id = db.create_trial(conn, "run1", "GLOBAL", "RandomForest", "SMOTE", 8, "shap")
    db.mark_best_trial(conn, trial_id)
    db.add_fold_metrics(conn, trial_id, 1, "test", {"F1_dir": 0.6, "AUC_dir": 0.60})
    db.add_fold_metrics(conn, trial_id, 2, "test", {"F1_dir": 0.62, "AUC_dir": 0.62})
    db.add_fold_metrics(conn, trial_id, 0, "holdout", {"F1_dir": 0.55})
    db.add_baseline_metrics(conn, "run1", "majority", "test", {"F1_dir": 0.5})
    db.save_dm_result(conn, "run1", {"baseline": "majority", "dm_stat": -2.1, "p_value": 0.03}, sample="holdout")
    db.finish_run(conn, "run1", status="done", n_trials=1)

    config_cpcv = default_config_dict()
    config_cpcv["name"] = "vix_cpcv_smoke"
    config_cpcv["objective"].update({"target_symbol": "^VIX", "horizons": [10], "regimes": ["GLOBAL"]})
    config_cpcv["models"]["algos"] = ["XGBoost"]
    config_cpcv["validation"].update({"scheme": "cpcv", "n_groups": 7, "k_test_groups": 2})
    db.upsert_snapshot(conn, "snap2", "hash2", None, None, None)
    db.create_run(conn, "run2", "^VIX", 10, "snap2", json.dumps(config_cpcv), "cfghash2", "sha", 42)
    trial_id2 = db.create_trial(conn, "run2", "GLOBAL", "XGBoost", "SMOTE", 6, "shap")
    db.mark_best_trial(conn, trial_id2)
    for path_id in range(6):
        db.add_fold_metrics(conn, trial_id2, path_id, "test_path", {"F1_dir": 0.5 + path_id * 0.01})
    db.finish_run(conn, "run2", status="done", n_trials=1)
    conn.close()


def test_runs_explorer_lists_seeded_runs(tmp_path, monkeypatch):
    _seed_db(tmp_path, monkeypatch)
    client = TestClient(app)
    resp = client.get("/runs")
    assert resp.status_code == 200
    assert "run1" in resp.text or "vix_smoke" in resp.text
    assert "run2" in resp.text or "vix_cpcv_smoke" in resp.text


def test_runs_explorer_renames_model_without_changing_results(tmp_path, monkeypatch):
    _seed_db(tmp_path, monkeypatch)
    client = TestClient(app)

    response = client.post("/runs/run1/rename", data={"name": "VIX finaliste"})

    assert response.status_code == 200
    history_page = client.get("/runs")
    assert "VIX finaliste" in history_page.text
    detail_page = client.get("/runs/run1")
    assert detail_page.status_code == 200
    assert "0.015" in detail_page.text            # p unilatérale (bilatérale 0,03, modèle meilleur)


def test_runs_explorer_rejects_empty_rename(tmp_path, monkeypatch):
    _seed_db(tmp_path, monkeypatch)
    response = TestClient(app).post("/runs/run1/rename", data={"name": "  "})
    assert response.status_code == 400


def test_renamed_model_name_is_escaped_in_history(tmp_path, monkeypatch):
    _seed_db(tmp_path, monkeypatch)
    client = TestClient(app)

    response = client.post("/runs/run1/rename", data={"name": "<script>alert(1)</script>"})

    assert response.status_code == 200
    history_page = client.get("/runs")
    assert "<script>alert(1)</script>" not in history_page.text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in history_page.text


def test_runs_explorer_deletes_non_champion_and_preserves_archive(tmp_path, monkeypatch):
    _seed_db(tmp_path, monkeypatch)
    client = TestClient(app)

    response = client.post("/runs/run2/delete")

    assert response.status_code == 200
    assert "vix_cpcv_smoke" not in client.get("/runs").text
    conn = db.connect(str(tmp_path / "patrick.db"))
    assert db.get_run(conn, "run2") is None
    archive = conn.execute(
        "SELECT role, pruned FROM model_archive WHERE run_id = 'run2'"
    ).fetchone()
    assert archive == ("user_deleted", 1)
    assert conn.execute("SELECT COUNT(*) FROM trial_registry WHERE run_id = 'run2'").fetchone()[0] > 0
    conn.close()


def test_runs_explorer_protects_current_model_from_deletion(tmp_path, monkeypatch):
    _seed_db(tmp_path, monkeypatch)
    conn = db.connect(str(tmp_path / "patrick.db"))
    conn.execute("UPDATE trial SET artifact_path = 'missing-model.joblib' WHERE run_id = 'run1'")
    conn.commit()
    conn.close()

    response = TestClient(app).post("/runs/run1/delete")

    assert response.status_code == 409
    conn = db.connect(str(tmp_path / "patrick.db"))
    assert db.get_run(conn, "run1") is not None
    conn.close()


def test_runs_explorer_filters_by_scheme(tmp_path, monkeypatch):
    _seed_db(tmp_path, monkeypatch)
    client = TestClient(app)
    resp = client.get("/runs", params={"scheme": "cpcv"})
    assert resp.status_code == 200
    assert "vix_cpcv_smoke" in resp.text
    assert "vix_smoke" not in resp.text


def test_history_filters_by_query_algorithm_date_and_duration(tmp_path, monkeypatch):
    _seed_db(tmp_path, monkeypatch)
    client = TestClient(app)

    filtered = client.get("/runs", params={
        "q": "vix_smoke", "algo": "RandomForest", "started_after": "2000-01-01", "min_duration_s": 0,
    })
    assert filtered.status_code == 200
    assert "vix_smoke" in filtered.text
    assert "vix_cpcv_smoke" not in filtered.text

    none = client.get("/runs", params={"started_after": "2999-01-01"})
    assert none.status_code == 200
    assert "vix_smoke" not in none.text
    assert client.get("/runs", params={"min_duration_s": 10, "max_duration_s": 1}).status_code == 400


def test_run_comparison_renders_metrics_and_configuration(tmp_path, monkeypatch):
    _seed_db(tmp_path, monkeypatch)
    response = TestClient(app).get("/compare-runs", params={"run_ids": ["run1", "run2"]})
    assert response.status_code == 200
    assert "Comparaison de runs" in response.text
    assert "vix_smoke" in response.text
    assert "RandomForest" in response.text
    assert ">0.610<" in response.text            # AUC de direction moyenne des plis de test (panneau, ADR 0023)
    assert "XGBoost" in response.text


def test_comparison_names_the_method_rules_that_differ_and_shows_the_base_rate(tmp_path, monkeypatch):
    """D47 / D20 (200 idées) : deux runs de méthodes différentes (ici, 1-SE activée sur l'un seulement) font apparaître un bandeau qui
    nomme la règle ; le taux de base (part de hausses réelles) a sa ligne."""
    _seed_db(tmp_path, monkeypatch)
    conn = db.connect(str(tmp_path / "patrick.db"))
    cfg = json.loads(conn.execute("SELECT config_json FROM run WHERE run_id = 'run2'").fetchone()[0])
    cfg["selection"]["one_se_rule"] = not json.loads(conn.execute("SELECT config_json FROM run WHERE run_id = 'run1'").fetchone()[0])["selection"].get("one_se_rule", False)
    conn.execute("UPDATE run SET config_json = ? WHERE run_id = 'run2'", (json.dumps(cfg),))
    trial = conn.execute("SELECT trial_id FROM trial WHERE run_id = 'run1'").fetchone()[0]
    conn.executemany("INSERT INTO prediction (trial_id, ts, fold_index, split, y_true, y_pred, y_proba) VALUES (?, ?, 1, 'test', ?, 2, 0.6)",
                     [(trial, f"2024-01-{d:02d}", y) for d, y in ((2, 3), (3, 2), (4, 0), (5, 3))])
    conn.commit()
    conn.close()
    text = TestClient(app).get("/compare-runs", params={"run_ids": ["run1", "run2"]}).text
    assert 'data-method-mismatch="one_se_rule"' in text
    assert "Taux de base" in text and "75\u00a0%" in text


def test_run_comparison_requires_two_to_four_existing_runs(tmp_path, monkeypatch):
    _seed_db(tmp_path, monkeypatch)
    client = TestClient(app)
    assert client.get("/compare-runs", params={"run_ids": ["run1"]}).status_code == 400
    assert client.get("/compare-runs", params={"run_ids": ["run1", "missing"]}).status_code == 404


def test_launch_can_load_a_historical_config_for_editing(tmp_path, monkeypatch):
    _seed_db(tmp_path, monkeypatch)
    response = TestClient(app).get("/ml", params={"run_id": "run1"})
    assert response.status_code == 200
    assert "chargée comme base" in response.text
    assert 'value="^VIX"' in response.text
    assert 'value="RandomForest"' in response.text
    assert 'name="output_dir" value=""' in response.text


def test_run_detail_page_renders_for_walkforward_run(tmp_path, monkeypatch):
    _seed_db(tmp_path, monkeypatch)
    client = TestClient(app)
    resp = client.get("/runs/run1")
    assert resp.status_code == 200
    assert "vix_smoke" in resp.text
    assert "0.015" in resp.text  # p-value DM unilatérale (25/11)


def test_run_detail_shows_phase_durations_and_model_fit_counts(tmp_path, monkeypatch):
    _seed_db(tmp_path, monkeypatch)
    conn = db.connect(str(tmp_path / "patrick.db"))
    db.record_phase_timing(conn, "run1", "scan", started_at=0.0, finished_at=60.0)
    conn.close()

    response = TestClient(app).get("/runs/run1/detail")

    assert response.status_code == 200
    assert "Temps de calcul et budget exploration" in response.text
    assert "60 s" in response.text
    assert "fits de scan : 2" in response.text


def test_run_detail_page_renders_for_cpcv_run(tmp_path, monkeypatch):
    _seed_db(tmp_path, monkeypatch)
    client = TestClient(app)
    resp = client.get("/runs/run2")
    assert resp.status_code == 200
    assert "vix_cpcv_smoke" in resp.text


def test_run_detail_page_404_for_unknown_run(tmp_path, monkeypatch):
    _seed_db(tmp_path, monkeypatch)
    client = TestClient(app)
    resp = client.get("/runs/does-not-exist")
    assert resp.status_code == 404


# flexibility-gaps Gap 2: ?dm_alpha= overrides the DM significance
# threshold on both /runs/{run_id} (fallback) and /runs/{run_id}/detail --
# same tracking.history.DM_SIGNIFICANCE_ALPHA-sourced value as /predictions.

def test_run_detail_page_dm_alpha_query_param_changes_significance(tmp_path, monkeypatch):
    _seed_db(tmp_path, monkeypatch)
    client = TestClient(app)
    resp_default = client.get("/runs/run1/detail")
    assert resp_default.status_code == 200
    # Jinja autoescape turns "<" into "&lt;" in the rendered HTML.
    assert "significatif (p &lt; 0,05)" in resp_default.text

    resp_strict = client.get("/runs/run1/detail", params={"dm_alpha": "0.01"})
    assert resp_strict.status_code == 200
    assert "non significatif (p ≥ 0,01)" in resp_strict.text


def test_run_detail_page_rejects_invalid_dm_alpha(tmp_path, monkeypatch):
    _seed_db(tmp_path, monkeypatch)
    client = TestClient(app)
    resp = client.get("/runs/run1/detail", params={"dm_alpha": "1.0"})
    assert resp.status_code == 400


def test_run_page_fallback_accepts_dm_alpha_query_param(tmp_path, monkeypatch):
    """/runs/{run_id} (no job in run_manager -> fallback path) renders the
    same run_detail.html template -- must accept the same override,
    otherwise the template's comparison against an undefined value would
    raise."""
    _seed_db(tmp_path, monkeypatch)
    client = TestClient(app)
    resp = client.get("/runs/run1", params={"dm_alpha": "0.01"})
    assert resp.status_code == 200
    assert "non significatif (p ≥ 0,01)" in resp.text


# flexibility-gaps Gap 4: ?fdr_alpha= on /targets/{ticker} and
# /runs/{run_id}/detail (+ the /runs/{run_id} fallback) -- both already
# accepted fdr_alpha as a Python parameter (tracking.history.target_detail/
# run_detail, used by `patrick report --fdr-alpha`), no web route forwarded
# it before this. Both templates already read the resulting
# detail.fdr_result.alpha dynamically, so the effect is visible with no
# template change.

def test_target_page_fdr_alpha_query_param_reaches_fdr_result(tmp_path, monkeypatch):
    _seed_db(tmp_path, monkeypatch)
    client = TestClient(app)
    resp_default = client.get("/targets/^VIX")
    assert resp_default.status_code == 200
    assert "au seuil FDR 0.1" in resp_default.text

    resp_custom = client.get("/targets/^VIX", params={"fdr_alpha": "0.2"})
    assert resp_custom.status_code == 200
    assert "au seuil FDR 0.2" in resp_custom.text


def test_target_page_rejects_invalid_fdr_alpha(tmp_path, monkeypatch):
    _seed_db(tmp_path, monkeypatch)
    client = TestClient(app)
    resp = client.get("/targets/^VIX", params={"fdr_alpha": "0"})
    assert resp.status_code == 400


def test_run_detail_page_fdr_alpha_query_param_reaches_fdr_result(tmp_path, monkeypatch):
    _seed_db(tmp_path, monkeypatch)
    client = TestClient(app)
    resp_default = client.get("/runs/run1/detail")
    assert resp_default.status_code == 200
    assert "α=0.1)" in resp_default.text

    resp_custom = client.get("/runs/run1/detail", params={"fdr_alpha": "0.2"})
    assert resp_custom.status_code == 200
    assert "α=0.2)" in resp_custom.text


def test_run_detail_page_rejects_invalid_fdr_alpha(tmp_path, monkeypatch):
    _seed_db(tmp_path, monkeypatch)
    client = TestClient(app)
    resp = client.get("/runs/run1/detail", params={"fdr_alpha": "1.0"})
    assert resp.status_code == 400


def test_target_page_renders_with_history(tmp_path, monkeypatch):
    _seed_db(tmp_path, monkeypatch)
    client = TestClient(app)
    resp = client.get("/targets/^VIX")
    assert resp.status_code == 200
    assert "run1" in resp.text or "vix_smoke" in resp.text


def test_target_page_shows_real_fdr_correction_not_hardcoded_none(tmp_path, monkeypatch):
    """Bug trouve en verification navigateur (rapport de session precedente) :
    app.py::target_page construit son dict `detail` a la main avec
    `"target_fdr": None` code en dur (commentaire "Phase 5+: PBO/FDR requires
    stats.py"), au lieu d'appeler trackhistory.target_detail() -- qui, lui,
    calcule bien target_fdr via trackstats.fdr_across_targets(). Consequence :
    la branche warning/ok de target.html (p-value FDR non significative /
    significative) est INATTEIGNABLE en production, quelles que soient les
    donnees reelles -- run1/^VIX a pourtant un dm_result reel (p=0.03, seede
    par _seed_db) que trackhistory.target_detail() sait lire.

    Ce test compare la route reelle a ce que trackhistory.target_detail()
    calcule sur la MEME base -- pas juste "target_fdr n'est pas None" dans
    l'abstrait, mais que la page affiche la vraie p-value ajustee BH."""
    _seed_db(tmp_path, monkeypatch)

    conn = db.connect(str(tmp_path / "patrick.db"))
    expected = trackhistory.target_detail(conn, "^VIX")
    conn.close()
    assert expected["target_fdr"] is not None, (
        "precondition du test invalide : trackhistory.target_detail() devrait "
        "calculer un target_fdr reel a partir du dm_result seede par _seed_db"
    )

    client = TestClient(app)
    resp = client.get("/targets/^VIX")
    assert resp.status_code == 200
    expected_p = "{:.4f}".format(expected["target_fdr"]["adjusted_p_value"])
    assert expected_p in resp.text, (
        f"la p-value FDR ajustee reelle ({expected_p}) n'apparait pas dans la page -- "
        "target_page() ignore trackhistory.target_detail() et code target_fdr=None en dur"
    )


def test_target_page_renders_empty_state_without_history(tmp_path, monkeypatch):
    """^GSPC (pas AAPL) : univers réduit (feature/universe-reduction) --
    AAPL a été retiré avec tout le groupe "Actions individuelles", /targets/
    AAPL renvoie donc désormais 404 ("Cible inconnue") plutôt que la page
    vide que ce test vérifie. ^GSPC reste dans l'univers réduit et n'a pas
    de run seedé par _seed_db (seul ^VIX en a) -- même rôle que jouait AAPL."""
    _seed_db(tmp_path, monkeypatch)
    client = TestClient(app)
    resp = client.get("/targets/%5EGSPC")
    assert resp.status_code == 200
    assert "Aucun run pour cette cible" in resp.text


def test_universe_page_renders(tmp_path, monkeypatch):
    _seed_db(tmp_path, monkeypatch)
    client = TestClient(app)
    resp = client.get("/universe")
    assert resp.status_code == 200
    assert "Volatilité" in resp.text
    assert "VIX" in client.get("/fragments/universe-class", params={"classe": "Volatilité"}).text


def test_universe_page_translates_every_group_label(tmp_path, monkeypatch):
    """fix/cleanup-dead-references : `TARGET_GROUP_LABEL_KEYS` (i18n.py) ne
    couvrait pas "Devises"/"Matières premières (futures)" (groupes de
    l'univers réduit) -- le fallback f"group_{nom}" (app.py::universe_page)
    ne correspond à aucune clé i18n, donc `t()` renvoyait la clé brute,
    affichée littéralement sur la page."""
    _seed_db(tmp_path, monkeypatch)
    client = TestClient(app)
    resp = client.get("/universe")
    assert resp.status_code == 200
    assert "group_" not in resp.text


def test_target_page_renders_empty_drift_state_without_phase_timing(tmp_path, monkeypatch):
    """_seed_db() never calls db.record_phase_timing() -- the drift section
    must degrade to its explicit empty state, not error, when a target has
    runs but no `run_phase_timing` row (pre-migration-0016 runs, or a run
    still in progress)."""
    _seed_db(tmp_path, monkeypatch)
    client = TestClient(app)
    resp = client.get("/targets/^VIX")
    assert resp.status_code == 200
    assert "Aucune donnée de chronométrage de sous-phase" in resp.text
    assert "drift-chart" not in resp.text


def test_target_page_renders_drift_chart_with_phase_timing(tmp_path, monkeypatch):
    """P9 -- once `run_phase_timing` rows exist for the target's run(s), the
    chart host must render and the raw points must reach the page as
    JSON for drift.js to consume (window.DRIFT_POINTS)."""
    _seed_db(tmp_path, monkeypatch)
    conn = db.connect(str(tmp_path / "patrick.db"))
    db.record_phase_timing(conn, "run1", "scan", started_at=0.0, finished_at=60.0)
    db.record_phase_timing(conn, "run1", "tuning", started_at=60.0, finished_at=90.0)
    conn.close()

    client = TestClient(app)
    resp = client.get("/targets/^VIX")
    assert resp.status_code == 200
    assert 'id="drift-chart"' in resp.text
    assert '"phase": "scan"' in resp.text
    assert '"duration_s": 60' in resp.text
    assert "/static/drift.js" in resp.text


def test_history_table_renders_html_and_side_panel_fragment(tmp_path, monkeypatch):
    _seed_db(tmp_path, monkeypatch)
    client = TestClient(app)

    page = client.get("/runs").text
    assert "&lt;span" not in page and "&lt;a href" not in page
    assert _menu(page, "run1") >= {"rename", "delete"}

    panel = client.get("/runs/run1/panel")
    assert panel.status_code == 200
    assert "vix_smoke" in panel.text and "/runs/run1/detail" in panel.text
    assert client.get("/runs/missing/panel").status_code == 404


def test_the_target_page_marks_the_champion_runs_on_the_drift_chart(tmp_path, monkeypatch):
    _seed_db(tmp_path, monkeypatch)
    conn = db.connect(str(tmp_path / "patrick.db"))
    conn.execute("INSERT INTO champion (target, horizon, run_id, trial_id, reason, promoted_at) "
                 "SELECT target, horizon, run_id, (SELECT trial_id FROM trial WHERE run_id = 'run1' LIMIT 1), 'test', '2026-10-01' FROM run WHERE run_id = 'run1'")
    conn.commit()
    conn.close()
    page = TestClient(app).get("/targets/%5EVIX").text
    assert 'window.DRIFT_CHAMPIONS = ["run1"]' in page
    assert "vlines" in TestClient(app).get("/static/drift.js").text


def _seed_ranked(tmp_path, monkeypatch) -> None:
    """Trois runs ML terminés aux AUC de contrôle final 0,58 / 0,49 / 0,53, un quatrième sans contrôle final."""
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "patrick.db"))
    conn = db.connect(str(tmp_path / "patrick.db"))
    db.upsert_snapshot(conn, "snapR", "hashR", None, None, None)
    for run_id, auc in (("good", 0.58), ("bad", 0.49), ("mid", 0.53), ("nohold", None)):
        config = default_config_dict()
        config["name"] = f"rank_{run_id}"
        config["objective"].update({"target_symbol": "^VIX", "horizons": [5], "regimes": ["GLOBAL"]})
        config["models"]["algos"] = ["RandomForest"]
        db.create_run(conn, run_id, "^VIX", 5, "snapR", json.dumps(config), f"h{run_id}", "sha", 42)
        trial_id = db.create_trial(conn, run_id, "GLOBAL", "RandomForest", "none", 8, "shap")
        db.mark_best_trial(conn, trial_id)
        db.add_fold_metrics(conn, trial_id, 1, "test", {"F1_dir": 0.55, "AUC_dir": 0.6})
        if auc is not None:
            db.add_fold_metrics(conn, trial_id, 0, "holdout", {"F1_dir": 0.5, "AUC_dir": auc})
        db.finish_run(conn, run_id, status="done", n_trials=1)
    conn.close()


def test_history_can_list_best_or_worst_models_first(tmp_path, monkeypatch):
    _seed_ranked(tmp_path, monkeypatch)
    client = TestClient(app)
    best = client.get("/runs?family=ml&ordre=best").text
    assert best.index("rank_good") < best.index("rank_mid") < best.index("rank_bad")
    assert "rank_nohold" not in best and "1 run sans cette mesure" in best
    worst = client.get("/runs?family=ml&ordre=worst").text
    assert worst.index("rank_bad") < worst.index("rank_mid") < worst.index("rank_good")
    # la mesure « test » classe aussi le run sans contrôle final
    by_test = client.get("/runs?family=ml&ordre=best&mesure=auc_test").text
    assert "rank_nohold" in by_test
    # une valeur inconnue revient à l'ordre chronologique, sans erreur
    assert client.get("/runs?family=ml&ordre=n_importe").status_code == 200


def test_the_bh_reading_says_how_many_targets_entered_the_family_without_a_test(tmp_path, monkeypatch):
    """C22 : une cible sans test entre dans la famille BH avec p = 1 ; le texte dit combien, puisque cela rend le seuil plus strict."""
    _seed_db(tmp_path, monkeypatch)
    conn = db.connect(str(tmp_path / "patrick.db"))
    db.create_run(conn, "run3", "^GSPC", 5, "snap1", json.dumps(default_config_dict()), "cfghash3", "sha", 42)
    db.mark_best_trial(conn, db.create_trial(conn, "run3", "GLOBAL", "RandomForest", "SMOTE", 8, "shap"))
    db.finish_run(conn, "run3", status="done", n_trials=1)
    conn.close()
    page = TestClient(app).get("/runs/run1/detail")
    assert page.status_code == 200
    assert "1 avec un test, 1 sans test entrées avec p = 1" in page.text


def test_the_pbo_reading_names_the_trials_and_runs_it_left_out(tmp_path, monkeypatch):
    """C43 : les essais incomplets (élagués ou interrompus) et les runs d'un autre découpage sont exclus du PBO ; le texte le dit."""
    from patrick.tracking import stats as trackstats

    _seed_db(tmp_path, monkeypatch)
    monkeypatch.setattr(trackstats, "pbo_for_target", lambda *a, **k: {
        "pbo": 0.31, "n_runs": 3, "n_runs_excluded": 1, "n_trials_incomplete": 4,
        "reliability": {"ok": True, "ci_low": 0.2, "ci_high": 0.42, "n_combinations": 70}})
    page = TestClient(app).get("/runs/run1/detail")
    assert page.status_code == 200
    assert "exclus : 4 essais incomplets" in page.text and "1 run d" in page.text


def test_run_page_tags_older_method_rules_and_links_its_statistics_to_the_glossary(tmp_path, monkeypatch):
    """C34 / D38 (200 idées) : un run enregistré sans les règles d'un run neuf le dit ; ses statistiques renvoient au glossaire."""
    _seed_db(tmp_path, monkeypatch)
    text = TestClient(app).get("/runs/run1/detail").text
    assert "data-method-tags=" in text
    assert 'data-term="deflated_sharpe"' in text and 'data-term="bh_fdr"' in text and 'data-term="walk_forward"' in text
