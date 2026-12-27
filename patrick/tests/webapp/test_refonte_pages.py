"""Refonte du 2026-10-09 : vocabulaire, aide statistique (p-values), métriques par fold repliables, famille alpha /
directionnelle de l'historique."""
from __future__ import annotations

import re
from pathlib import Path

import pytest
from jinja2 import DictLoader, Environment
from page_support import FullPageClient as TestClient
from page_support import shared_data

from patrick.tracking import db as trackdb
from patrick.tracking import history as trackhistory
from patrick.validation import metric_panel
from patrick.webapp import instruments, stats_help
from patrick.webapp.app import app
from patrick.webapp.glossary.core import GLOSSARY
from patrick.webapp.glossary.extra import CATEGORIES, TERM_CATEGORY
from patrick.webapp.i18n.core import STRINGS


@pytest.fixture
def seeded(tmp_path, monkeypatch):
    path = str(tmp_path / "p.db")
    monkeypatch.setenv("PATRICK_DB_PATH", path)
    monkeypatch.setenv("PATRICK_STORE_ROOT", str(tmp_path / "store"))
    conn = trackdb.connect(path)
    trackdb.upsert_snapshot(conn, "s1", "h1", None, None, None)
    ids = {}
    for run_id, target in (("XLI_1_h1_a", "XLI"), ("MC_1_h1_b", "MC.PA__alpha_^STOXX50E")):
        trackdb.create_run(conn, run_id, target=target, horizon=1, snapshot_id="s1", config_json='{"name": "' + run_id + '"}',
                           config_hash="h", git_sha="g", seed=1)
        with conn:
            conn.execute("UPDATE run SET status = 'done' WHERE run_id = ?", (run_id,))
        tid = trackdb.create_trial(conn, run_id, "GLOBAL", "XGBoost", "SMOTE", 5, "shap")
        trackdb.mark_best_trial(conn, tid, artifact_path=None)
        ids[run_id] = tid
        with conn:
            for fold in range(7):
                for metric, value in (("AUC_ovr_4cls", 0.55 + fold / 100), ("F1_dir", 0.5 + fold / 100), ("Acc_dir", 0.5)):
                    conn.execute("INSERT INTO fold_metric VALUES (?, ?, 'test', ?, ?)", (tid, fold, metric, value))
            conn.execute("INSERT INTO fold_metric VALUES (?, 0, 'holdout', 'F1_dir', 0.52)", (tid,))
            conn.execute("INSERT INTO fold_metric VALUES (?, 0, 'holdout', 'AUC_ovr_4cls', 0.51)", (tid,))
    conn.close()
    return ids


def test_every_term_has_a_category_a_translation_and_a_page_entry():
    cats = {key for key, _, _ in CATEGORIES}
    for term, entry in GLOSSARY.items():
        assert TERM_CATEGORY.get(term, "app") in cats, term
        assert entry["fr"].strip() and entry["en"].strip(), term


@pytest.mark.parametrize("lang, needle", [("fr", "AUC (aire sous la courbe ROC)"), ("en", "AUC (area under the ROC curve)")])
def test_the_old_vocabulary_page_leads_to_the_dictionary_which_holds_every_term(lang, needle):
    client = TestClient(app)
    client.cookies.set("patrick_lang", lang)
    moved = client.get("/vocabulary", follow_redirects=False)
    assert moved.status_code == 308 and moved.headers["location"] == "/connaissances/dictionnaire"
    html = client.get("/vocabulary").text
    assert needle in html
    assert not [term for term in GLOSSARY if f'id="term-{term}"' not in html]          # mêmes ancres : les anciens liens tombent juste


def test_the_glossary_popover_links_to_the_vocabulary_page():
    assert 'id="glossary-popover-link"' in TestClient(app).get("/vocabulary").text


def test_the_dictionary_is_in_the_navigation_and_the_command_palette():
    client = TestClient(app)
    html = client.get("/").text
    assert 'href="/connaissances/dictionnaire"' in html and 'href="/vocabulary"' not in html
    assert "/connaissances/dictionnaire" in [entry["url"] for entry in shared_data(client, html)["PATRICK_PALETTE"]]


def _detail(**over):
    base = {"is_cpcv": False, "dm_result": {"p_value": 0.012, "baseline": "BASELINE_persistence", "sample": "holdout", "n_obs": 240},
            "target_fdr": {"adjusted_p_value": 0.08, "significant": True, "rank": 2}, "fdr_result": {"alpha": 0.10, "n_tested": 40},
            "holdout_diag": {"rho": 0.31, "p_value": 0.04, "n_trials": 30},
            "pbo": {"pbo": 0.31, "reliability": {"ok": True, "ci_low": 0.2, "ci_high": 0.45, "n_combinations": 70}},
            "cumulative_trials": 120, "trials": [1, 2, 3], "run": {"snapshot_id": "snap"},
            "config": {"validation": {"n_wf_folds": 5, "min_train_frac": 0.4, "holdout_months": 15, "embargo_enabled": True},
                       "objective": {"alignment": {"column_lags": {"IDX_GSPC": 1}, "dropped": []}}}}
    base.update(over)
    return base


