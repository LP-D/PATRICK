"""Lot J, groupes 3 et 4 : volatilité, décalage temporel, rétrécissement, décalage du réel, e-valeurs, découvertes en ligne.
Chaque test est jugé sous H0 (monde sans avantage, étiquettes qui se recouvrent) et sur un cas où l'effet existe."""
from __future__ import annotations

import numpy as np
import pytest
from judge_support import HORIZONS, ar1, rejection_rate, world
from scipy.stats import norm

from patrick.analysis.sec_tests import MIN_SHIFT_BLOCKS
from patrick.tracking.class_overview import shrink_auc
from patrick.tracking.live_edge import holdout_shift
from patrick.tracking.live_record import E_ALARM, e_process
from patrick.validation.fdr import lord_plus_plus
from patrick.validation.giacomini_white import volatility_predictability
from patrick.validation.pooled_signal import shift_test

CUTS = (-0.43, 0.43)                                    # terciles d'une loi normale


def equal_skill(rng, h, n=260):
    """Deux probabilités aussi loin de la vraie (0,5) l'une que l'autre : l'écart de Brier est nul en moyenne à chaque date."""
    y = world(rng, n=n, h=h, b1=0.0, mu=0.0)["y"]
    delta = 0.15 * ar1(rng, n)
    return y, np.clip(0.5 + delta, 0.02, 0.98), np.clip(0.5 - delta, 0.02, 0.98)


def vol_pvalue(rng, h, effect=0.0):
    y, p, ref = equal_skill(rng, h)
    vol = ar1(rng, 260)
    if effect:                                          # juste 50 % + effect du temps quand la volatilité est haute, 50 % - effect quand elle est basse
        right = rng.random(260) < 0.5 + effect * np.where(vol > CUTS[1], 1, np.where(vol < CUTS[0], -1, 0))
        p = 0.5 + 0.15 * np.where(right, 1, -1) * (2 * y - 1)
        ref = np.full(260, 0.5)
    return volatility_predictability((p - y) ** 2, (ref - y) ** 2, vol, CUTS, h)["p_value"]


def shift_pvalue(rng, h, b1=0.0):
    w = world(rng, h=h, b1=b1)
    return shift_test(w["y"], w["p1"] if b1 else ar1(rng, 260), h, n_shift=300)["p_value"]


