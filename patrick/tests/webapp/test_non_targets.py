"""Ce qui n'est plus une cible (ADR 0035, `config/targets.py`) : séries macro, actifs rétrogradés en variables, cibles sorties du catalogue.

Un seul prédicat par question ; la fiche garde l'historique sans proposer de lancement ni de signal, la Synthèse garde les p-values
(famille de Benjamini-Hochberg) sans verdict, le tableau des prédictions ne les montre plus.
"""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from patrick.config import defaults as D
from patrick.config import targets
from patrick.config.schema import RunConfig
from patrick.tracking import db
from patrick.webapp import forms
from patrick.webapp.app import _directional_prediction_groups, app


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "patrick.db"))
    monkeypatch.setenv("PATRICK_STORE_ROOT", str(tmp_path / "store"))
    connection = db.connect(str(tmp_path / "patrick.db"))
    db.upsert_snapshot(connection, "snap1", "hash1", None, None, None)
    yield connection
    connection.close()


def _done_run(conn, run_id: str, target: str, source: str = "yfinance") -> None:
    cfg = forms.default_config_dict()
    cfg["objective"].update(target_symbol=target.split("__")[0], target_source=source, horizons=[1])
    db.create_run(conn, run_id, target, 1, "snap1", json.dumps(cfg), f"h-{run_id}", "sha", 42)
    trial = db.create_trial(conn, run_id, "GLOBAL", "XGBoost", "SMOTE", 8, "shap")
    db.mark_best_trial(conn, trial)
    db.add_predictions(conn, trial, fold_index=None, split="live", ts=["2026-11-13T00:00:00"], y_true=[None], y_pred=[3], y_proba=[0.6])
    db.finish_run(conn, run_id, status="done", n_trials=1)


def test_one_reason_per_kind_of_non_target(monkeypatch):
    assert targets.non_target_reason("DGS10") == "macro"
    assert targets.non_target_reason("^EVZ") == "retired"                     # écarté à la vérification, des runs anciens en base
    assert targets.non_target_reason("^GSPC") is None and targets.is_launchable("BTC-USD")
    monkeypatch.setitem(D.DEMOTED_TARGETS, "^SKEW", "indice non négociable")
    assert targets.non_target_reason("^SKEW") == "demoted" and not targets.is_launchable("^SKEW")
    # les signaux d'une cible rétrogradée ne sont plus suivis, quelle que soit l'étiquette du run (alpha, valeur exacte)
    assert targets.is_withdrawn_target("^SKEW__alpha_^GSPC") and targets.is_withdrawn_target("DGS10__val")
    assert not targets.is_withdrawn_target("^EVZ") and not targets.is_withdrawn_target("^GSPC")


def test_a_new_run_on_a_demoted_asset_is_refused_but_a_resumed_one_is_not(monkeypatch):
    monkeypatch.setitem(D.DEMOTED_TARGETS, "^SKEW", "indice non négociable")
    cfg = RunConfig.model_validate({"name": "x", "objective": {"target_symbol": "^SKEW", "horizons": [1]}, "output": {"dir": "runs/x"}})
    with pytest.raises(ValueError, match="indice non négociable"):
        targets.refuse_non_target(cfg, resumed=False)
    targets.refuse_non_target(cfg, resumed=True)


def test_the_page_of_a_macro_series_keeps_its_history_without_a_launch_or_a_signal(conn):
    _done_run(conn, "m1", "DGS10", "fred")
    client = TestClient(app)
    html = client.get("/targets/DGS10").text
    assert 'data-non-target="macro"' in html and "plus une cible" in html
    assert "/ml?target=DGS10" not in html and "/dl?target=DGS10" not in html
    assert "/runs?target=DGS10" in html                                           # l'historique reste accessible
    signals = client.get("/fragments/asset-signals/DGS10").text
    assert "plus une cible" in signals and "Hausse" not in signals


