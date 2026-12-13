"""L'encadré « Derniers runs » des pages de lancement : AUC, Brier, réussite à la hausse et à la baisse ; plus de F1 (demande du 13/12)."""
import json
import re

import numpy as np
import pytest
from fastapi.testclient import TestClient

from patrick.tracking import db, side_hits
from patrick.webapp.app import app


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
    conn.commit()
    hits = side_hits.batch_side_hits(conn, ["r1"])["r1"]
    conn.close()
    side_hits._cache.clear()
    yield hits
    side_hits._cache.clear()


def _panel(html: str) -> str:
    return html[html.index('<div id="recent-runs"'):html.index('class="recent-runs-foot"')]


@pytest.mark.parametrize("path", ["/ml", "/dl"])
def test_the_first_visit_never_waits_for_the_predictions_then_the_panel_is_inline(client, run, path):
    first = _panel(client.get(path).text)
    assert 'data-lazy-url="/fragments/recent-runs"' in first and "recent-runs-table" not in first
    fragment = client.get("/fragments/recent-runs").text
    assert "recent-runs-table" in fragment
    again = _panel(client.get(path).text)
    assert "recent-runs-table" in again and "data-lazy-url" not in again


def test_the_panel_reads_auc_brier_and_each_side_and_no_f1(client, run):
    html = client.get("/fragments/recent-runs").text
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))
    assert "F1" not in html
    for head in ("AUC", "Brier", "Hausse", "Baisse"):
        assert re.search(rf"<th[^>]*>{head}</th>", html)
    assert "0.543" in text and "0.247" in text and "meilleur de 12 essais" in text
    for side in ("up", "down"):
        hit, base = run[side]["hit"], run[side]["base"]
        assert f"{hit * 100:.1f}".replace(".", ",") in text
        assert f"{abs(hit - base) * 100:.1f}".replace(".", ",") + "\xa0pt" in html.replace(" ", "\xa0")
    assert 'href="/runs/r1"' in html


def test_the_panel_exists_in_english(client, run):
    html = client.get("/fragments/recent-runs?lang=en").text
    assert re.search(r"<th[^>]*>Up</th>", html) and re.search(r"<th[^>]*>Down</th>", html) and "best of 12 trials" in html


def test_a_run_without_a_best_trial_shows_dashes(client, run):
    conn = db.connect(db.default_db_path())
    conn.execute("PRAGMA foreign_keys = OFF")                      # pas de ligne snapshot : sans objet ici
    conn.execute("INSERT INTO run (run_id, started_at, status, target, horizon, snapshot_id, config_json, config_hash, git_sha, seed, lib_versions) "
                 "VALUES ('r2', '2026-12-02', 'failed', '^VIX', 1, 's', '{}', 'h2', 'x', 1, '{}')")
    conn.commit()
    conn.close()
    html = client.get("/fragments/recent-runs").text
    row = html[html.index("/runs/r2"):html.index("/runs/r1")]
    assert row.count('class="na"') == 4


def test_the_end_of_run_panel_no_longer_writes_f1_in_its_texts(client):
    js = client.get("/static/app.js").text
    assert "F1_dir=" not in js and 'panelText(best)' in js and "panelText(h)" in js