def test_pvalue_items_read_the_values_of_the_run():
    items = {i["key"]: i for i in stats_help.pvalue_items(_detail())}
    assert items["dm"]["state"] == "ok" and items["dm"]["reading"] == "sh_dm_significant"
    assert items["bh"]["state"] == "ok" and items["bh"]["args"]["n"] == 40
    assert items["spearman"]["value"] == "0.310" and items["pbo"]["state"] == "ok"
    assert items["trials"]["value"] == "120"


def test_a_selection_fold_pvalue_is_flagged_biased_never_significant():
    items = {i["key"]: i for i in stats_help.pvalue_items(_detail(dm_result={"p_value": 0.001, "baseline": "B", "sample": "last_wf_fold"}))}
    assert items["dm"]["state"] == "warning" and items["dm"]["reading"] == "sh_dm_biased"


def test_missing_results_are_explained_not_hidden():
    items = {i["key"]: i for i in stats_help.pvalue_items(_detail(dm_result=None, target_fdr=None, holdout_diag={"n_trials": 1}, pbo={}))}
    assert {k: items[k]["state"] for k in ("dm", "bh", "spearman", "pbo")} == {"dm": "disabled", "bh": "disabled", "spearman": "disabled", "pbo": "disabled"}


def test_the_procedure_names_the_applied_steps():
    steps = {s["key"]: s["args"] for s in stats_help.procedure_steps(_detail())}
    assert steps["data"]["shifted"] == 1 and steps["scheme_wf"]["folds"] == 5 and steps["scheme_wf"]["train"] == "40"
    assert steps["holdout"]["months"] == 15 and steps["dm"]["baseline"] == "BASELINE_persistence"
    assert steps["bh"]["n"] == 40
    assert "scheme_cpcv" in {s["key"] for s in stats_help.procedure_steps(_detail(is_cpcv=True))}


def test_every_stats_help_key_is_translated():
    keys = {f"sh_title_{k}" for k in ("dm", "bh", "spearman", "pbo", "trials")} | {f"sh_what_{k}" for k in ("dm", "bh", "spearman", "pbo", "trials")}
    for detail in (_detail(), _detail(dm_result=None, target_fdr=None, pbo={}, holdout_diag={}), _detail(is_cpcv=True)):
        keys |= {i["reading"] for i in stats_help.pvalue_items(detail) if i["reading"]}
        keys |= {f"sp_{s['key']}" for s in stats_help.procedure_steps(detail)}
    assert not [k for k in keys if k not in STRINGS], [k for k in keys if k not in STRINGS]


def test_the_stats_help_fragment_explains_a_run(seeded):
    client = TestClient(app)
    general = client.get("/api/stats-help")
    assert general.status_code == 200 and "Comprendre" not in general.text and "Diebold-Mariano" in general.text
    run = client.get("/api/stats-help?run_id=XLI_1_h1_a")
    assert run.status_code == 200 and "Run de référence" in run.text and "Procédure appliquée" in run.text
    assert client.get("/api/stats-help?run_id=nope").status_code == 404
    assert client.get("/api/stats-help?dm_alpha=2").status_code == 400
    runs = client.get("/api/stats-help/runs").json()["runs"]
    assert {r["run_id"] for r in runs} == {"XLI_1_h1_a", "MC_1_h1_b"}


def test_the_pvalue_help_is_only_on_pages_that_show_a_test(seeded):
    """v5 (ADR 0039) : l'aide des p-values suit les pages qui en affichent (`{% set stats_help = true %}` en tête du gabarit)."""
    client = TestClient(app)
    for path in ("/", "/runs", "/predictions", "/runs/XLI_1_h1_a/detail"):
        assert 'id="stats-bar"' in client.get(path).text, path
    for path in ("/ml", "/vocabulary", "/reglages", "/strategies"):
        assert 'id="stats-bar"' not in client.get(path).text, path
    assert 'data-run-id="XLI_1_h1_a"' in client.get("/runs/XLI_1_h1_a/detail").text


def test_headline_metrics_come_first_and_folds_are_collapsed_after_five(seeded):
    detail = trackhistory.run_detail(trackdb.connect(), "XLI_1_h1_a")
    assert detail["headline"]["test"]["AUC_ovr_4cls"] == pytest.approx(0.58)
    test_block = detail["fold_metrics"][0]
    # le panneau d'abord (ADR 0023) : les mesures présentes parmi AUC_dir, Brier_up, MCC_4cls, Acc_dir_p, puis les autres ; le F1 après
    present = [m for m in ("AUC_dir", "Brier_up", "MCC_4cls", "Acc_dir_p") if m in test_block["metrics"]]
    assert test_block["split"] == "test" and test_block["metrics"][:len(present)] == present
    assert test_block["metrics"].index("AUC_ovr_4cls") < test_block["metrics"].index("F1_dir")
    html = TestClient(app).get("/runs/XLI_1_h1_a/detail").text
    assert html.index("headline-metrics") < html.index('id="resume"') < html.index('id="folds"')
    assert html.count("data-extra hidden") >= 2           # 7 folds : 5 visibles, 2 repliés
    assert "2 de plus" in html


