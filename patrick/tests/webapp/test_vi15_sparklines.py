"""VI15 : mini-courbes dans les tableaux de /runs (mesure de chaque pli, capital RL) et de /predictions (cours vus par les signaux).

Le SVG est écrit côté serveur (`webapp/sparks.py`) à partir de lectures groupées : une requête pour toutes les lignes affichées, jamais
une par ligne (la page Historique est passée de 42 s à 0,5 s, elle doit le rester). Vraies routes et vrais gabarits sur une base isolée."""
from __future__ import annotations

import json
import re
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from page_support import FullPageClient

from patrick.rl.config import RLRunConfig
from patrick.tracking import db
from patrick.tracking import history as trackhistory
from patrick.tracking import jobs as jobs_db
from patrick.webapp import sparks
from patrick.webapp.app import app
from patrick.webapp.forms import default_config_dict
from patrick.webapp.routes import rl as rl_routes


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "patrick.db"))


def _conn():
    return db.connect(db.default_db_path())


def _plain(text: str) -> str:
    """Le texte de la page, espaces insécables (avant « % ») et signe moins typographique ramenés à leur forme simple."""
    return text.replace("\u202f", " ").replace("\xa0", " ").replace("\u2212", "-")


# ---------------------------------------------------------------------------------------------------------------- sparks.spark

def test_a_spark_needs_two_points_and_otherwise_shows_a_dash():
    assert "spark-empty" in sparks.spark(None)
    assert "spark-empty" in sparks.spark([0.5])
    assert "spark-empty" in sparks.spark([float("nan"), 0.5, None])


def test_a_rising_curve_is_positive_a_falling_one_negative_and_the_label_is_escaped():
    up = str(sparks.spark([1, 2, 3], label='<script>"x"</script>'))
    down = str(sparks.spark([3, 2, 1]))
    assert 'stroke="var(--pos)"' in up and 'stroke="var(--neg)"' in down
    assert "<script>" not in up and "&lt;script&gt;" in up
    assert up.count("<title>") == 1 and 'role="img"' in up


def test_fold_dots_are_coloured_against_the_chance_line_and_the_line_stays_neutral():
    svg = str(sparks.spark([0.6, 0.45, 0.55], ref=0.5, tone="neutral", dots=True))
    assert 'stroke="var(--text-2)"' in svg
    assert svg.count('class="spark-ref"') == 1 and "<line" in svg
    fills = re.findall(r'class="spark-dot"[^>]*fill="([^"]+)"', svg)
    assert fills == ["var(--pos)", "var(--neg)", "var(--pos)"]


def test_a_reference_series_is_drawn_dashed_and_decides_the_colour():
    beats = str(sparks.spark([1.0, 1.1, 1.3], ref_values=[1.0, 1.05, 1.1]))
    lags = str(sparks.spark([1.0, 1.1, 1.05], ref_values=[1.0, 1.05, 1.1]))
    assert '<polyline class="spark-ref"' in beats
    assert 'stroke="var(--pos)"' in beats and 'stroke="var(--neg)"' in lags
    # Une référence de longueur différente est ignorée plutôt que dessinée de travers.
    assert "spark-ref" not in str(sparks.spark([1.0, 1.1, 1.3], ref_values=[1.0, 1.1]))


def test_thin_keeps_both_ends_and_caps_the_number_of_points():
    values = list(range(1000))
    thinned = sparks.thin(values, 48)
    assert len(thinned) == 48 and thinned[0] == 0 and thinned[-1] == 999
    assert sparks.thin([1, 2, 3], 48) == [1, 2, 3]


# ------------------------------------------------------------------------------------------------ /runs : plis ML et DL

def _add_run(conn, run_id: str, target: str = "^VIX", folds=(0.62, 0.48, 0.57), kind_value: bool = False) -> int:
    config = default_config_dict()
    config["name"] = f"nom_{run_id}"
    config["objective"].update({"target_symbol": target, "horizons": [5], "regimes": ["GLOBAL"]})
    config["models"]["algos"] = ["RandomForest"]
    db.upsert_snapshot(conn, "snap1", "hash1", None, None, None)
    db.create_run(conn, run_id, target, 5, "snap1", json.dumps(config), f"cfg_{run_id}", "sha", 42)
    trial_id = db.create_trial(conn, run_id, "GLOBAL", "RandomForest", "SMOTE", 8, "shap")
    db.mark_best_trial(conn, trial_id)
    metric = "IC" if kind_value else "AUC_dir"
    # Plis écrits dans le désordre : la courbe suit l'ordre des plis (donc du temps), pas celui de l'écriture.
    for fold_index in reversed(range(len(folds))):
        db.add_fold_metrics(conn, trial_id, fold_index, "test", {metric: folds[fold_index], "F1_dir": 0.5})
    db.add_fold_metrics(conn, trial_id, 0, "test_path", {metric: 0.99})       # chemin CPCV : sans ordre de temps, jamais dans la courbe
    db.add_fold_metrics(conn, trial_id, 0, "holdout", {metric: 0.7})
    db.finish_run(conn, run_id, status="done", n_trials=1)
    return trial_id


