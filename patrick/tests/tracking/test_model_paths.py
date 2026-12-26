"""CO4 : un chemin de modèle relatif (`runs/...`) ne dépend plus du dossier d'où PATRICK est lancé (ADR 0049 : la base garde des chemins relatifs)."""
from __future__ import annotations

import json
from pathlib import Path

import joblib
import pytest

from patrick.analysis import model_registry
from patrick.core import model_files
from patrick.live import explain, predict, refresh
from patrick.tracking import champions, journal, usage
from patrick.tracking import db as trackdb

REL = "runs/AAA_1/AAA_1_best_model_h1.joblib"


@pytest.fixture
def elsewhere(tmp_path, monkeypatch):
    """Une base dont le champion a un chemin relatif, un modèle rangé sous la racine de données, et un lancement depuis un autre dossier."""
    root, launch = tmp_path / "donnees", tmp_path / "ailleurs"
    (root / REL).parent.mkdir(parents=True)
    launch.mkdir()
    joblib.dump({"model": "celui-ci"}, root / REL)
    (root / REL.replace(".joblib", "_meta.json")).write_text(json.dumps({"algo": "LightGBM"}), encoding="utf-8")
    monkeypatch.setenv("PATRICK_DATA_ROOT", str(root))
    monkeypatch.delenv(model_files.ARTIFACT_BASE_ENV, raising=False)
    monkeypatch.chdir(launch)
    db_path = str(tmp_path / "patrick.db")
    conn = trackdb.connect(db_path)
    with conn:
        conn.execute("INSERT INTO snapshot (snapshot_id, created_at, data_hash) VALUES ('s', '2026-01-01', 'h')")
        conn.execute("INSERT INTO run (run_id, started_at, finished_at, config_json, config_hash, snapshot_id, git_sha, target, horizon, seed, lib_versions, status) "
                     "VALUES ('r', '2026-01-01', '2026-01-02', '{}', 'c', 's', 'g', 'AAA', 1, 42, '{}', 'done')")
        conn.execute("INSERT INTO trial (run_id, regime, algo, sampler, n_features, selector, params_json, is_best, artifact_path) "
                     "VALUES ('r', 'GLOBAL', 'LightGBM', 'Baseline', 5, 'shap', '{}', 1, ?)", (REL,))
    yield root, launch, db_path, conn
    conn.close()


def test_every_reader_finds_a_relative_model_from_another_folder(elsewhere):
    root, _launch, _db, conn = elsewhere
    assert [c.run_id for c in refresh.find_predictable_candidates(conn)] == ["r"]
    assert Path(model_files.require_model(REL)) == root / REL
    assert usage.find_model(REL) == root / REL
    assert champions.model_meta(REL) == {"algo": "LightGBM"}
    assert journal.model_hash(REL) is not None
    assert model_registry._versions(conn)[("AAA", 1)][0]["artifact_exists"] is True
    assert conn.execute("SELECT artifact_path FROM trial").fetchone()[0] == REL           # la base n'est pas réécrite


def test_prediction_and_explanation_load_that_file(elsewhere, monkeypatch):
    root, _launch, db_path, conn = elsewhere
    with conn:
        conn.execute("INSERT INTO prediction (trial_id, ts, fold_index, split, y_pred) VALUES (1, '2026-01-02', 0, 'live', 1)")

    class Loaded(Exception):
        pass

    def spy(path):
        raise Loaded(str(path))

    monkeypatch.setattr(joblib, "load", spy)
    for call in (lambda: predict.predict_live("r", db_path=db_path), lambda: explain.explain_last_prediction("AAA", 1, db_path=db_path),
                 lambda: explain.compute_drift_for_ticker_horizon("AAA", 1, db_path=db_path)):
        with pytest.raises(Loaded) as seen:
            call()
        assert Path(str(seen.value)) == root / REL


def test_the_launch_folder_keeps_its_priority(elsewhere):
    _root, launch, _db, _conn = elsewhere
    (launch / REL).parent.mkdir(parents=True)
    (launch / REL).write_bytes(b"ancien emplacement")
    assert model_files.find_file(REL) == launch / REL


def test_a_lost_model_says_where_it_was_searched(elsewhere):
    root, *_ = elsewhere
    with pytest.raises(FileNotFoundError, match="introuvable") as error:
        model_files.require_model("runs/perdu.joblib")
    assert str(root) in str(error.value)
    assert model_files.find_file(str(root / "absent.joblib")) is None
