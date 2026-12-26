"""Passe live et cible arrêtée chez le fournisseur (porte de fraîcheur, suite de l'ADR 0035).

Le tableau joint prolonge une cible morte par report jusqu'au dernier jour de l'univers : sans la porte, `predict_live` écrivait chaque
jour un signal sur un cours figé. Désormais il lève `StaleTargetError`, et la passe saute ce modèle (une ligne au journal, aucune note
d'échec qui proposerait une relance) sans s'arrêter.
"""
from __future__ import annotations

import logging

import pandas as pd
import pytest

from patrick.config.schema import RunConfig
from patrick.data import ingest as ingest_module
from patrick.data.freshness import StaleTargetError
from patrick.live import predict as predict_module
from patrick.live import refresh
from patrick.tracking import db as trackdb
from patrick.tracking import relaunch_stats

DEAD = StaleTargetError("MTF=F", "2025-12-26", 245, 10, "2026-12-04")


def _candidate(target: str, run_id: str) -> refresh.PredictCandidate:
    return refresh.PredictCandidate(target=target, horizon=5, run_id=run_id, trial_id=1, artifact_path="x.joblib")


def test_the_pass_skips_a_stopped_target_and_goes_on(tmp_path, caplog):
    db_path = str(tmp_path / "patrick.db")
    conn = trackdb.connect(db_path)
    relaunch_stats.record_live_failure(conn, "run_dead", "old error")         # une vieille note : effacée, pas comptée une fois de plus
    conn.close()

    def fake_predict_live(run_id, db_path=None):
        if run_id == "run_dead":
            raise DEAD
        return {"run_id": run_id, "y_pred": 1, "y_proba": 0.6, "n_outcomes_updated": 0}

    with caplog.at_level(logging.INFO, logger="patrick.live.refresh"):
        summary = refresh.run_daily_predictions([_candidate("MTF=F", "run_dead"), _candidate("^GSPC", "run_ok")],
                                                predict_live_fn=fake_predict_live, db_path=db_path, track_failures=True)

    assert [o.candidate.run_id for o in summary.successes] == ["run_ok"]
    assert summary.failures == [] and summary.aborted is None
    skipped = summary.outcomes[0]
    assert skipped.skipped and skipped.stale_target and "2025-12-26" in skipped.error
    skip_lines = [r for r in caplog.records if r.getMessage().startswith("SKIP  target=MTF=F")]
    assert len(skip_lines) == 1 and skip_lines[0].exc_info is None                # une ligne, pas de trace
    conn = trackdb.connect(db_path)
    assert conn.execute("SELECT COUNT(*) FROM live_failure WHERE run_id = 'run_dead'").fetchone()[0] == 0
    conn.close()


def test_predict_live_refuses_a_stopped_target_before_writing_anything(tmp_path, monkeypatch):
    config = RunConfig.model_validate({"name": "dead", "objective": {"target_symbol": "TFDEAD", "target_source": "yfinance", "horizons": [5]},
                                       "universe": {"yf_tickers": [], "fred_series": {}, "start_date": "2000-01-01"}})
    monkeypatch.setattr(predict_module.trackdb, "get_run", lambda conn, run_id: {"config_json": config.model_dump_json(), "horizon": 5})
    monkeypatch.setattr(predict_module, "_find_best_trial", lambda conn, run_id: {"artifact_path": "model.joblib", "trial_id": 1})
    monkeypatch.setattr(predict_module.model_files, "require_model", str)
    monkeypatch.setattr(predict_module.joblib, "load", lambda path: {"model": None, "scaler": None, "feature_pool": [], "feature_names": [],
                                                                     "target_col": "TFDEAD"})
    raw = pd.DataFrame({"TFDEAD": 1.0}, index=pd.bdate_range("2025-01-01", "2026-12-02"))     # reporté jusqu'au bout de l'univers
    raw.attrs[ingest_module.TARGET_LAST_OBS_ATTR] = "2025-12-26"
    monkeypatch.setattr(predict_module, "ingest", lambda *a, **k: raw)
    monkeypatch.setattr(predict_module, "build_full_feature_pool",
                        lambda *a, **k: pytest.fail("aucun signal calculé sur une cible arrêtée"))

    with pytest.raises(StaleTargetError, match="TFDEAD sans cotation depuis le 2025-12-26"):
        predict_module.predict_live("run_dead", db_path=str(tmp_path / "patrick.db"))
