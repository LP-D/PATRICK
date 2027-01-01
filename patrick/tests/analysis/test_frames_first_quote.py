"""Analyse d'un run : avant sa première cotation, une série n'a ni niveau ni rendement (`analysis/frames.forward_and_daily`)."""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.analysis.frames import forward_and_daily

DAYS = pd.bdate_range("2026-01-05", periods=7)
LEVELS = pd.Series([np.nan, np.nan, np.nan, 100.0, 110.0, np.nan, 121.0], index=DAYS)


def test_no_return_is_invented_before_the_first_quote():
    level, fwd, daily, is_alpha = forward_and_daily(LEVELS, None, {}, 1)
    assert not is_alpha and level.index[0] == DAYS[3]                     # comme l'ingestion, qui coupe l'historique à la première cotation
    assert level.tolist() == [100.0, 110.0, 110.0, 121.0]                 # un trou intérieur garde le dernier cours connu
    np.testing.assert_allclose(fwd, [0.1, 0.0, 0.1, np.nan])
    np.testing.assert_allclose(daily, [np.nan, 0.1, 0.0, 0.1])


def test_returns_are_those_the_pipeline_labels():
    from patrick.features.target import METHOD_1, build_target
    rng = np.random.default_rng(0)
    s = pd.Series(100 * np.exp(np.cumsum(rng.normal(0, 0.01, 400))), index=pd.bdate_range("2024-01-01", periods=400))
    s.iloc[:90] = np.nan
    _, fwd, _, _ = forward_and_daily(s, None, {}, 5)
    target, _, _ = build_target(s, 5, 300, 0.0, spec=METHOD_1)
    pd.testing.assert_series_equal(fwd.dropna(), target.attrs["ret"], check_names=False, check_freq=False)


def test_a_series_without_any_quote_gives_nothing():
    level, fwd, daily, _ = forward_and_daily(LEVELS * np.nan, None, {}, 1)
    assert len(level) == len(fwd) == len(daily) == 0