def test_a_target_out_of_the_catalogue_with_runs_has_a_page_and_without_runs_a_404(conn):
    client = TestClient(app)
    assert client.get("/targets/%5EEVZ").status_code == 404
    _done_run(conn, "e1", "^EVZ")
    html = client.get("/targets/%5EEVZ").text
    assert 'data-non-target="retired"' in html and "/ml?target=" not in html


def test_a_tradable_target_still_offers_its_launch_links(conn):
    html = TestClient(app).get("/targets/BTC-USD").text
    assert "data-non-target" not in html and "/ml?target=BTC-USD" in html


def test_the_directional_board_shows_neither_macro_series_nor_exact_value_models(conn):
    _done_run(conn, "m1", "DGS10", "fred")
    _done_run(conn, "v1", "AIR.PA__val")
    _done_run(conn, "c1", "MYCUSTOM")                                             # hors catalogue, entraîné : « Autres actifs »
    shown = {sym for items in _directional_prediction_groups(conn).values() for sym, _ in items}
    assert "MYCUSTOM" in shown
    assert "DGS10" not in shown and "AIR.PA__val" not in shown


def test_the_synthesis_keeps_the_p_values_of_a_macro_series_without_a_verdict(conn):
    from patrick.tracking import history

    _done_run(conn, "m1", "DGS10", "fred")
    _done_run(conn, "g1", "^GSPC")
    overview = history.synthesis_overview(conn)
    rows = {r["target"]: r for r in overview["quality_rows"]}
    assert rows["DGS10"]["withdrawn"] and not rows["^GSPC"]["withdrawn"]
    assert "DGS10" not in {r["target"] for r in overview["prediction_rows"]}
    assert "DGS10" not in {r["target"] for r in overview["metric_rows"]}


def test_a_series_no_longer_published_is_neither_a_target_nor_a_feature(conn):
    # MTF=F : Yahoo ne sert plus rien depuis le 26/12/2025, un run l'a pourtant encore entraîné le 29/10/2026
    assert targets.non_target_reason("MTF=F") == "dead" and targets.is_withdrawn_target("MTF=F")
    assert "MTF=F" not in {s for items in forms.TARGET_GROUPS.values() for s, _ in items}
    assert "MTF=F" not in forms.universe_excluding("^GSPC")[0]
    cfg = RunConfig.model_validate({"name": "x", "objective": {"target_symbol": "MTF=F", "horizons": [1]}, "output": {"dir": "runs/x"}})
    with pytest.raises(ValueError, match="26/12/2025"):
        targets.refuse_non_target(cfg, resumed=False)
    _done_run(conn, "d1", "MTF=F")
    html = TestClient(app).get("/targets/MTF%3DF").text
    assert 'data-non-target="dead"' in html and "ni cible ni variable" in html and "/ml?target=" not in html


def test_a_demoted_asset_enters_the_feature_universe_of_every_other_run(monkeypatch):
    monkeypatch.setitem(D.DEMOTED_TARGETS, "^VVIX", "indice non négociable")
    assert "^VVIX" in forms.universe_excluding("^GSPC")[0]
    assert "^VVIX" not in forms.universe_excluding("^VVIX")[0]                       # jamais sa propre variable


def test_the_nine_assets_demoted_on_2026_12_04_stay_training_features():
    demoted = {"BND", "^BSESN", "^IXIC", "XLRE", "^SOX", "^VIX9D", "^VVIX", "^VXD", "^SKEW"}
    assert set(D.DEMOTED_TARGETS) == demoted
    launchable = {s for items in forms.TARGET_GROUPS.values() for s, _ in items}
    catalogue = {s for items in forms.CATALOGUE_GROUPS.values() for s, _ in items}
    assert not demoted & launchable and demoted <= catalogue                         # pages et historique gardés
    assert demoted <= set(forms.universe_excluding("^GSPC")[0])                      # variables de chaque autre run
    assert {"AGG", "^NSEI", "^NDX", "VNQ", "SMH", "^VIX"} <= launchable              # le jumeau gardé reste une cible
