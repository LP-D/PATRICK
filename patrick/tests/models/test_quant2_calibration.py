"""Lot quant 2 : calibrateurs sur données simulées dont la vraie carte est connue (PC3 à PC9)."""
from __future__ import annotations

import numpy as np
import pytest

from patrick.models.calib_binary import (
    BetaMap,
    MonotoneSplineMap,
    PlattMap,
    TemperatureMap,
    expit,
    logit,
)
from patrick.models.calib_context import (
    GroupedPlatt,
    RegimePlatt,
    prior_shift,
    rolling_recalibration,
)
from patrick.models.calib_dirichlet import DirichletMap


def _brier(p, y):
    return float(np.mean((p - y) ** 2))


def _sample(rng, n, true_map):
    p = np.clip(rng.beta(2, 2, n), 0.01, 0.99)
    return p, (rng.random(n) < true_map(p)).astype(float)


def test_beta_retrouve_ses_parametres():
    rng = np.random.default_rng(0)
    p, y = _sample(rng, 60_000, lambda q: expit(0.3 + 0.5 * np.log(q) - 1.5 * np.log(1 - q)))
    assert BetaMap().fit(p, y).coef_ == pytest.approx([0.3, 0.5, 1.5], abs=0.1)


def test_beta_garde_l_identite_quand_le_modele_est_calibre():
    rng = np.random.default_rng(1)
    p, y = _sample(rng, 60_000, lambda q: q)
    grid = np.linspace(0.05, 0.95, 19)
    assert np.abs(BetaMap().fit(p, y).predict(grid) - grid).max() < 0.02


def test_temperature_et_platt_retrouvent_leur_pente():
    rng = np.random.default_rng(2)
    p, y = _sample(rng, 60_000, lambda q: expit(0.4 * logit(q)))
    assert TemperatureMap().fit(p, y).coef_[0] == pytest.approx(0.4, abs=0.03)
    assert PlattMap().fit(p, y).coef_ == pytest.approx([0.0, 0.4], abs=0.03)


def test_pente_negative_ramenee_a_la_frequence_de_base():
    rng = np.random.default_rng(3)
    p, y = _sample(rng, 5_000, lambda q: 1 - q)
    out = PlattMap().fit(p, y).predict(np.array([0.1, 0.9]))
    assert out[0] == pytest.approx(out[1]) and out[0] == pytest.approx(y.mean(), abs=0.01)


def test_spline_croissante_et_proche_d_une_carte_en_marche():
    rng = np.random.default_rng(4)

    def step(q):
        return 0.3 + 0.4 / (1 + np.exp(-12 * (q - 0.5)))

    p, y = _sample(rng, 30_000, step)
    model = MonotoneSplineMap().fit(p, y)
    grid = np.linspace(0.05, 0.95, 50)
    q = model.predict(grid)
    assert (np.diff(q) >= -1e-9).all()
    platt = PlattMap().fit(p, y).predict(grid)
    assert np.abs(q - step(grid)).mean() < min(0.02, 0.6 * np.abs(platt - step(grid)).mean())


def test_dirichlet_retrouve_une_confusion_entre_classes():
    rng = np.random.default_rng(5)
    p = rng.dirichlet([2, 2, 2, 2], 20_000)
    W = np.eye(4)
    W[0, 1] = 0.6
    z = np.log(p) @ W.T
    true = np.exp(z) / np.exp(z).sum(axis=1, keepdims=True)
    y = (true.cumsum(axis=1) < rng.random((len(p), 1))).sum(axis=1).clip(0, 3)
    model = DirichletMap(penalties=(0.0001, 0.01, 1.0)).fit(p, y)
    q = model.predict(p)
    assert model.penalty_ == 0.0001 and q.sum(axis=1) == pytest.approx(1.0)
    assert np.abs(q - true).mean() < 0.01 < np.abs(p - true).mean()


def test_recalibration_glissante_ne_lit_que_le_denoue():
    rng = np.random.default_rng(6)
    p, y = _sample(rng, 600, lambda q: expit(0.2 * logit(q)))
    h, t = 20, 400
    changed = y.copy()
    changed[t - h + 1:] = 1 - changed[t - h + 1:]                 # ces lignes ne sont pas dénouées à la barre t
    a, b = (rolling_recalibration(p, v, h, window=300, every=1, start=t) for v in (y, changed))
    assert a[t] == b[t] and (a[:t] == p[:t]).all()
    changed[t - h] = 1 - changed[t - h]
    assert rolling_recalibration(p, changed, h, window=300, every=1, start=t)[t] != a[t]


def test_recalibration_glissante_suit_une_rupture():
    rng = np.random.default_rng(7)
    p = np.clip(rng.beta(2, 2, 3000), 0.01, 0.99)
    y = np.r_[rng.random(1500) < p[:1500], rng.random(1500) < expit(-1 + 0.2 * logit(p[1500:]))].astype(float)
    frozen = PlattMap().fit(p[:1500], y[:1500]).predict(p[2000:])
    assert _brier(rolling_recalibration(p, y, 1, start=1500)[2000:], y[2000:]) < _brier(frozen, y[2000:]) - 0.02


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


def test_regime_trop_court_prend_la_carte_globale():
    rng = np.random.default_rng(10)
    p = np.clip(rng.beta(2, 2, 6000), 0.01, 0.99)
    regime = np.where(np.arange(6000) % 2, "calme", "agite").astype(object)
    regime[:50] = "rare"
    y = (rng.random(6000) < np.where(regime == "calme", p, 1 - p)).astype(float)
    model = RegimePlatt(min_rows=250).fit(p, y, regime)
    assert set(model.maps_) == {"calme", "agite"}
    assert model.predict([0.9], ["calme"])[0] > 0.8 and model.predict([0.9], ["agite"])[0] < 0.6
    assert model.predict([0.9], ["rare"])[0] == model.global_.predict([0.9])[0]


def test_saerens_retrouve_les_nouvelles_frequences():
    rng = np.random.default_rng(11)

    def draw(n, up):
        y = rng.random(n) < up
        x = rng.normal(np.where(y, 1.0, -1.0), 1.0)
        return y.astype(float), expit(2 * x)                     # P(hausse | x) sous des fréquences 50 / 50
    y, p = draw(20_000, 0.8)
    q, prior = prior_shift(np.column_stack([1 - p, p]), [0.5, 0.5])
    assert prior[1] == pytest.approx(0.8, abs=0.02)
    assert _brier(q[:, 1], y) < _brier(p, y) - 0.01
