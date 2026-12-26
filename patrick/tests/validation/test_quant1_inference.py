"""Lot 1 des idées quant (`docs/research/quant-1-inference-2026-12-26.md`) : chaque outil gardé est jugé sous H0 (taille) et là où l'effet existe (puissance ou valeur connue)."""
from __future__ import annotations

import numpy as np
import pytest
from judge_support import ar1, rejection_rate, world
from scipy.stats import norm

from patrick.validation.multiplicity import (
    control_labels,
    obrien_fleming_bounds,
    panel_auc,
    romano_wolf,
    sharpe_haircut,
    weighted_bh,
)
from patrick.validation.small_sample import (
    auc_influence,
    cosine_count,
    effective_sample_size,
    equivalence_test,
    fixed_b_auc_gap,
    fixed_b_dm,
)

N = 260


def _overlap(rng, h: int, columns: int, common: float = 0.0) -> np.ndarray:
    """N x `columns` sommes de h chocs qui se recouvrent, corrélation `common` entre colonnes."""
    e = np.sqrt(1 - common) * rng.normal(size=(N + h, columns)) + np.sqrt(common) * rng.normal(size=(N + h, 1))
    c = np.vstack([np.zeros(columns), np.cumsum(e, axis=0)])
    return (c[h:h + N] - c[:N]) / np.sqrt(h)


def _equal_losses(rng, h: int):
    s = 0.15 * ar1(rng, N)
    y = world(rng, n=N, h=h, b1=0.0, mu=0.0)["y"]
    return (0.5 + s - y) ** 2, (0.5 - s - y) ** 2


@pytest.mark.parametrize("h", [1, 10, 30])
def test_fixed_b_dm_keeps_its_size_even_with_few_blocks(h):
    rate = rejection_rate(lambda rng: fixed_b_dm(*_equal_losses(rng, h), h)["p_value"], 800, seed=1)
    assert 0.03 <= rate <= 0.08                      # 5 % à 3,5 erreurs Monte-Carlo près (0,8 point)


def test_fixed_b_dm_sees_a_real_edge_and_its_direction():
    def p(rng):
        w = world(rng, h=20, b1=0.6)
        return fixed_b_dm((w["p1"] - w["y"]) ** 2, (0.5 - w["y"]) ** 2, 20)["p_better"]

    assert rejection_rate(p, 300, seed=2) > 0.25     # 13 blocs : le DM en place ne rend aucun verdict


def test_fixed_b_refuses_to_judge_below_eight_blocks():
    out = fixed_b_dm(np.arange(200.0), np.zeros(200), h=30)
    assert np.isnan(out["p_value"]) and out["untestable_reason"] == "too_few_blocks"
    assert cosine_count(260, 30) == 4


def _auc_duel(rng, h: int, noise_a: float, noise_b: float) -> dict:
    z = ar1(rng, N)
    y = (0.3 * z + _overlap(rng, h, 1)[:, 0] > 0).astype(float)
    return fixed_b_auc_gap(y, z + noise_a * ar1(rng, N), z + noise_b * ar1(rng, N), h)


@pytest.mark.parametrize("h", [1, 20])
def test_auc_gap_size_at_equal_skill_and_power(h):
    assert 0.025 <= rejection_rate(lambda rng: _auc_duel(rng, h, 0.7, 0.7)["p_better"], 500, seed=3) <= 0.095
    # 13 blocs à h = 20 : la puissance y reste faible (~20 %), mais le DeLong en place ne rend aucun verdict
    assert rejection_rate(lambda rng: _auc_duel(rng, h, 0.0, 6.0)["p_better"], 300, seed=4) > 0.13


def test_auc_influence_is_the_delong_auc_in_time_order():
    y, p = np.array([0, 1, 0, 1, 1]), np.array([0.1, 0.4, 0.5, 0.8, 0.9])
    auc, psi = auc_influence(y, p)
    assert auc[0] == pytest.approx(5 / 6)
    assert psi.sum() == pytest.approx(0)
    assert psi[0, 2] < 0 < psi[0, 0]                 # la baisse notée 0,5 coûte à l'AUC, celle notée 0,1 la sert


def test_equivalence_verdicts():
    assert equivalence_test(0.001, 0.01, 0.05)["verdict"] == "equivalent"
    assert equivalence_test(0.10, 0.01, 0.05)["verdict"] == "different"
    assert equivalence_test(0.025, 0.005, 0.05)["verdict"] == "different_but_small"
    assert equivalence_test(0.02, 0.05, 0.05)["verdict"] == "undecided"
    assert equivalence_test(0.02, 0.0, 0.05)["verdict"] is None


def test_equivalence_is_wrongly_declared_at_most_five_percent_at_the_margin():
    x = np.random.default_rng(5).normal(0.05, 0.01, 4000)
    wrong = np.mean([equivalence_test(d, 0.01, 0.05)["p_equivalence"] < 0.05 for d in x])
    assert 0.035 <= wrong <= 0.065


