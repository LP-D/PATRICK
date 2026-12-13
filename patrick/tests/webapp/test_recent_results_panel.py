"""Le cadre « Derniers résultats » des pages de lancement (demandes du 13/12) : AUC, Brier, réussite à la hausse et à la baisse au lieu du
F1 ; toujours à l'écran, il remplace le rapport de fin de run, effacé dès que la file passait au run suivant."""
import json
import re

import numpy as np
import pytest
from fastapi.testclient import TestClient

from patrick.tracking import db, side_hits
from patrick.webapp.app import app

RESULT = {"final_best": {"horizon": 5, "AUC_dir": 0.5432}, "champions": {"5": {"decision": "champion_wins"}}}


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def run(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "patrick.db"))
    side_hits._cache.clear()
    conn = db.connect(db.default_db_path())
    conn.execute("PRAGMA foreign_keys = OFF")                      # pas de ligne snapshot : sans objet ici
    conn.execute("INSERT INTO run (run_id, started_at, status, target, horizon, snapshot_id, config_json, config_hash, git_sha, seed, lib_versions, n_trials) "
                 "VALUES ('r1', '2026-12-01', 'done', '^GSPC', 5, 's', ?, 'h', 'x', 1, '{}', 12)", (json.dumps({"name": "GSPC_1"}),))
    trial = conn.execute("INSERT INTO trial (run_id, regime, algo, sampler, n_features, selector, params_json, is_best) "
                         "VALUES ('r1', 'wf', 'XGBoost', 'none', 5, 'mi', '{}', 1)").lastrowid
    for metric, value in (("AUC_dir", 0.5432), ("Brier_up", 0.2468), ("F1_dir", 0.6789)):
        conn.execute("INSERT INTO fold_metric (trial_id, fold_index, split, metric, value) VALUES (?, 0, 'test', ?, ?)", (trial, metric, value))
    rng = np.random.default_rng(0)
    p_up = rng.uniform(0.2, 0.8, 300)
    up = rng.random(300) < p_up
    conn.executemany("INSERT INTO prediction (trial_id, ts, fold_index, split, y_true, y_pred, p_up) VALUES (?, ?, 0, 'test', ?, 2, ?)",
                     [(trial, f"{i:04d}", 2.0 if u else 1.0, float(p)) for i, (u, p) in enumerate(zip(up, p_up, strict=True))])
    conn.execute("UPDATE run SET job_id = 'j1'")
    conn.execute("INSERT INTO job (job_id, config_json, status, created_at, finished_at, result_json) "
                 "VALUES ('j1', ?, 'done', '2026-12-01 08:00:00', '2026-12-01 09:00:00', ?)",
                 (json.dumps({"name": "GSPC_1", "objective": {"target_symbol": "^GSPC"}}), json.dumps(RESULT)))
    conn.commit()
    hits = side_hits.batch_side_hits(conn, ["r1"])["r1"]
    conn.close()
    side_hits._cache.clear()
    yield hits
    side_hits._cache.clear()


def _panel(html: str) -> str:
    return html[html.index('<div id="recent-results"'):html.index('class="recent-results-foot"')]


