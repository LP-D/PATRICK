"""Paquet 8 des 200 idées : prédiction quotidienne d'un challenger en ombre (`split='shadow'`, I35) et contexte du signal du jour
(extrapolation I24, ensemble conforme I48) enregistré avec la prédiction réelle."""
from __future__ import annotations

import sqlite3

import pytest
from test_predict_live import HORIZON, _extend_raw, _synthetic_raw, _tiny_config

from patrick.data.store import DataStore
from patrick.live import predict as predict_module
from patrick.live import refresh
from patrick.pipeline import engine as engine_module
from patrick.tracking import champions
from patrick.tracking import db as trackdb


def test_an_unknown_live_split_is_refused(tmp_path):
    with pytest.raises(ValueError, match="live split"):
        predict_module.predict_live("any", db_path=str(tmp_path / "p.db"), split="test")


def test_shadow_predictions_run_for_every_shadow_and_survive_a_failure(tmp_path, conn):
    db_path = conn.execute("PRAGMA database_list").fetchone()[2]
    trackdb.upsert_snapshot(conn, "s", "h", None, None, None)
    for run_id, target in (("a", "^A"), ("b", "^B")):
        trackdb.create_run(conn, run_id, target=target, horizon=5, snapshot_id="s", config_json="{}", config_hash="h", git_sha="x", seed=1)
        tid = trackdb.create_trial(conn, run_id, "GLOBAL", "XGBoost", "SMOTE", 3, "shap")
        champions.keep_as_shadow(conn, target, 5, run_id, tid, None)
    calls = []

    def fake(run_id, db_path=None, split="live"):
        calls.append((run_id, split))
        if run_id == "a":
            raise RuntimeError("boom")
        return {}

    out = refresh.run_shadow_predictions(db_path, predict_live_fn=fake)
    assert (out["n"], out["ok"], out["failed"], out["deferred"]) == (2, 1, 1, 0)
    assert sorted(calls) == [("a", "shadow"), ("b", "shadow")]

    import datetime as dt  # heure limite passée : les ombres restantes attendent la passe suivante
    calls.clear()
    limit = dt.datetime(2026, 12, 19, 21, 30, tzinfo=dt.UTC)
    out = refresh.run_shadow_predictions(db_path, predict_live_fn=fake, stop_at=limit, clock=lambda: limit)
    assert (out["n"], out["ok"], out["failed"], out["deferred"]) == (2, 0, 0, 2) and calls == []


@pytest.mark.slow  # run complet puis trois prédictions : ~80 s
def test_a_shadow_predicts_under_its_own_split_and_never_reaches_the_journal(tmp_path, monkeypatch):
    raw_v1 = _synthetic_raw()
    monkeypatch.setattr(engine_module, "ingest", lambda objective, universe, store=None, force=False, data_quality=None: raw_v1)
    db_path = str(tmp_path / "patrick.db")
    store = DataStore(root=str(tmp_path / "store"))
    engine_module.run_pipeline(_tiny_config(tmp_path), store=store, db_path=db_path)
    conn = sqlite3.connect(db_path)
    run_id = conn.execute("SELECT run_id FROM run WHERE horizon = ?", (HORIZON,)).fetchone()[0]
    conn.close()

    raw_v2 = _extend_raw(raw_v1, extra_days=10, seed=1)
    monkeypatch.setattr(predict_module, "ingest", lambda objective, universe, store=None, force=False, data_quality=None: raw_v2)
    live = predict_module.predict_live(run_id, db_path=db_path, store=store)
    conn = sqlite3.connect(db_path)
    extra, conf = conn.execute("SELECT live_extrapolation, live_conformal FROM prediction WHERE trial_id = ? AND ts = ? AND split = 'live'",
                               (live["trial_id"], live["ts"])).fetchone()
    assert extra is not None and 0.0 <= extra <= 1.0                # I24 : rang du jour parmi les jours d'entraînement
    assert conf in (None, "up", "down", "both", "none")             # I48 : None tant que trop peu de P(hausse) passées
    # le même modèle, rejoué comme s'il était une ombre (un autre essai en vrai) : on retire ses lignes réelles
    conn.execute("DELETE FROM prediction WHERE trial_id = ? AND split = 'live'", (live["trial_id"],))
    conn.commit()
    journal_before = conn.execute("SELECT COUNT(*) FROM prediction_journal WHERE kind = 'outcome'").fetchone()[0]
    conn.close()

    shadow = predict_module.predict_live(run_id, db_path=db_path, store=store, split="shadow")
    assert shadow["ts"] == live["ts"]
    raw_v3 = _extend_raw(raw_v2, extra_days=10, seed=2)
    monkeypatch.setattr(predict_module, "ingest", lambda objective, universe, store=None, force=False, data_quality=None: raw_v3)
    again = predict_module.predict_live(run_id, db_path=db_path, store=store, split="shadow")
    assert again["n_outcomes_updated"] >= 1
    conn = sqlite3.connect(db_path)
    splits = dict(conn.execute("SELECT split, COUNT(*) FROM prediction WHERE trial_id = ? AND split IN ('live', 'shadow') GROUP BY split",
                               (live["trial_id"],)).fetchall())
    judged = conn.execute("SELECT COUNT(*) FROM prediction WHERE trial_id = ? AND split = 'shadow' AND y_true IS NOT NULL",
                          (live["trial_id"],)).fetchone()[0]
    journal_after = conn.execute("SELECT COUNT(*) FROM prediction_journal WHERE kind = 'outcome'").fetchone()[0]
    conn.close()
    assert "live" not in splits and splits["shadow"] >= 2 and judged >= 1
    assert journal_after == journal_before                   # l'issue d'un signal en ombre n'entre jamais au journal