def test_fold_series_follow_the_fold_order_and_leave_cpcv_paths_and_holdout_out():
    conn = _conn()
    try:
        trial_id = _add_run(conn, "run_a")
        series = db.batch_fold_series(conn, {"run_a": trial_id})
        rows = db.list_run_index(conn)
        assert db.enrich_runs(conn, rows)[0]["fold_series"] is None          # opt-in : les autres pages ne paient rien
        enriched = db.enrich_runs(conn, rows, with_folds=True)
    finally:
        conn.close()
    assert series == {"run_a": {"AUC_dir": [0.62, 0.48, 0.57]}}
    assert enriched[0]["fold_series"] == {"AUC_dir": [0.62, 0.48, 0.57]}


def test_fold_series_cost_one_query_whatever_the_number_of_runs():
    def count(n_runs: int) -> int:
        conn = _conn()
        try:
            chosen = {f"run_{n_runs}_{i}": _add_run(conn, f"run_{n_runs}_{i}") for i in range(n_runs)}
            statements = []
            conn.set_trace_callback(statements.append)
            db.batch_fold_series(conn, chosen)
            conn.set_trace_callback(None)
        finally:
            conn.close()
        return sum(1 for s in statements if "fold_metric" in s)
    assert count(2) == count(7) == 1


def test_the_history_shows_one_fold_curve_per_run_with_its_reading():
    conn = _conn()
    try:
        _add_run(conn, "run_a")
        _add_run(conn, "run_v", target="SPY__val", folds=(0.05, -0.02), kind_value=True)
    finally:
        conn.close()
    text = TestClient(app, base_url="http://localhost").get("/runs?family=ml").text
    assert 'class="hc-spark"' in text and text.count('<svg class="spark"') == 2
    assert "AUC pli par pli : 2 plis sur 3 au-dessus du hasard (0,5)" in text
    assert "IC pli par pli : 1 pli sur 2 au-dessus de 0" in text          # valeur exacte : l'IC, hasard à 0
    en = TestClient(app, base_url="http://localhost").get("/runs?family=ml&lang=en").text
    assert "AUC by fold: 2 of 3 folds above chance (0.5)" in en


# --------------------------------------------------------------------------------------------------- /runs : capital RL