def _text(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


def _sql(*statements) -> None:
    conn = db.connect(db.default_db_path())
    conn.execute("PRAGMA foreign_keys = OFF")                      # pas de ligne snapshot : sans objet ici
    for sql, params in statements:
        conn.execute(sql, params)
    conn.commit()
    conn.close()


def _result(decision: str, stat: float, p: float, baseline: str = "BASELINE_persistence", **more) -> None:
    """Le résumé du lancement tel que le worker l'écrit."""
    result = {**RESULT, "champions": {"5": {"decision": decision}}, "holdout": {"AUC_dir": 0.4661, "Brier_up": 0.2487},
              "diebold_mariano": {"sample": "holdout", "class_specific": {"dm_stat": stat, "p_value": p, "baseline": baseline}}, **more}
    _sql(("UPDATE job SET result_json = ? WHERE job_id = 'j1'", (json.dumps(result),)))


@pytest.mark.parametrize("path", ["/ml", "/dl"])
def test_the_first_visit_never_waits_for_the_predictions_then_the_panel_is_inline(client, run, path):
    first = _panel(client.get(path).text)
    assert 'data-lazy-url="/fragments/recent-results"' in first and "rr-table" not in first
    assert "rr-table" in client.get("/fragments/recent-results").text
    again = _panel(client.get(path).text)
    assert "rr-table" in again and "data-lazy-url" not in again


def test_the_panel_reads_auc_brier_and_each_side_and_no_f1(client, run):
    html = client.get("/fragments/recent-results").text
    text = _text(html)
    assert "F1" not in html
    for head in ("AUC", "Brier", "Hausse", "Baisse"):
        assert re.search(rf"<th[^>]*>{head}</th>", html)
    assert "0.543" in text and "0.247" in text and "meilleur de 12 essais par horizon" in text
    for side in ("up", "down"):
        hit, base = run[side]["hit"], run[side]["base"]
        assert f"{hit * 100:.1f}".replace(".", ",") in text
        assert f"{abs(hit - base) * 100:.1f}".replace(".", ",") + "\xa0pt" in html.replace(" ", "\xa0")
    assert 'href="/runs/r1"' in html


def test_the_conclusion_comes_before_the_figures(client, run):
    """Sans contrôle final : dit tel quel. Avec : la règle simple est-elle battue, laquelle, et le modèle est-il en service."""
    assert "Contrôle final non calculé" in _text(client.get("/fragments/recent-results").text)
    _result("challenger_wins", -2.9, 0.004)
    html = client.get("/fragments/recent-results").text
    assert html.index("Bat la référence") < html.index("<table") and "En service pour les prédictions : tous les horizons." in html
    assert "AUC 0.466, Brier 0.249" in html and "parier que le dernier mouvement se répète" in html.replace("&#39;", "'")
    _result("champion_wins", 2.9, 0.004, baseline="BASELINE_momentum_20")
    html = client.get("/fragments/recent-results").text.replace("&#39;", "'")
    assert "Ne bat pas la référence" in html and "Pas en service : l'ancien modèle reste meilleur." in html and "la tendance de 20 jours continue" in html


def test_a_beaten_launch_is_shown_even_though_its_run_was_pruned(client, run):
    """Son modèle a perdu contre celui en service : plus de run ni de prédictions, mais le lancement vient bien de finir."""
    sides = {"up": {"hit": 0.561, "n": 80, "base": 0.54}, "down": {"hit": 0.482, "n": 70, "base": 0.46}}
    _result("champion_wins", 2.9, 0.4, champions={"5": {"decision": "champion_wins", "tested": {"run_id": "r1", "panel": {"AUC_dir": 0.517}, "sides": sides}}})
    _sql(("DELETE FROM prediction", ()), ("DELETE FROM trial", ()), ("DELETE FROM run", ()))
    panel = _panel(client.get("/ml").text)                          # tout est dans le résumé : posé dans la page, sans chargement différé
    assert "0.517" in panel and "56,1" in panel and "48,2" in panel and "data-lazy-url" not in panel
    assert 'href="/runs/j1"' in panel and "/runs/r1" not in panel   # plus de page pour ce run
    assert client.get("/runs/j1", follow_redirects=False).status_code == 200


def test_the_panel_exists_in_english(client, run):
    _result("champion_wins", 2.9, 0.004)
    html = client.get("/fragments/recent-results?lang=en").text
    assert re.search(r"<th[^>]*>Up</th>", html) and re.search(r"<th[^>]*>Down</th>", html) and "best of 12 trials per horizon" in html
    assert "Does not beat the benchmark" in html and "référence" not in html and "the last move repeats itself" in html


def test_a_failed_launch_is_one_line_and_the_previous_result_stays(client, run):
    _sql(("INSERT INTO job (job_id, config_json, status, finished_at, error) VALUES ('j2', '{\"name\": \"VIX_1\"}', 'error', '2026-12-02 09:00:00', 'boum')", ()))
    html = client.get("/fragments/recent-results").text
    last = html[html.index('class="rr-last"'):html.index("<table")]
    assert "/runs/j2" in last and "échec" in last and "Contrôle final" not in last
    assert "/runs/r1" in html[html.index("rr-before"):]


def test_without_any_run_the_panel_says_so(client, tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "vide.db"))
    assert "Aucun run" in _panel(client.get("/ml").text) and "Aucun run" in client.get("/fragments/recent-results").text


def test_the_results_stay_on_screen_and_the_giant_report_is_gone(client, run):
    """Deux cadres : l'avancement n'existe que pendant un suivi, les résultats jamais cachés ; le script ne dessine plus de rapport."""
    html = client.get("/ml").text
    assert re.search(r'<section[^>]*id="progress-panel"[^>]*\bhidden\b', html)
    assert not re.search(r'<section class="dash-panel dash-results"[^>]*\bhidden\b', html) and 'id="results-panel"' not in html
    js = client.get("/static/app.js").text
    assert "leaderboard" not in js and "/fragments/recent-results" in js
    assert js.count("refreshResults();") == 3                      # fin, échec, et passage au run suivant sans avoir vu la fin


def test_a_finished_launch_opens_its_detail_page_with_its_files(client, run, tmp_path):
    """Les téléchargements n'existaient que dans le rapport : ils sont sur la page du run, seulement s'ils sont encore sur le disque."""
    xlsx, model = tmp_path / "essais.xlsx", tmp_path / "modele.joblib"
    xlsx.write_bytes(b"x")
    model.write_bytes(b"x")
    result = {"final_best": {"horizon": 5}, "artifacts": {"leaderboard_xlsx": str(xlsx), "leaderboard_csv": str(tmp_path / "absent.csv"),
                                                         "best_model": str(model), "best_model_h1": str(model)}}
    _sql(("UPDATE job SET result_json = ? WHERE job_id = 'j1'", (json.dumps(result),)))
    assert 'href="/runs/j1/download/leaderboard_xlsx"' in client.get("/fragments/recent-results").text
    opened = client.get("/runs/j1", follow_redirects=False)
    assert opened.status_code == 303 and opened.headers["location"] == "/runs/r1"
    for url in ("/runs/r1", "/runs/r1/detail"):
        html = client.get(url).text
        files = html[html.index('class="run-files"'):].split("</p>")[0]
        assert re.findall(r'href="([^"]+)"', files) == ["/runs/j1/download/leaderboard_xlsx", "/runs/j1/download/best_model"]
