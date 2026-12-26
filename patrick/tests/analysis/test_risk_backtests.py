"""Backtests de VaR et d'ES (`analysis/risk_backtests.py`) : taille sous l'hypothèse nulle, puissance contre des défauts connus."""
from __future__ import annotations

import numpy as np
import pytest
from scipy import stats
from test_risk_measures import _garch

from patrick.analysis import risk_backtests as b
from patrick.analysis import risk_measures as rm

Q95, E95 = 1.6448536, 2.0627128


# ------------------------------------------------------------------------------------------------------------------ RM5
def test_the_joint_score_is_lowest_at_the_true_var_and_es():
    r = np.random.default_rng(0).normal(size=400_000)

    def score(v, e):
        return b.fz_loss(r, np.full(len(r), v), np.full(len(r), e), 0.95).mean()
    best = score(Q95, E95)
    assert best == pytest.approx(np.log(E95), abs=0.01)                                  # valeur exacte au minimum : ln(ES)
    assert all(best < score(v, e) for v, e in ((1.4, E95), (1.9, E95), (Q95, 1.8), (Q95, 2.4), (1.5, 1.9)))


def test_the_score_gap_does_not_depend_on_the_unit_and_refuses_a_null_es():
    r = np.random.default_rng(1).normal(size=2000)
    v, e, one = np.full(2000, Q95), np.full(2000, E95), np.ones(2000)
    gap = b.compare_fz(r, (v, e), (1.3 * one, 1.6 * one), 0.95)
    pct = b.compare_fz(100 * r, (100 * v, 100 * e), (130 * one, 160 * one), 0.95)
    assert gap["gap"] == pytest.approx(pct["gap"]) and gap["p"] == pytest.approx(pct["p"], abs=1e-3)
    assert np.isnan(b.fz_loss(r, 0 * v, 0 * e, 0.95)).all()
    assert b.compare_fz(r, (v, 0 * e), (v, e), 0.95)["reason"] == "es_not_positive"


def test_the_comparison_has_its_size_and_sees_a_better_model():
    rng, p = np.random.default_rng(2), []
    for _ in range(400):                                                                 # deux modèles également faux, bruits indépendants
        r = rng.normal(size=1000)
        k1, k2 = np.exp(rng.normal(0, 0.15, (2, 1000)))
        p.append(b.compare_fz(r, (Q95 * k1, E95 * k1), (Q95 * k2, E95 * k2), 0.95)["p"])
    assert 0.025 < np.mean(np.array(p) < 0.05) < 0.08
    r, s = _garch(4000, 3)
    out = b.compare_fz(r, (Q95 * s, E95 * s), (np.full(4000, Q95 * r.std()), np.full(4000, E95 * r.std())), 0.95)
    assert out["gap"] < 0 and out["p"] < 0.01
    short = b.compare_fz(r[:200], (s[:200], s[:200]), (s[:200], s[:200]), 0.99)
    assert short == {"available": False, "reason": "too_few_days", "n": 200, "needed": 250}


# ------------------------------------------------------------------------------------------------------------------ RM6
@pytest.mark.parametrize(("level", "n"), [(0.95, 500), (0.99, 1000)])
def test_dynamic_quantile_simulated_p_value_has_its_size(level, n):
    rng = np.random.default_rng(4)
    q = stats.norm.ppf(level)
    p = [b.dynamic_quantile(rng.normal(size=n) * s, q * s, level, n_sim=200)["p"] for s in np.exp(rng.normal(0, 0.3, (300, n)))]
    assert 0.02 < np.mean(np.array(p) < 0.05) < 0.085


def test_the_chi_square_version_over_rejects_when_breaches_are_rare():
    """C'est pourquoi `p` est simulée : à 99 % sur 1 000 jours, le khi-deux rejette nettement plus de 5 % des bons modèles."""
    rng, v = np.random.default_rng(5), np.full(1000, stats.norm.ppf(0.99))
    asym = [b.dynamic_quantile(rng.normal(size=1000), v, 0.99, n_sim=100)["p_asymptotic"] for _ in range(400)]
    assert np.mean(np.array(asym) < 0.05) > 0.08


def test_dynamic_quantile_sees_clusters_that_frequency_misses():
    from patrick.econometrics.forecast_eval import kupiec_pof
    r, _ = _garch(2000, 6, a=0.15, b=0.83)
    var = np.full(2000, -np.quantile(r, 0.05))                                           # bonne fréquence par construction, volatilité ignorée
    assert kupiec_pof(r < -var, 0.05)["pvalue"] > 0.5 and b.dynamic_quantile(r, var, 0.95)["p"] < 0.01
    assert b.dynamic_quantile(r[:150], var[:150], 0.99)["needed"] == 254


# ------------------------------------------------------------------------------------------------------------------ RM7
def test_multi_quantile_has_its_size_and_sees_a_tail_too_thin():
    levels = b.tail_levels()
    assert levels == pytest.approx([0.975, 0.98125, 0.9875, 0.99375])
    rng, n = np.random.default_rng(7), 1000
    var = {lv: np.full(n, stats.norm.ppf(lv)) for lv in levels}
    size = np.mean([b.multi_quantile(rng.normal(size=n), var)["p"] < 0.05 for _ in range(1500)])
    power = np.mean([b.multi_quantile(rng.standard_t(3, n) / np.sqrt(3), var)["p"] < 0.05 for _ in range(200)])
    assert 0.03 < size < 0.075 and power > 0.45
    out = b.multi_quantile(rng.normal(size=n), var)
    assert sum(out["observed"]) == n and out["expected"] == pytest.approx([975, 6.25, 6.25, 6.25, 6.25])


def test_multi_quantile_refuses_crossing_levels_and_short_histories():
    r = np.random.default_rng(8).normal(size=100)
    with pytest.raises(ValueError, match="plus petite"):
        b.multi_quantile(r, {0.95: np.full(100, 2.0), 0.99: np.full(100, 1.0)})
    assert b.multi_quantile(r, {lv: np.full(100, stats.norm.ppf(lv)) for lv in b.tail_levels()})["reason"] == "too_few_days"


# ----------------------------------------------------------------------------------------------------------------- RM25
def test_the_range_keeps_sound_models_and_drops_a_wrong_one():
    r, s = _garch(2500, 9)
    sig = np.append(s, s[-1])
    q = -rm.loss_quantile(r / s, 0.95)
    fc = {"vraie": {"var": q * sig}, "voisine": {"var": 1.03 * q * sig}, "moitié": {"var": 0.5 * q * sig}, "fixe": {"var": np.full(2501, 0.1)}}
    out = b.model_range(r, fc, 0.95)
    kept = {m["model"] for m in out["models"] if m["kept"]}
    assert kept == {"vraie", "voisine"} and out["high"] / out["low"] == pytest.approx(1.03) and out["spread"] == pytest.approx(0.03)
    none = b.model_range(r, {"moitié": fc["moitié"]}, 0.95)
    assert not none["available"] and none["reason"] == "all_rejected"
    assert b.model_range(r[:50], {"a": {"var": q * sig[:51]}}, 0.95)["reason"] == "too_few_days"
