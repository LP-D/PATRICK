"""Lot quant 2 : scores et conforme sur données simulées à réponse connue (PC1, PC2, PC19 à PC25)."""
from __future__ import annotations

import numpy as np
import pytest

from patrick.validation import conformal
from patrick.validation.conformal_cqr import cqr_intervals, interval_score
from patrick.validation.conformal_online import (
    adaptive_thresholds,
    pid_thresholds,
    split_thresholds,
    summary,
)
from patrick.validation.metrics import crps_sample
from patrick.validation.score_corp import decomposition, reliability_curve
from patrick.validation.score_pit import berkowitz_test, knuppel_test, pit_from_sample
from patrick.validation.score_weighted import magnitude_brier, risk_coverage, tail_crps


@pytest.mark.parametrize("kind", ["brier", "log"])
def test_decomposition_exacte_et_calibration_reconnue(kind):
    rng = np.random.default_rng(100)
    p = rng.uniform(0.05, 0.95, 4000)
    y = (rng.random(4000) < p).astype(float)
    good = decomposition(p, y, kind, n_null=99)
    assert good["score"] == pytest.approx(good["mcb"] - good["dsc"] + good["unc"])
    assert good["mcb"] >= 0 and good["dsc"] >= 0 and good["mcb_p_value"] > 0.05
    assert good["mcb"] == pytest.approx(good["mcb_null"], abs=0.004)
    bad = decomposition(p ** 3, y, kind, n_null=99)
    assert bad["mcb_p_value"] == pytest.approx(0.01) and bad["dsc"] == pytest.approx(good["dsc"])


