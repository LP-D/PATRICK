"""OP30 (arrêt du réglage après une série sans gain) et OP31 (départ depuis les réglages du champion)."""
from __future__ import annotations

import sqlite3

import numpy as np
import optuna
import pytest

from patrick.config.schema import TuningConfig
from patrick.tuning import patience
from patrick.tuning.optuna_runner import tune_config


@pytest.fixture()
def data():
    rng = np.random.default_rng(0)
    X = rng.normal(size=(240, 3))
    return X, np.digitize(X[:, 0] + rng.normal(0, 0.5, 240), [-0.7, 0, 0.7])


def test_stop_index_waits_for_the_minimum_then_for_the_patience():
    assert patience.stop_index([0.5] + [0.4] * 60, 10, min_trials=20) == 20
    assert patience.stop_index([0.1] * 24 + [0.6] + [None] * 60, 10, min_trials=20) == 20       # 0,1 depuis l'essai 1 : déjà sans gain
    assert patience.stop_index([0.1 + k / 100 for k in range(25)] + [None] * 60, 10, min_trials=20) == 35      # élagués = sans gain
    assert patience.stop_index([0.1, 0.2, 0.3], 10) is None


def _finished(path):
    study = optuna.load_study(study_name="s", storage=f"sqlite:///{path}")
    return [t for t in study.trials if t.state.is_finished()]


def test_a_study_stops_early_and_does_not_restart_on_resume(data, tmp_path, monkeypatch):
    monkeypatch.setattr(patience, "MIN_TRIALS", 3)
    monkeypatch.setattr(patience.stop_index, "__defaults__", (3,))
    kw = {"n_trials": 40, "cv_splits": 2, "horizon": 1, "storage_path": str(tmp_path / "o.db"), "study_name": "s", "patience": 2,
          "bounds": {"LogisticRegression": {"C": [0.1, 0.1001], "l1_ratio": [0.5, 0.5001]}}}
    first = tune_config(*data, "LogisticRegression", "none", **kw)
    n = len(_finished(tmp_path / "o.db"))
    assert 3 <= n < 40
    assert tune_config(*data, "LogisticRegression", "none", **kw) == first
    assert len(_finished(tmp_path / "o.db")) == n


def test_the_first_trial_is_the_champion_clipped_to_the_search_space(data, tmp_path):
    start = {"C": 50.0, "l1_ratio": 0.25, "autre": 1}
    tune_config(*data, "LogisticRegression", "none", n_trials=2, cv_splits=2, start_params=start, storage_path=str(tmp_path / "o.db"),
                study_name="s")
    trials = _finished(tmp_path / "o.db")
    assert len(trials) == 2 and trials[0].params == {"C": 10.0, "l1_ratio": 0.25}


def test_starting_point_refuses_an_incomplete_champion_and_rounds_integers():
    space = {"n_estimators": (100, 400), "max_depth": (3, 8), "min_samples_leaf": (1, 20)}
    assert patience.starting_point("RandomForest", {"max_depth": 5}, space) is None
    assert patience.starting_point("RandomForest", None, space) is None
    got = patience.starting_point("RandomForest", {"n_estimators": 900, "max_depth": 5, "min_samples_leaf": 2}, space)
    assert got == {"n_estimators": 400, "max_depth": 5, "min_samples_leaf": 2} and isinstance(got["max_depth"], int)


def test_options_off_leave_the_same_trials_and_the_same_json(data):
    plain = tune_config(*data, "LogisticRegression", "none", n_trials=4, cv_splits=2)
    assert tune_config(*data, "LogisticRegression", "none", n_trials=4, cv_splits=2, patience=0, start_params=None) == plain
    assert {"patience", "warm_start"}.isdisjoint(TuningConfig().model_dump())
    assert TuningConfig(patience=30, warm_start=True).model_dump()["patience"] == 30


def test_past_studies_are_read_without_writing(tmp_path):
    (tmp_path / "RUN_1").mkdir()
    path = tmp_path / "RUN_1" / "optuna.db"
    study = optuna.create_study(direction="maximize", storage=f"sqlite:///{path}")
    study.optimize(lambda t: [0.3, 0.5, 0.4][t.number], n_trials=3)
    study._storage.remove_session() if hasattr(study._storage, "remove_session") else None
    before = path.read_bytes()
    studies = patience.past_studies(tmp_path)
    assert studies == [[0.3, 0.5, 0.4]] and path.read_bytes() == before
    result = patience.replay([[0.5] + [0.4] * 38 + [0.7]], 10)
    assert result["saved"] == pytest.approx(0.5) and result["changed"] == 1 and result["mean_loss"] == pytest.approx(0.2)
    (tmp_path / "RUN_2").mkdir()
    sqlite3.connect(tmp_path / "RUN_2" / "optuna.db").close()                 # fichier vide : ignoré
    assert len(patience.past_studies(tmp_path)) == 1