def lord_world(rng, m=600, share=0.0, rho=0.5, block=20):
    """`m` duels ; ceux d'un même bloc partagent les dates (corrélation `rho`). Rend (part de fausses découvertes, découvertes vraies)."""
    common = np.repeat(rng.normal(size=m // block), block)
    real = rng.random(m) < share
    z = np.sqrt(rho) * common + np.sqrt(1 - rho) * rng.normal(size=m) + 3.5 * real
    found = np.array([r["discovery"] for r in lord_plus_plus(list(norm.sf(z)), 0.10)])
    return (found & ~real).sum() / max(1, found.sum()), (found & real).sum() / max(1, real.sum())


def e_path(rng, h, n=250, b1=0.0):
    if not b1:
        y, p, ref = equal_skill(rng, h, n)
        return e_process(p, ref, y, h), y, p
    w = world(rng, n=n, h=h, b1=b1)
    return e_process(w["p1"], np.full(n, 0.54), w["y"], h), w["y"], w["p1"]


def shift_coverage(rng, h, days=90, assets=8, true=-0.03):
    """Précision du réel = 0,53 + `true`, mais les actifs d'un même jour partagent leur sort et les jours se recouvrent."""
    eps = rng.normal(size=days + h)
    c = np.concatenate([[0.0], np.cumsum(eps)])
    common = (c[h:h + days] - c[:days]) / np.sqrt(h)
    sizes = np.where(np.arange(days) % 5 == 4, 1, assets)                # un jour sur cinq n'a qu'un signal (week-end des cryptos)
    hits = np.sqrt(0.5) * common[:, None] + np.sqrt(0.5) * rng.normal(size=(days, assets)) < norm.ppf(0.53 + true)
    r = holdout_shift([(str(d), hits[d, a], 0.53) for d in range(days) for a in range(sizes[d])], h)
    return r["lo"] <= true <= r["hi"]


# --------------------------------------------------------------------------------------------------------------- versions courtes
@pytest.mark.parametrize("h", [1, 5])
def test_volatility_test_size_and_power_short(h):
    assert rejection_rate(lambda r: vol_pvalue(r, h), 400, 1) <= 0.09
    assert rejection_rate(lambda r: vol_pvalue(r, h, 0.3), 100, 2) >= (0.8 if h == 1 else 0.3)


def test_volatility_levels_are_reported_even_when_the_test_is_not_measurable():
    y = np.tile([0.0, 1.0], 50)
    r = volatility_predictability((0.5 - y) ** 2, (0.6 - y) ** 2, np.arange(100), (33, 66), h=20)
    assert np.isnan(r["p_value"]) and [x["n"] for x in r["levels"]] == [33, 33, 34]


def test_time_shift_placebo_size_and_power_short():
    assert rejection_rate(lambda r: shift_pvalue(r, 1), 300, 3) <= 0.10
    assert rejection_rate(lambda r: shift_pvalue(r, 1, 0.5), 60, 4) >= 0.7


def test_e_value_ignores_a_model_equal_to_its_reference_and_rises_for_a_good_one():
    assert e_process([0.5] * 10, [0.5] * 10, [1, 0] * 5) == [1.0] * 10
    assert e_process([0.9, 0.1] * 60, [0.5] * 120, [1, 0] * 60)[-1] > E_ALARM
    assert len(e_process([0.6] * 7, [0.5] * 7, [1] * 7, horizon=3)) == 7


def test_e_value_false_alarms_when_looked_at_every_day_short():
    rng = np.random.default_rng(5)
    assert np.mean([max(e_path(rng, 1)[0]) >= E_ALARM for _ in range(200)]) <= 0.05


def test_online_control_spends_its_budget_and_recharges():
    r = lord_plus_plus([0.5] * 50 + [1e-9, 0.5], 0.10)
    assert r[0]["level"] > r[49]["level"] and r[50]["discovery"] and r[51]["level"] > r[49]["level"]
    assert sum(x["level"] for x in lord_plus_plus([1.0] * 5000, 0.10)) <= 0.05
    assert lord_plus_plus([]) == []


def test_shrinkage_pulls_noise_to_the_mean_and_keeps_real_gaps():
    rng = np.random.default_rng(0)
    truth = 0.52 + 0.02 * rng.normal(size=300)
    raw = truth + 0.04 * rng.normal(size=300)
    r = shrink_auc([{"key": i, "auc": a, "se": 0.04} for i, a in enumerate(raw)])
    got = np.array([i["shrunk"] for i in r["items"]])
    assert np.mean((got - truth) ** 2) < 0.4 * np.mean((raw - truth) ** 2)
    assert r["tau"] == pytest.approx(0.02, abs=0.01)
    assert shrink_auc([{"key": 1, "auc": 0.6, "se": 0.04}])["items"][0]["shrunk"] is None


def test_holdout_shift_needs_twelve_independent_days():
    assert holdout_shift([(str(d), 1, 0.5) for d in range(40)], 5)["measurable"] is False
    r = holdout_shift([(str(d), d % 2, 0.6) for d in range(100)], 1)
    assert r["shift"] == pytest.approx(-0.1) and r["lo"] < -0.1 < r["hi"]


def test_a_day_with_two_signals_does_not_weigh_as_much_as_a_day_with_a_hundred():
    rows = [(f"lundi{d}", a < 50, 0.5) for d in range(30) for a in range(100)] + [(f"samedi{d}", 0, 0.5) for d in range(10) for _ in range(2)]
    assert holdout_shift(rows, 1)["shift"] == pytest.approx(-10 / 3020)


# ---------------------------------------------------------------------------------------------------------------- versions longues
@pytest.mark.slow
@pytest.mark.parametrize("h", HORIZONS[:2])
def test_volatility_test_size_long(h):
    assert rejection_rate(lambda r: vol_pvalue(r, h), 3000, 11) <= 0.065


@pytest.mark.slow
@pytest.mark.parametrize("h", HORIZONS)
def test_time_shift_placebo_size_long(h):
    """Fiable partout où la page l'affiche ; à 17 jours (15 blocs) il rejette trop (8,6 %), et la page doit donc le taire."""
    rate = rejection_rate(lambda r: shift_pvalue(r, h), 2000, 12)
    shown = 260 / h >= MIN_SHIFT_BLOCKS
    assert shown == (h != 17)
    assert rate <= 0.07 if shown else rate > 0.07


@pytest.mark.slow
@pytest.mark.parametrize("h", HORIZONS)
def test_e_value_false_alarms_long(h):
    rng = np.random.default_rng(13)
    assert np.mean([max(e_path(rng, h)[0]) >= E_ALARM for _ in range(2000)]) <= 0.05


@pytest.mark.slow
@pytest.mark.parametrize("rho", [0.0, 0.5, 0.9])
def test_online_false_discovery_rate_long(rho):
    rng = np.random.default_rng(14)
    assert np.mean([lord_world(rng, share=0.1, rho=rho)[0] for _ in range(400)]) <= 0.10
    assert np.mean([lord_world(rng, share=0.0, rho=rho)[0] for _ in range(400)]) <= 0.10


@pytest.mark.slow
@pytest.mark.parametrize("h", [1, 5])
def test_holdout_shift_coverage_long(h):
    rng = np.random.default_rng(15)
    assert np.mean([shift_coverage(rng, h) for _ in range(2000)]) >= 0.93


