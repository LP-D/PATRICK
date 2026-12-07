"""C44 (200 idées) : une carte isotonique ajustée sur trop peu de lignes d'une classe (3 « hausse forte ») est un escalier instable ;
sous `calibration_min_class_rows` lignes pour une classe du modèle, l'ajustement passe à Platt. Règle des runs neufs : un run enregistré
(minimum 0) garde son JSON, son hachage et sa calibration."""
from __future__ import annotations

import numpy as np
import pytest
from sklearn.datasets import make_classification

from patrick.config import defaults as D
from patrick.config.schema import RunConfig
from patrick.data.store import DataStore
from patrick.models import calibration as cal
from patrick.pipeline import engine


class _Fitted:
    classes_ = np.array([0, 1, 2, 3])


def test_isotonic_falls_back_to_platt_below_the_minimum_rows_of_a_class():
    y_cal = np.array([0] * 30 + [1] * 30 + [2] * 30 + [3] * 3)
    assert cal.min_class_rows(_Fitted(), y_cal) == 3
    assert cal.effective_method("isotonic", _Fitted(), y_cal, 10) == "sigmoid"
    assert cal.effective_method("isotonic", _Fitted(), y_cal, 3) == "isotonic"      # au minimum : gardée
    assert cal.effective_method("isotonic", _Fitted(), y_cal, 0) == "isotonic"      # run d'avant la règle
    assert cal.effective_method("sigmoid", _Fitted(), y_cal, 10) == "sigmoid"
    assert cal.min_class_rows(_Fitted(), np.array([0, 1, 2])) == 0                  # classe absente


def _data(n=900, seed=0):
    X, y = make_classification(n_samples=n, n_features=8, n_informative=5, n_classes=4, n_clusters_per_class=1,
                               weights=[0.1, 0.4, 0.4, 0.1], random_state=seed)
    split = int(n * 0.75)
    return X[:split], y[:split], X[split:], y[split:]


@pytest.mark.parametrize(("minimum", "expected"), [(0, "isotonic"), (10_000, "sigmoid")])
def test_the_walk_forward_fit_uses_the_method_the_rule_picks(monkeypatch, minimum, expected):
    seen = []
    real = cal.fit_prefit_calibrator
    monkeypatch.setattr(cal, "fit_prefit_calibrator",
                        lambda clf, X_cal, y_cal, method="isotonic": (seen.append(method), real(clf, X_cal, y_cal, method))[1])
    engine._reset_calibration_skips()
    X_tr, y_tr, X_te, y_te = _data()
    engine._fit_eval_full(X_tr, y_tr, X_te, y_te, "none", "RandomForest", 42, calibration=True, calibration_gap=5,
                          calibration_method="isotonic", calibration_min_class_rows=minimum)
    assert seen == [expected]
    assert engine._CALIBRATION_PLATT_FALLBACKS == (1 if expected == "sigmoid" else 0)


def test_a_recorded_run_keeps_its_json_and_hash_and_an_uncalibrated_run_ignores_the_field():
    before = RunConfig.model_validate({"objective": {"target_symbol": "^GSPC"}, "models": {"calibration": True}})
    assert before.models.calibration_min_class_rows == 0
    assert "calibration_min_class_rows" not in before.model_dump_json()              # même JSON qu'avant le champ
    ruled = before.model_copy(deep=True)
    ruled.models.calibration_min_class_rows = D.CALIBRATION_MIN_CLASS_ROWS
    assert engine._config_hash(ruled) != engine._config_hash(before)                 # la règle change la définition du run
    plain = RunConfig.model_validate({"objective": {"target_symbol": "^GSPC"}})
    plain_ruled = plain.model_copy(deep=True)
    plain_ruled.models.calibration_min_class_rows = D.CALIBRATION_MIN_CLASS_ROWS
    assert engine._config_hash(plain_ruled) == engine._config_hash(plain)            # sans calibration, sans effet
    assert RunConfig.model_validate_json(ruled.model_dump_json()).models.calibration_min_class_rows == D.CALIBRATION_MIN_CLASS_ROWS


class _Stop(Exception):
    pass


@pytest.mark.parametrize(("calibration", "snapshot_id", "expected"),
                         [(True, None, D.CALIBRATION_MIN_CLASS_ROWS), (False, None, 0), (True, "snap", 0)])
def test_only_a_fresh_calibrated_run_gets_the_minimum(tmp_path, monkeypatch, calibration, snapshot_id, expected):
    def stop():
        raise _Stop

    monkeypatch.setattr(engine, "_reset_calibration_skips", stop)                 # appelé juste après les règles des runs neufs
    config = RunConfig.model_validate({"objective": {"target_symbol": "^GSPC"}, "models": {"calibration": calibration}})
    with pytest.raises(_Stop):
        engine.run_pipeline(config, store=DataStore(root=str(tmp_path / "store")), db_path=str(tmp_path / "t.db"),
                            snapshot_id=snapshot_id)
    assert config.models.calibration_min_class_rows == expected
