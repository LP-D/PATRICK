"""ADR 0035 : porte « cours figés » adaptative des runs neufs (`quality.check_frozen_prices_adaptive`).

La règle fixe (4 clôtures identiques) écartait des séries saines : un taux proche de zéro qui cote souvent inchangé (^IRX en
2021), ou une série avec un seul accroc Yahoo de quelques jours en 10 ans (HYG, ^SKEW, ^VXN). La porte adaptative juge une suite
sur la part de séances inchangées autour d'elle, et n'écarte que les gels longs, finaux ou accumulés.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.data import quality

N = 2520                                                      # 10 ans de séances
IDX = pd.bdate_range("2016-12-01", periods=N)


def _clean(seed: int, n: int = N) -> np.ndarray:
    """Cours propre, arrondi au centime (cf. la mesure qui a fixé DEFAULT_MAX_FROZEN_RUN)."""
    rng = np.random.default_rng(seed)
    t = rng.standard_t(df=5, size=n) / np.sqrt(5 / 3) * 0.015
    return np.round(100 * np.cumprod(1 + t), 2)


def _freeze(vals: np.ndarray, at: int, k: int) -> np.ndarray:
    out = vals.copy()
    out[at:at + k] = out[at]
    return out


def _series(vals: np.ndarray, name: str = "S") -> pd.Series:
    return pd.Series(vals, index=IDX[:len(vals)], name=name)


def _near_zero_rate(seed: int) -> np.ndarray:
    """Taux à 13 semaines en 2021 : quelques centièmes, souvent inchangé d'une séance à l'autre (~30 % des séances)."""
    rng = np.random.default_rng(seed)
    steps = rng.choice([-0.01, 0.0, 0.01], p=[0.35, 0.30, 0.35], size=N)
    level = np.empty(N)
    x = 0.05
    for i, step in enumerate(steps):
        x = x + step if 0.01 <= x + step <= 0.10 else x - step          # bornes réfléchissantes : pas de plancher collant
        level[i] = x
    return np.round(level, 2)


def test_clean_series_never_fire():
    fires = [seed for seed in range(60) if quality.check_frozen_prices_adaptive(_series(_clean(2000 + seed))) is not None]
    assert fires == []


def test_a_short_isolated_glitch_is_tolerated_where_the_fixed_rule_excluded_the_series():
    for k in (4, 5, 7):                                        # HYG 4, ^SKEW 5, ^VXN 7 clôtures sur le cache réel
        s = _series(_freeze(_clean(1), 1200, k))
        assert quality.check_frozen_prices(s) is not None
        assert quality.check_frozen_prices_adaptive(s) is None


def test_a_long_freeze_is_excluded():
    issue = quality.check_frozen_prices_adaptive(_series(_freeze(_clean(2), 1200, 10)))
    assert issue is not None and issue.reason == "prix_figes" and "10 consecutive" in issue.detail


def test_a_series_ending_on_identical_closes_is_excluded():
    vals = _clean(3)
    vals[-4:] = vals[-5]                                       # 5 dernières clôtures identiques : cotation arrêtée, encore publiée
    issue = quality.check_frozen_prices_adaptive(_series(vals))
    assert issue is not None and "ends on 5" in issue.detail


def test_accumulated_glitches_are_excluded():
    vals = _clean(4)
    for at in range(100, 2500, 300):                           # 8 accrocs de 5 séances = 40 clôtures figées > 1 % de 2 520
        vals = _freeze(vals, at, 5)
    issue = quality.check_frozen_prices_adaptive(_series(vals))
    assert issue is not None and "in total" in issue.detail


def test_a_rate_near_zero_that_often_closes_unchanged_is_kept():
    vals = _freeze(_near_zero_rate(5), 1200, 7)                # ^IRX : 7 clôtures à 0,05 en octobre 2021
    s = _series(vals)
    assert quality.check_frozen_prices(s) is not None
    assert quality.check_frozen_prices_adaptive(s) is None


def test_a_long_run_is_excluded_even_on_an_illiquid_series():
    # trois semaines sans prix nouveau valent un trou de cotation de même durée, quelle que soit la liquidité (HRC=F : 14 en 2017)
    s = _series(_freeze(_near_zero_rate(5), 1200, 10))
    issue = quality.check_frozen_prices_adaptive(s)
    assert issue is not None and "10 consecutive" in issue.detail


def test_a_freeze_at_the_very_start_is_judged_on_the_sessions_after_it():
    assert quality.check_frozen_prices_adaptive(_series(_freeze(_clean(6), 0, 5))) is None
    assert quality.check_frozen_prices_adaptive(_series(_freeze(_clean(6), 0, 10))) is not None


def test_a_series_with_no_neighbourhood_stays_frozen():
    # plancher de p0 : sans séance autour pour mesurer le hasard, une suite reste un gel (comme avec la règle fixe)
    assert quality.check_frozen_prices_adaptive(_series(np.full(6, 42.0))) is not None
    assert quality.check_frozen_prices_adaptive(_series(np.full(3, 42.0))) is None      # moins de `max_run` valeurs : rien à juger


def test_missing_values_are_skipped_like_the_fixed_rule():
    vals = _clean(7).astype(float)
    vals[1500:1503] = np.nan                                   # un trou ne casse ni ne crée une suite
    s = _series(vals)
    assert quality.check_frozen_prices_adaptive(s) is None


def test_it_only_relaxes_the_fixed_rule():
    rng = np.random.default_rng(8)
    for seed in range(40):
        vals = _clean(100 + seed)
        for _ in range(rng.integers(0, 6)):
            vals = _freeze(vals, int(rng.integers(0, N - 15)), int(rng.integers(2, 14)))
        s = _series(vals)
        if quality.check_frozen_prices_adaptive(s) is not None:
            assert quality.check_frozen_prices(s) is not None