_RL_RESULT = {
    "kind": "rl", "n_folds": 4, "elapsed_s": 125.0,
    "strategy": {"sharpe": 0.8, "total_return": 0.2, "max_drawdown": -0.1, "cagr": 0.10, "cost_drag": 0.05, "n": 1260},
    "baselines": {"buy_hold": {"sharpe": 0.5, "total_return": 0.12, "max_drawdown": -0.25, "cagr": 0.05}},
    "stats": {"psr": 0.91, "dsr": {"dsr": 0.64, "p_value": 0.36}, "n_trials": 3,
              "vs_buy_hold": {"diff": 0.3, "ci_low": -0.1, "ci_high": 0.7, "p_one_sided": 0.2}},
    "curves": {"dates": [f"2024-01-{d:02d}" for d in range(1, 101 // 4)],
               "strategy": [1.0 + 0.01 * i for i in range(24)], "buy_hold": [1.0 + 0.005 * i for i in range(24)]},
}


def _add_rl_job(conn, name: str, result: dict | str | None) -> str:
    cfg = RLRunConfig.model_validate({"name": name, "objective": {"target_symbol": "^GSPC"}, "rl": {"algo": "PPO"}})
    job_id = jobs_db.enqueue_job(conn, cfg.model_dump_json())
    jobs_db.claim_next_job(conn, 123)
    jobs_db.finish_job(conn, job_id, "done", result_json=result if isinstance(result, str) or result is None else json.dumps(result))
    return job_id


def test_equity_trails_read_only_the_given_jobs_and_survive_an_unreadable_result():
    conn = _conn()
    try:
        good = _add_rl_job(conn, "bon", _RL_RESULT)
        broken = _add_rl_job(conn, "casse", '{"curves": {"strategy": [1, 2')        # JSON tronqué : json_extract échoue
        other = _add_rl_job(conn, "autre", _RL_RESULT)
        trails = rl_routes.equity_trails(conn, [good, broken])
    finally:
        conn.close()
    assert set(trails) == {good}
    assert trails[good]["strategy"][0] == 1.0 and len(trails[good]["strategy"]) == 24
    assert trails[good]["buy_hold"][-1] == pytest.approx(1.115)
    assert other not in trails


def test_only_a_flat_list_of_numbers_makes_a_curve():
    # La courbe RL est lue sans décoder les 1 500 points (`_thinned_numbers`) : une valeur manquante ou un tableau imbriqué ne donnent
    # pas de mini-courbe plutôt qu'une fausse.
    assert rl_routes._thinned_numbers("[1.0, 1.1, 1.25]", 48) == [1.0, 1.1, 1.25]
    assert rl_routes._thinned_numbers("[1.0, null, 1.2]", 48) is None
    assert rl_routes._thinned_numbers("[[1, 2], [3, 4]]", 48) is None
    assert rl_routes._thinned_numbers("[1.0]", 48) is None and rl_routes._thinned_numbers(None, 48) is None
    assert rl_routes._thinned_numbers(json.dumps([1 + i / 1000 for i in range(1500)]), 48)[-1] == pytest.approx(2.499)


def test_the_rl_history_draws_the_equity_against_buy_and_hold():
    conn = _conn()
    try:
        _add_rl_job(conn, "agent_ppo", _RL_RESULT)
    finally:
        conn.close()
    text = TestClient(app, base_url="http://localhost").get("/runs?family=rl").text
    row = text.split('class="history-row"', 1)[1].split("</tr>", 1)[0]
    assert '<polyline class="spark-ref"' in row and 'stroke="var(--pos)"' in row
    assert "Capital hors échantillon : +23 %, contre +12 % pour acheter et garder" in _plain(row)


# --------------------------------------------------------------------------------------------- /predictions : cours live

def _add_live(conn, run_id: str, target: str, horizon: int, prices: dict[str, float], final: bool = True) -> None:
    db.upsert_snapshot(conn, "snap1", "hash1", None, None, None)
    db.create_run(conn, run_id, target, horizon, "snap1", "{}", run_id, "sha", 1)
    trial_id = db.create_trial(conn, run_id, "GLOBAL", "RandomForest", "SMOTE", 8, "shap")
    db.mark_best_trial(conn, trial_id)
    db.add_fold_metrics(conn, trial_id, 1, "test", {"F1_dir": 0.6})
    stamps = [f"{d} 00:00:00" for d in prices]
    db.add_predictions(conn, trial_id, None, "live", ts=stamps, y_true=[None] * len(stamps), y_pred=[3] * len(stamps),
                       y_proba=[0.6] * len(stamps))
    for ts, price in zip(stamps, prices.values(), strict=True):
        db.set_live_signal_context(conn, trial_id, ts, None, None, False, bar_final=final, ref_price=price)
    db.finish_run(conn, run_id, status="done", n_trials=1)


def test_live_price_trail_keeps_one_price_per_session_the_close_first():
    today = date(2026, 12, 18)
    days = [(today - timedelta(days=n)).isoformat() for n in (3, 2, 1)]
    conn = _conn()
    try:
        _add_live(conn, "r_spy_1", "SPY", 1, dict(zip(days, (100.0, 101.0, 103.0), strict=True)))
        # Un autre horizon a lu le dernier jour en séance (102) : la clôture (103) l'emporte.
        _add_live(conn, "r_spy_5", "SPY", 5, {days[-1]: 102.0}, final=False)
        _add_live(conn, "r_old", "QQQ", 1, {(today - timedelta(days=400)).isoformat(): 5.0, days[-1]: 6.0})
        _add_live(conn, "r_one", "GLD", 1, {days[-1]: 180.0})
        trails = trackhistory.live_price_trail(conn, ["SPY", "QQQ", "GLD", "TLT"], today=today)
    finally:
        conn.close()
    assert trails == {"SPY": {"prices": [100.0, 101.0, 103.0], "first": days[0], "last": days[-1]}}


def test_the_predictions_table_shows_the_price_curve_beside_the_asset():
    today = datetime.now(UTC).date()
    days = [(today - timedelta(days=n)).isoformat() for n in (4, 3, 2, 1)]
    conn = _conn()
    try:
        _add_live(conn, "r_spy", "SPY", 1, dict(zip(days, (100.0, 99.0, 98.0, 97.0), strict=True)))
    finally:
        conn.close()
    text = FullPageClient(app, base_url="http://localhost").get("/predictions").text
    assert 'class="pred-trail"' in text
    assert "Cours sur les 4 dernières séances vues par les signaux : -3,0 %" in _plain(text)
    assert 'stroke="var(--neg)"' in text
