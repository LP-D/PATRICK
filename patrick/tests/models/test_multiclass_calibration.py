"""Calibrations à 4 classes en plus de l'isotone et de Platt : température (I17) et Venn-Abers (I16)."""
from __future__ import annotations

import numpy as np
import pytest
from sklearn.base import BaseEstimator, ClassifierMixin

from patrick.models.calibration import CALIBRATION_METHODS, fit_prefit_calibrator
from patrick.models.multiclass_calibration import (
    TemperatureCalibrated,
    VennAbersCalibrated,
)


class _Overconfident(ClassifierMixin, BaseEstimator):
    """Classifieur « déjà ajusté » : logits vrais multipliés par `scale` (> 1 : trop sûr de lui)."""

    classes_ = np.array([0, 1, 2, 3])

    def __init__(self, scale: float = 1.0):
        self.scale = scale

    def __sklearn_is_fitted__(self):
        return True

    def fit(self, X, y):
        return self

    def predict(self, X):
        return self.classes_[np.argmax(self.predict_proba(X), axis=1)]

    def predict_proba(self, X):
        z = np.asarray(X, dtype=float) * self.scale
        z -= z.max(axis=1, keepdims=True)
        e = np.exp(z)
        return e / e.sum(axis=1, keepdims=True)


def _data(n, seed):
    """X = vrais logits ; y tiré de softmax(X) : un modèle à l'échelle 1 est parfaitement calibré."""
    rng = np.random.default_rng(seed)
    X = rng.normal(0, 1.2, (n, 4))
    p = np.exp(X) / np.exp(X).sum(axis=1, keepdims=True)
    y = np.array([rng.choice(4, p=row) for row in p])
    return X, y


def _nll(proba, y):
    return float(-np.mean(np.log(np.clip(proba[np.arange(len(y)), y], 1e-15, 1))))


def test_temperature_recovers_the_overconfidence_factor_and_keeps_the_ranking():
    X, y = _data(3000, 0)
    clf = _Overconfident(3.0)
    cal = TemperatureCalibrated(clf).fit(X[:1500], y[:1500])
    assert cal.temperature_ == pytest.approx(3.0, rel=0.15)
    raw, out = clf.predict_proba(X[1500:]), cal.predict_proba(X[1500:])
    assert np.allclose(out.sum(axis=1), 1.0)
    assert (raw.argmax(axis=1) == out.argmax(axis=1)).all()          # la classe prédite ne change pas
    assert (cal.predict(X[1500:]) == raw.argmax(axis=1)).all()
    assert _nll(out, y[1500:]) < _nll(raw, y[1500:])


def test_temperature_falls_back_to_one_without_usable_rows():
    cal = TemperatureCalibrated(_Overconfident(2.0)).fit(np.zeros((1, 4)), np.array([9]))
    assert cal.temperature_ == 1.0


def test_venn_abers_improves_an_overconfident_model_and_returns_distributions():
    X, y = _data(1200, 1)
    clf = _Overconfident(3.0)
    cal = VennAbersCalibrated(clf).fit(X[:600], y[:600])
    assert len(cal.cal_labels_) == VennAbersCalibrated.MAX_CAL_ROWS          # coût quadratique : lignes les plus récentes
    out = cal.predict_proba(X[600:900])
    assert out.shape == (300, 4) and np.allclose(out.sum(axis=1), 1.0) and (out > 0).all()
    assert _nll(out, y[600:900]) < _nll(clf.predict_proba(X[600:900]), y[600:900])


def test_venn_abers_leaves_a_class_absent_from_calibration_untouched_before_renormalising():
    X, y = _data(200, 2)
    y = np.where(y == 3, 2, y)                     # la classe 3 n'apparaît jamais dans la calibration
    cal = VennAbersCalibrated(_Overconfident(1.0)).fit(X, y)
    out = cal.predict_proba(X[:20])
    assert np.allclose(out.sum(axis=1), 1.0)


@pytest.mark.parametrize("method", ["temperature", "venn_abers", "isotonic", "sigmoid"])
def test_fit_prefit_calibrator_dispatches_every_method(method):
    assert method in CALIBRATION_METHODS
    X, y = _data(400, 3)
    cal = fit_prefit_calibrator(_Overconfident(2.0), X[:300], y[:300], method=method)
    out = cal.predict_proba(X[300:])
    assert out.shape == (100, 4) and np.allclose(out.sum(axis=1), 1.0)
    assert list(cal.classes_) == [0, 1, 2, 3]


def test_fit_prefit_calibrator_refuses_an_unknown_method():
    with pytest.raises(ValueError):
        fit_prefit_calibrator(_Overconfident(1.0), np.zeros((4, 4)), np.arange(4), method="beta")


def _ivap_reference(scores_cal, y_cal, scores):
    """Définition directe (une régression isotone sklearn par score et par étiquette) : la version rapide doit la reproduire."""
    from sklearn.isotonic import IsotonicRegression

    p0, p1 = np.empty(len(scores)), np.empty(len(scores))
    for i, s in enumerate(scores):
        x = np.append(scores_cal, s)
        for label, out in ((0.0, p0), (1.0, p1)):
            iso = IsotonicRegression(out_of_bounds="clip", y_min=0.0, y_max=1.0).fit(x, np.append(y_cal, label))
            out[i] = float(iso.predict([s])[0])
    return p0, p1


@pytest.mark.parametrize("tied", [False, True])
def test_fast_ivap_matches_the_direct_definition(tied):
    from patrick.models.multiclass_calibration import _ivap

    rng = np.random.default_rng(5)
    cal = rng.uniform(0, 1, 120)
    test = np.concatenate([rng.uniform(-0.1, 1.1, 60), cal[:10]])          # dont des scores égaux à ceux de la calibration
    if tied:                                                                # scores à paliers, comme une forêt
        cal, test = np.round(cal * 20) / 20, np.round(test * 20) / 20
    y = (rng.uniform(0, 1, len(cal)) < cal).astype(float)
    fast, ref = _ivap(cal, y, test), _ivap_reference(cal, y, test)
    assert np.allclose(fast[0], ref[0]) and np.allclose(fast[1], ref[1])
    assert (fast[0] <= fast[1] + 1e-12).all()