def test_effective_sample_size_of_overlapping_and_independent_rows():
    rng = np.random.default_rng(6)
    ratio = [effective_sample_size(_overlap(rng, 10, 1)[:, 0], 10)["ratio"] for _ in range(200)]
    assert 0.8 < np.median(ratio) < 1.6               # sommes de h chocs : n / h est la bonne taille
    free = [effective_sample_size(rng.normal(size=N), 10)["ratio"] for _ in range(100)]
    assert np.median(free) > 5                        # lignes indépendantes : n / h en compte dix fois trop peu


@pytest.mark.parametrize("h", [1, 10])
def test_romano_wolf_controls_any_false_discovery(h):
    rng, false, found = np.random.default_rng(7), 0, 0.0
    for r in range(300):
        g = _overlap(rng, h, 15, common=0.5)
        g[:, :3] += 0.25 * np.sqrt(h)
        out = romano_wolf(g, h, n_draws=499, seed=r)["rejected"]
        false, found = false + out[3:].any(), found + out[:3].mean()
    assert false / 300 <= 0.095
    assert found / 300 > 0.6


def test_romano_wolf_untestable_with_too_few_blocks():
    out = romano_wolf(np.random.default_rng(0).normal(size=(100, 3)), h=30)
    assert np.isnan(out["p_adjusted"]).all() and not out["rejected"].any()


def test_sharpe_haircut_known_values_and_size():
    one = sharpe_haircut(0.15, 500, 1)
    assert one["adjusted"] == pytest.approx(0.15) and one["haircut"] == pytest.approx(0, abs=1e-9)
    many = sharpe_haircut(0.15, 500, 45)
    assert many["p_adjusted"] == pytest.approx(45 * one["p_value"]) and 0 < many["adjusted"] < 0.15
    assert sharpe_haircut(0.02, 500, 45)["adjusted"] == 0.0
    rng = np.random.default_rng(8)
    best = [(x.mean(0) / x.std(0, ddof=1)).max() for x in (rng.normal(size=(300, 20)) for _ in range(500))]
    assert np.mean([sharpe_haircut(b, 300, 20)["p_adjusted"] < 0.10 for b in best]) <= 0.085     # 5 % unilatéral


def test_weighted_bh_equal_weights_is_bh_and_weights_move_power():
    p = {"a": 0.012, "b": 0.30, "c": 0.9, "d": 0.8, "e": 0.7, "f": 0.6, "g": 0.5, "h": 0.4}
    assert weighted_bh(p, dict.fromkeys(p, 2.0))["results"]["a"]["significant"]
    p["a"] = 0.03
    assert not weighted_bh(p, dict.fromkeys(p, 1.0))["results"]["a"]["significant"]
    assert weighted_bh(p, {**dict.fromkeys(p, 1.0), "a": 5.0})["results"]["a"]["significant"]


@pytest.mark.parametrize("looks", [1, 5, 12])
def test_obrien_fleming_spends_exactly_alpha(looks):
    f = np.arange(1, looks + 1) / looks
    bounds = obrien_fleming_bounds(f)
    z = np.cumsum(np.random.default_rng(9).normal(size=(100_000, looks)), axis=1) / np.sqrt(np.arange(1, looks + 1))
    assert (z > bounds).any(axis=1).mean() == pytest.approx(0.05, abs=0.004)
    assert (np.diff(bounds) < 0).all()                # très sévère au début, presque 1,645 à la fin


def test_panel_auc_does_not_mistake_a_common_market_for_many_proofs():
    rng, hits = np.random.default_rng(10), 0
    for _ in range(200):
        y = (_overlap(rng, 1, 12, common=0.5) > 0).astype(int)
        shared = ar1(rng, N)
        assets = [{"dates": range(N), "y": y[:, i], "p": shared + 0.5 * ar1(rng, N)} for i in range(12)]
        hits += panel_auc(assets, 1)["p_value"] < 0.05
    assert hits / 200 <= 0.10
    w = [world(rng, b1=0.5) for _ in range(12)]
    out = panel_auc([{"dates": range(N), "y": x["y"], "p": x["p1"]} for x in w], 1)
    assert out["p_value"] < 0.01 and out["mean"] > 0.55 and 0.2 < out["design"] < 4


def test_control_labels_have_the_asked_rate_and_overlap():
    rng = np.random.default_rng(11)
    y = np.array([control_labels(rng, N, 10, 0.6) for _ in range(500)])
    assert y.mean() == pytest.approx(0.6, abs=0.02)
    assert np.corrcoef(y[:, 100], y[:, 101])[0, 1] > 0.5 and abs(np.corrcoef(y[:, 100], y[:, 120])[0, 1]) < 0.15


def test_the_brier_chain_stays_silent_on_control_labels():
    rng = np.random.default_rng(12)

    def p(r):
        y = control_labels(rng, N, 5, 0.5)
        return fixed_b_dm((norm.cdf(0.3 * ar1(r, N)) - y) ** 2, (0.5 - y) ** 2, 5)["p_better"]

    assert rejection_rate(p, 400, seed=12) <= 0.05
