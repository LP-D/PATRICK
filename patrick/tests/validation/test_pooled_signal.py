"""Test sans biais de fenêtre courte et signal regroupé par paire cible-horizon (`validation/pooled_signal.py`, ADR 0060)."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.validation import pooled_signal as ps


def _dates(n):
    return pd.bdate_range("2025-01-01", periods=n)


def _mean_reversion_world(rng, h, k=60, n=310):
    """Marche aléatoire et écart à sa moyenne de `k` séances : aucun pouvoir prédictif, mais un score lié au niveau du cours."""
    walk = pd.Series(rng.standard_t(5, size=n + h + k).cumsum())
    p = walk.to_numpy()
    y = (p[k + h:k + h + n] > p[k:k + n]).astype(int)
    return y, -(walk - walk.rolling(k).mean()).to_numpy()[k:k + n]


def _full_auc(y, s):
    r = pd.Series(s).rank().to_numpy()
    n1 = y.sum()
    return (r[y == 1].sum() - n1 * (n1 + 1) / 2) / (n1 * (len(y) - n1))


@pytest.mark.parametrize("h", [1, 5, 20])
def test_a_price_level_score_without_skill_is_not_a_signal(h):
    """Le défaut corrigé le 25/12/2026 : ce score sans valeur a une AUC ordinaire nettement au-dessus de 0,5, et l'ancien test par décalage
    circulaire y voyait un signal dans 15 à 19 % des cas au lieu de 5 %."""
    rng = np.random.default_rng(h)
    rows = []
    for _ in range(300):
        y, s = _mean_reversion_world(rng, h)
        if 0 < y.mean() < 1:
            res = ps.causal_test(y, s, h)
            rows.append((_full_auc(y, s), res["auc"], res["p_value"]))
    plain, causal, p = np.array(rows).T
    assert plain.mean() > 0.51 and abs(causal.mean() - 0.5) < 0.012
    assert (p <= 0.05).mean() <= 0.09 and (p <= 0.01).mean() <= 0.03


def test_several_runs_of_the_same_idea_do_not_create_a_signal():
    """Le regroupement lui-même ne doit pas lire l'avenir : chaque run est classé parmi ses scores passés avant la moyenne."""
    rng = np.random.default_rng(11)
    idx, p = _dates(310), []
    for _ in range(150):
        y, s = _mean_reversion_world(rng, 5)
        frames = [pd.Series(s + rng.normal(scale=0.3 * s.std(), size=310), index=idx) for _ in range(4)]
        p.append(ps.test_pair(frames, pd.Series(y, index=idx), 5)["p_value"])
    assert (np.array(p) <= 0.05).mean() <= 0.10


def test_a_flat_score_in_a_rising_market_is_not_a_signal():
    """Le marché monte plus souvent qu'avant et le score ne fait que monter : aucun pari, donc aucune preuve."""
    rng = np.random.default_rng(3)
    p = [ps.causal_test(rng.random(300) < 0.58, np.arange(300.0), 1, base_rate=0.52)["p_value"] for _ in range(200)]
    assert (np.array(p) <= 0.05).mean() <= 0.05


def test_a_real_signal_is_detected():
    rng = np.random.default_rng(1)
    y = rng.integers(0, 2, 300)
    strong = ps.causal_test(y, y + rng.normal(scale=1.2, size=300), horizon=1)
    assert strong["p_value"] < 0.001 and 0.65 < strong["auc"] < 0.80             # AUC ordinaire ~ 0,72
    weak = [ps.causal_test(y, 0.45 * y + rng.normal(size=300), 1)["p_value"] <= 0.05 for _ in range(100)]
    assert np.mean(weak) > 0.6


def test_the_result_does_not_depend_on_later_scores():
    """Changer les scores de la fin ne change pas le rang des dates d'avant."""
    s = np.random.default_rng(5).normal(size=200)
    changed = s.copy()
    changed[150:] += 50
    assert np.array_equal(ps.past_rank(s)[:150], ps.past_rank(changed)[:150], equal_nan=True)


def test_too_short_or_single_direction_series_give_no_measure():
    assert np.isnan(ps.causal_test(np.zeros(200, int), np.arange(200.0), 1)["p_value"])
    assert np.isnan(ps.causal_test([0, 1] * 20, np.arange(40.0), 1)["p_value"])
    few_blocks = ps.causal_test([0, 1] * 130, np.arange(260.0), 252)
    assert np.isnan(few_blocks["auc"]) and np.isnan(few_blocks["p_value"]) and few_blocks["n"] == 260
    assert np.isnan(ps.causal_test([0, 1] * 100, np.ones(200), 1)["p_value"])      # score constant : aucun pari


def test_pooling_runs_improves_a_weak_common_signal():
    rng = np.random.default_rng(4)
    n = 320
    idx = _dates(n)
    y = pd.Series(rng.integers(0, 2, n), index=idx)
    frames = [pd.Series(0.3 * y.to_numpy() + rng.normal(size=n), index=idx) for _ in range(6)]
    out = ps.test_pair(frames, y, horizon=1)
    assert out["n_runs"] == 6 and out["n_dates"] == n - ps.BURN_IN
    assert out["auc"] > out["auc_run_mean"] + 0.015                  # la moyenne de 6 modèles bruités vaut mieux qu'un seul
    assert 0.5 < out["auc_run_mean"] < 0.65
    single = ps.test_pair(frames[:1], y, horizon=1)
    assert single["auc"] == single["auc_run_mean"] and single["n_dates"] == n


def test_pool_scores_needs_enough_runs_covering_a_date():
    idx = _dates(100)
    a = pd.Series(np.linspace(0, 1, 100), index=idx)
    b = pd.Series(np.linspace(1, 0, 60), index=idx[:60])
    c = pd.Series(np.linspace(0, 1, 60), index=idx[:60])
    pooled = ps.pool_scores([a, b, c], min_coverage=0.9)
    assert len(pooled) == 60 - ps.BURN_IN                           # 3 runs sur 3 seulement avant la 61e date
    assert len(ps.pool_scores([a, b, c], min_coverage=0.3)) == 100 - ps.BURN_IN


def test_benjamini_hochberg_adjustment_flags_only_what_survives():
    results = {f"x{i}": {"p_value": 0.9} for i in range(30)}
    results["strong"] = {"p_value": 0.0005}
    results["nan"] = {"p_value": float("nan")}
    out = ps.adjust(results, alpha=0.10)
    assert out["strong"]["significant"] is True and out["strong"]["q_value"] is not None
    assert not any(out[f"x{i}"]["significant"] for i in range(30))
    assert out["nan"]["significant"] is False and out["nan"]["q_value"] is None
