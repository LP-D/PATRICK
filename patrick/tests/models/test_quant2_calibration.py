"""Lot quant 2 : Platt après coup et calibration groupée (PC7) sur données simulées dont la vraie carte est connue."""
from __future__ import annotations

import numpy as np
import pytest

from patrick.models.calib_binary import PlattMap, expit, logit
from patrick.models.calib_grouped import GroupedPlatt


def _sample(rng, n, true_map):
    p = np.clip(rng.beta(2, 2, n), 0.01, 0.99)
    return p, (rng.random(n) < true_map(p)).astype(float)


def test_platt_retrouve_sa_pente():
    rng = np.random.default_rng(2)
    p, y = _sample(rng, 60_000, lambda q: expit(0.4 * logit(q)))
    assert PlattMap().fit(p, y).coef_ == pytest.approx([0.0, 0.4], abs=0.03)


def test_pente_negative_ramenee_a_la_frequence_de_base():
    rng = np.random.default_rng(3)
    p, y = _sample(rng, 5_000, lambda q: 1 - q)
    out = PlattMap().fit(p, y).predict(np.array([0.1, 0.9]))
    assert out[0] == pytest.approx(out[1]) and out[0] == pytest.approx(y.mean(), abs=0.01)


def test_groupe_identique_retrecit_et_groupe_disperse_garde_chaque_actif():
    rng = np.random.default_rng(8)
    same = {str(i): _sample(rng, 300, lambda q: expit(0.5 * logit(q))) for i in range(20)}
    model = GroupedPlatt().fit(same)
    alone = [PlattMap().fit(*v).coef_ - [0, 0.5] for v in same.values()]
    pooled = [model.coef_[k] - [0, 0.5] for k in same]
    assert np.mean(np.square(pooled)) < 0.3 * np.mean(np.square(alone))
    slopes = {str(i): s for i, s in enumerate([0.0, 1.0, 2.0] * 5)}
    far = {k: _sample(rng, 5_000, lambda q, s=s: expit(s * logit(q))) for k, s in slopes.items()}
    model = GroupedPlatt().fit(far)
    assert max(abs(model.coef_[k][1] - s) for k, s in slopes.items()) < 0.15
    assert model.predict("inconnu", [0.5])[0] == pytest.approx(expit(model.group_[0]))


def test_horizon_plus_long_retrecit_plus():
    rng = np.random.default_rng(9)
    data = {str(i): _sample(rng, 400, lambda q, i=i: expit((i % 3) * 0.5 * logit(q))) for i in range(12)}
    spread = [np.std([c[1] for c in GroupedPlatt(horizon=h).fit(data).coef_.values()]) for h in (1, 20)]
    assert spread[1] < spread[0]