def test_collapsible_rows_only_when_they_are_worth_hiding():
    components = (Path(__file__).resolve().parents[2] / "patrick" / "webapp" / "templates" / "_components.html").read_text(encoding="utf-8")
    env = Environment(loader=DictLoader({"c.html": components}))
    env.filters.update({"iname": instruments.display, "iname_h": instruments.display_html, "iname_tip": instruments.display_with_tip,
                        "pmfmt": lambda value, key: metric_panel.fmt(key, value)})
    env.globals["PANEL_KEYS"] = metric_panel.PANEL_KEYS
    tpl = env.from_string('{% from "c.html" import data_table %}{{ data_table(h, rows, collapse_after=5, more_label="{n} de plus") }}')
    few = tpl.render(h=["a"], rows=[[i] for i in range(6)])
    many = tpl.render(h=["a"], rows=[[i] for i in range(9)])
    assert "data-rows-toggle" not in few and "data-extra" not in few      # 6 lignes : un repli de 1 ligne n'a pas de sens
    assert many.count("data-extra") == 4 and "4 de plus" in many


def test_the_history_separates_alpha_and_directional_models(seeded):
    rows = {r["run_id"]: r for r in trackdb.list_all_runs(trackdb.connect())}
    assert rows["XLI_1_h1_a"]["kind"] == "directional" and rows["MC_1_h1_b"]["kind"] == "alpha"
    client = TestClient(app)
    alpha = client.get("/runs?kind=alpha").text
    assert "MC_1_h1_b" in alpha and "XLI_1_h1_a" not in alpha
    directional = client.get("/runs?kind=directional").text
    assert "XLI_1_h1_a" in directional and "MC_1_h1_b" not in directional
    both = client.get("/runs").text
    assert "XLI_1_h1_a" in both and "MC_1_h1_b" in both and "kind-badge kind-alpha" in both


def test_the_history_table_leads_with_the_metric_panel_and_no_f1(seeded):
    html = TestClient(app).get("/runs").text
    head = re.search(r"<thead>.*?</thead>", html, re.DOTALL).group(0)
    assert head.index(">AUC dir.<") < head.index(">Brier<") < head.index(">MCC<") < head.index(">Bonne dir.<") < head.index("DM p")
    assert ">F1<" not in head and ">AUC<" not in head


def test_a_perfect_score_is_flagged_in_the_history(seeded):
    conn = trackdb.connect()
    with conn:
        conn.execute("UPDATE fold_metric SET value = 0.99 WHERE metric = 'F1_dir' AND split = 'holdout'")
    conn.close()
    html = TestClient(app).get("/runs").text
    assert "tag-suspect" in html


def _live_signal(conn, trial_id, y_pred=3, proba=0.7):
    conn.execute("INSERT INTO prediction (trial_id, ts, split, y_true, y_pred, y_proba) VALUES (?, '2026-10-08', 'live', NULL, ?, ?)",
                 (trial_id, y_pred, proba))
    conn.commit()


def test_the_predictions_page_has_a_separate_alpha_view(seeded):
    conn = trackdb.connect()
    _live_signal(conn, seeded["MC_1_h1_b"], y_pred=3)
    _live_signal(conn, seeded["XLI_1_h1_a"], y_pred=0)
    with conn:
        conn.execute("UPDATE run SET target = 'GC=F' WHERE run_id = 'XLI_1_h1_a'")      # une cible du tableau par défaut
    conn.close()
    client = TestClient(app)
    alpha = client.get("/predictions?kind=alpha").text
    visible = re.sub(r"<script.*?</script>", "", alpha, flags=re.DOTALL)        # les données de traduction embarquées citent tous les libellés
    assert "LVMH · α vs Euro Stoxx 50" in alpha and "Surperformance forte" in alpha and "Baisse forte" not in visible
    directional = client.get("/predictions").text
    assert "Baisse forte" in directional and "Surperformance" not in directional
    assert "kind-tab active" in directional


def test_a_perfect_score_hides_the_signal_on_the_predictions_page(seeded):
    conn = trackdb.connect()
    _live_signal(conn, seeded["XLI_1_h1_a"], y_pred=3)
    with conn:
        conn.execute("UPDATE run SET target = 'GC=F' WHERE run_id = 'XLI_1_h1_a'")      # une cible du tableau par défaut
        conn.execute("UPDATE fold_metric SET value = 0.99 WHERE metric = 'F1_dir' AND split = 'holdout'")
    conn.close()
    html = TestClient(app).get("/predictions").text
    assert 'status-error">suspect' in html


def test_static_files_are_revalidated_not_heuristically_cached(tmp_path, monkeypatch):
    """Un script modifié par une mise à jour ne doit pas rester ancien dans le navigateur."""
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "p.db"))
    client = TestClient(app, base_url="http://127.0.0.1:8000")
    response = client.get("/static/lazy.js")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-cache"
