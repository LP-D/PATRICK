"""Vague 4, lot 4 : classement de l'Historique à horizon égal (fin d'AM26), groupes par cible (AF28), étiquettes libres (IM27)."""
from __future__ import annotations

import json
import re

import pytest
from fastapi.testclient import TestClient

from patrick.tracking import db
from patrick.webapp.app import app


@pytest.fixture
def client():
    return TestClient(app, base_url="http://localhost")


def _done(conn, run_id: str, target: str, horizon: int, auc: float) -> None:
    db.upsert_snapshot(conn, "snap", "h", None, None, None)
    config = json.dumps({"name": run_id, "models": {"algos": ["XGBoost"]}})
    db.create_run(conn, run_id, target, horizon, "snap", config, f"c_{run_id}", "sha", 1)
    trial = db.create_trial(conn, run_id, "GLOBAL", "XGBoost", "SMOTE", 3, "shap")
    db.add_fold_metrics(conn, trial, 0, "holdout", {"AUC_dir": auc})
    db.mark_best_trial(conn, trial)
    db.finish_run(conn, run_id, status="done")


@pytest.fixture
def runs():
    conn = db.connect()
    for run_id, target, h, auc in (("a1", "^VIX", 5, 0.55), ("a2", "^VIX", 5, 0.60), ("b1", "GC=F", 5, 0.52), ("c1", "GC=F", 250, 0.90), ("c2", "GC=F", 250, 0.51)):
        _done(conn, run_id, target, h, auc)
    yield conn
    conn.close()


def _rows(page: str) -> list[str]:
    return re.findall(r'<tr class="history-row[^"]*" data-run-id="([^"]+)"', page)


def test_a_ranking_never_mixes_horizons(client, runs):
    page = client.get("/runs?family=ml&ordre=best").text
    assert _rows(page) == ["a2", "a1", "b1"] and "le plus mesuré" in page           # 0,90 à un an ne passe pas devant une AUC à cinq jours
    assert _rows(client.get("/runs?family=ml&ordre=best&horizon=250").text) == ["c1", "c2"]
    assert set(_rows(client.get("/runs?family=ml&horizon=&ordre=").text)) == {"a1", "a2", "b1", "c1", "c2"}


def test_groups_put_the_best_run_first_and_fold_the_others(client, runs):
    page = client.get("/runs?family=ml&groupes=1").text
    groups = re.findall(r'<tr class="history-group">', page)
    assert len(groups) == 3
    assert set(re.findall(r'<tr class="history-row is-best" data-run-id="([^"]+)"', page)) == {"a2", "b1", "c1"}
    vix = page[page.index('data-run-id="a2"'):]
    assert re.search(r'</tbody><tbody id="hg-ml-\d" hidden>', vix[:vix.index('data-run-id="a1"')])       # a1, moins bon, est replié
    assert "target=GC%3DF&amp;horizon=250" in page or "horizon=250" in page
    assert client.get("/runs?groupes=1").status_code == 200


def test_tags_are_saved_filtered_and_deleted_with_the_run(client, runs):
    answer = client.post("/runs/a1/tags", data={"tags": " à revoir, Pétrole ,à  revoir,<b>x</b>"}, follow_redirects=False)
    assert answer.status_code == 303 and db.run_tags(runs) == {"a1": ["<b>x</b>", "Pétrole", "à revoir"]}
    page = client.get("/runs?family=ml&etiquette=P%C3%A9trole").text
    assert _rows(page) == ["a1"] and "<b>x</b>" not in page
    assert client.post("/runs/a1/tags", data={"tags": ",".join(map(str, range(20)))}).status_code == 400
    assert client.post("/runs/inconnu/tags", data={"tags": "x"}).status_code == 404
    from patrick.tracking import champions
    champions.prune_run(runs, "a1")
    assert db.run_tags(runs) == {}


def test_a_migration_that_arrives_late_is_still_applied(tmp_path):
    """Deux lots menés en parallèle : le numéro 0077 est arrivé avant le 0076."""
    path = str(tmp_path / "late.db")
    conn = db.connect(path)
    with conn:
        conn.execute("DROP TABLE run_tag")
        conn.execute("DELETE FROM schema_version WHERE version = 76")
        conn.execute("INSERT OR IGNORE INTO schema_version (version) VALUES (77)")
    conn.close()
    conn = db.connect(path)
    assert db.run_tags(conn) == {} and conn.execute("SELECT 1 FROM schema_version WHERE version = 76").fetchone()
    conn.close()