def test_taille_du_test_mcb_avec_labels_qui_se_chevauchent():
    rng = np.random.default_rng(1)
    h, n, rejects = 10, 500, 0
    for i in range(100):
        p = np.repeat(rng.uniform(0.3, 0.7, n // h), h)
        y = (np.repeat(rng.random(n // h), h) < p).astype(float)
        rejects += decomposition(p, y, horizon=h, n_null=39, seed=i)["mcb_p_value"] <= 0.05
    assert rejects <= 12


def test_courbe_corp_dans_sa_bande_puis_dehors():
    rng = np.random.default_rng(2)
    p = rng.uniform(0.05, 0.95, 2000)
    y = (rng.random(2000) < p).astype(float)
    good, bad = reliability_curve(p, y), reliability_curve(np.clip(p + 0.25, 0, 1), y)
    assert good["outside"] < 0.25 and bad["outside"] > 0.7
    assert (np.diff(good["curve"]) >= 0).all()


def test_conforme_adaptatif_sans_delai_egal_a_l_existant():
    rng = np.random.default_rng(3)
    p = rng.uniform(0.3, 0.7, 500)
    y = (rng.random(500) < p).astype(int)
    s = np.where(y == 1, 1 - p, p)
    ref = conformal.direction_sets(p, y, alpha=0.2, method="aci", gamma=0.02)
    q = adaptive_thresholds(s, 0.2, gamma=0.02)
    assert np.where(y == 1, ref["contains_up"], ref["contains_down"]).tolist() == (s <= q).tolist()


@pytest.mark.parametrize("fn", [split_thresholds, adaptive_thresholds, pid_thresholds])
def test_seuils_causaux_avec_delai(fn):
    rng = np.random.default_rng(4)
    s = rng.random(300)
    other, h, t = s.copy(), 10, 200
    other[t - h + 1:] = rng.random(len(other) - (t - h + 1))
    assert fn(s, horizon=h)[:t + 1].tolist() == fn(other, horizon=h)[:t + 1].tolist()


def test_derive_couverture_tenue_par_adaptatif_et_pid():
    rng = np.random.default_rng(5)
    s = np.abs(rng.normal(size=4000)) * np.linspace(1, 6, 4000)
    split = summary(s, split_thresholds(s, 0.1))["coverage"]
    aci = summary(s, adaptive_thresholds(s, 0.1, gamma=0.02))["coverage"]
    pid = summary(s, pid_thresholds(s, 0.1))["coverage"]
    assert abs(aci - 0.9) < 0.01 and abs(pid - 0.9) < 0.01 and split < min(aci, pid)


def test_cqr_corrige_une_bande_trop_etroite():
    rng = np.random.default_rng(6)
    sigma = np.where(np.arange(6000) % 200 < 100, 1.0, 3.0)
    y = rng.normal(size=6000) * sigma
    lo, hi = cqr_intervals(y, -0.8 * sigma, 0.8 * sigma, 0.2, scale=sigma)
    m = np.isfinite(lo)
    inside = (y >= lo) & (y <= hi)
    assert inside[m].mean() == pytest.approx(0.8, abs=0.02)
    assert inside[m & (sigma == 3)].mean() == pytest.approx(0.8, abs=0.03)
    q = np.quantile(y, [0.1, 0.9])
    assert interval_score(y[m], lo[m], hi[m]).mean() < interval_score(y[m], np.full(m.sum(), q[0]), np.full(m.sum(), q[1])).mean()


def test_pit_taille_et_puissance():
    rng = np.random.default_rng(7)
    size = {"b": 0, "k": 0}
    for _ in range(200):
        u = rng.random(250)
        size["b"] += berkowitz_test(u)["p_value"] < 0.05
        size["k"] += knuppel_test(u)["p_value"] < 0.05
    assert 2 <= size["b"] <= 22 and 2 <= size["k"] <= 26
    z = rng.normal(size=1000) * 1.4
    u = pit_from_sample(z, np.zeros(1000), rng.normal(size=5000))
    assert berkowitz_test(u)["p_value"] < 0.001 and knuppel_test(u)["p_value"] < 0.001


def test_a_horizon_long_berkowitz_se_trompe_et_knuppel_tient():
    from scipy.stats import norm

    rng = np.random.default_rng(8)
    h, b, k = 5, 0, 0
    for _ in range(100):
        e = rng.normal(size=600 + h)
        u = norm.cdf(np.convolve(e, np.ones(h), "valid")[:600] / np.sqrt(h))
        b += berkowitz_test(u)["p_value"] < 0.05
        k += knuppel_test(u, h)["p_value"] < 0.05
    assert b > 95 and k < 20


def test_crps_de_queue_exact_et_partage():
    rng = np.random.default_rng(9)
    r, y, point = rng.normal(size=300), rng.normal(size=20) * 2, np.zeros(20)
    grid = np.linspace(-9, 9, 18_001)
    F = np.searchsorted(np.sort(r), grid, side="right") / len(r)
    w = (grid <= -1) | (grid >= 1)
    direct = [float(np.sum(w * (F - (yi <= grid)) ** 2) * (grid[1] - grid[0])) for yi in y]
    assert tail_crps(y, point, r, -1.0, 1.0) == pytest.approx(direct, abs=2e-3)
    assert tail_crps(y, point, r) == pytest.approx(crps_sample(y, point, r))
    assert tail_crps(y, point, r, 0.0, 0.0) == pytest.approx(crps_sample(y, point, r))


def test_ampleur_attendue_propre_ampleur_realisee_impropre():
    rng = np.random.default_rng(10)
    n = 100_000
    vol = rng.uniform(0.5, 2, n)
    y = (rng.random(n) < 0.6).astype(float)
    move = vol * np.where(y == 1, 1.0, 3.0)                      # les baisses sont trois fois plus amples
    truth, liar = np.full(n, 0.6), np.full(n, 0.6 / (0.6 + 0.4 * 3))
    assert magnitude_brier(truth, y, vol) < magnitude_brier(liar, y, vol)
    assert magnitude_brier(truth, y, move) > magnitude_brier(liar, y, move)


def test_risque_couverture():
    rng = np.random.default_rng(11)
    p = rng.uniform(0.2, 0.8, 20_000)
    y = (rng.random(20_000) < p).astype(float)
    good = risk_coverage(p, y)
    assert good["accuracy"][0] > good["accuracy"][-1] + 0.1 and good["aurc"] < good["aurc_random"] - 0.03
    noise = risk_coverage(p, (rng.random(20_000) < 0.5).astype(float))
    assert abs(noise["aurc"] - noise["aurc_random"]) < 0.02
    flat = risk_coverage(np.full(100, 0.6), np.r_[np.ones(50), np.zeros(50)])
    assert flat["accuracy"] == pytest.approx([0.5] * 6)          # confiance égale : l'ordre des lignes ne compte pas
