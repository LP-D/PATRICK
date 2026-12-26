"""Lot quant 2 : combinaisons sur données simulées dont le meilleur mélange est connu (PC10 à PC18)."""
from __future__ import annotations

import numpy as np
import pytest

from patrick.models.calib_binary import expit
from patrick.models.combine_online import (
    adahedge_weights,
    choose_forget,
    discounted_weights,
    hedge_weights,
)
from patrick.models.combine_reconcile import (
    drift_from_probability,
    mint,
    probability_from_drift,
)
from patrick.models.combine_static import (
    BetaLinearPool,
    ExtremizedPool,
    HorizonCombiner,
    brier_weights,
    log_pool,
    shrunk_weights,
)


def _brier(p, y):
    return float(np.mean((p - y) ** 2))


def _split_information(rng, n=20_000, k=3):
    """Chaque modèle voit un signal indépendant et donne la probabilité calibrée sachant SON signal : la moyenne est trop timide."""
    from scipy.special import ndtr

    x = rng.normal(size=(n, k))
    y = (x.sum(axis=1) + rng.normal(size=n) > 0).astype(float)
    return ndtr(x / np.sqrt(k)), y


def test_etalement_corrige_une_moyenne_trop_timide():
    rng = np.random.default_rng(0)
    P, y = _split_information(rng)
    mean = P[10_000:].mean(axis=1)
    blp, ext = BetaLinearPool().fit(P[:10_000], y[:10_000]), ExtremizedPool().fit(P[:10_000], y[:10_000])
    assert blp.a_ > 1.5 and blp.b_ > 1.5 and ext.a_ > 1.5
    for m in (blp, ext):
        assert _brier(m.predict(P[10_000:]), y[10_000:]) < _brier(mean, y[10_000:]) - 0.01


def test_melange_logarithmique_unanimite_et_poids():
    assert log_pool([[0.7, 0.7, 0.7]])[0] == pytest.approx(0.7)
    assert log_pool([[0.2, 0.9]], [0.0, 1.0])[0] == pytest.approx(0.9)


def test_poids_brier_retrouves():
    rng = np.random.default_rng(1)
    P = rng.uniform(0.05, 0.95, (60_000, 3))
    y = (rng.random(len(P)) < P @ [0.7, 0.3, 0.0]).astype(float)
    assert brier_weights(P, y) == pytest.approx([0.7, 0.3, 0.0], abs=0.03)
    w, s = shrunk_weights(P, y)
    assert s <= 0.25 and w.sum() == pytest.approx(1.0)


def test_modeles_identiques_retrecis_vers_l_equiponderation():
    p = np.linspace(0.1, 0.9, 600)
    y = (np.random.default_rng(2).random(600) < p).astype(float)
    w, s = shrunk_weights(np.column_stack([p, p]), y)
    assert s == 1.0 and w == pytest.approx([0.5, 0.5])


def test_horizon_d_appoint_utile_puis_inutile():
    rng = np.random.default_rng(3)
    z = rng.normal(size=(20_000, 2))
    y = (rng.random(20_000) < expit(z @ [1.0, 0.8])).astype(float)
    assert HorizonCombiner().fit(expit(z), y).coef_ == pytest.approx([0, 1.0, 0.8], abs=0.1)
    y = (rng.random(20_000) < expit(z[:, 0])).astype(float)
    assert abs(HorizonCombiner().fit(expit(z), y).coef_[2]) < 0.05


@pytest.mark.parametrize("weights", [hedge_weights, adahedge_weights, discounted_weights])
def test_poids_en_ligne_causaux(weights):
    rng = np.random.default_rng(4)
    L = rng.random((200, 4))
    h, t = 5, 120
    future = L.copy()
    future[t - h + 1:] = rng.random(future[t - h + 1:].shape)
    a, b = weights(L, h), weights(future, h)
    assert a[:t + 1] == pytest.approx(b[:t + 1]) and a.sum(axis=1) == pytest.approx(1.0)
    assert a[0] == pytest.approx(np.full(4, 0.25))


def test_regret_borne_et_bon_modele_retrouve():
    rng = np.random.default_rng(5)
    n, k = 3000, 5
    L = np.clip(0.25 + 0.1 * rng.normal(size=(n, k)), 0, 1)
    L[:, 2] = np.clip(L[:, 2] - 0.05, 0, 1)
    best = L.sum(axis=0).min()
    for w in (hedge_weights(L), adahedge_weights(L)):
        assert (w * L).sum() - best < np.sqrt(n * np.log(k) / 2) + 2
        assert w[-1].argmax() == 2 and w[-1, 2] > 0.95


def test_dormant_garde_son_poids_et_ne_pese_pas_absent():
    rng = np.random.default_rng(6)
    L = np.full((400, 3), 0.25) + 0.01 * rng.normal(size=(400, 3))
    L[:, 0] = 0.05
    L[100:300, 0] = np.nan
    w = hedge_weights(L, eta=0.5)
    assert (w[100:300, 0] == 0).all() and w.sum(axis=1) == pytest.approx(1.0)
    assert w[300, 0] == pytest.approx(w[99, 0], abs=0.05) and w[300, 0] > 0.9


def test_oubli_court_choisi_quand_le_meilleur_modele_change():
    rng = np.random.default_rng(7)
    n = 2000
    truth = rng.uniform(0.05, 0.95, n)
    y = (rng.random(n) < truth).astype(float)
    turn = (np.arange(n) // 200) % 2 == 0
    P = np.column_stack([np.where(turn, truth, 1 - truth), np.where(turn, 1 - truth, truth)])
    assert choose_forget(P, y, power=4.0) <= 0.97
    steady = np.column_stack([truth, 1 - truth])
    assert choose_forget(steady, y, power=4.0) >= 0.99


def test_mint_coherent_et_plus_precis():
    rng = np.random.default_rng(8)
    w = np.array([0.5, 0.3, 0.2])
    S = np.vstack([w, np.eye(3)])
    truth = rng.normal(size=(5000, 3)) @ S.T
    sd = np.array([0.3, 1.0, 1.0, 1.0])
    base = truth + rng.normal(size=truth.shape) * sd
    out = mint(base, S, np.diag(sd ** 2))
    assert out[:, 0] == pytest.approx(out[:, 1:] @ w)
    assert (np.mean((out - truth) ** 2, axis=0) <= np.mean((base - truth) ** 2, axis=0)).all()
    assert mint(truth, S, np.diag(sd ** 2)) == pytest.approx(truth)


def test_probabilite_et_derive_aller_retour():
    p = np.array([0.2, 0.5, 0.8])
    assert probability_from_drift(drift_from_probability(p, 0.02), 0.02) == pytest.approx(p)
