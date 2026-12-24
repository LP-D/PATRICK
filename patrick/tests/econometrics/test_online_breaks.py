"""QT49 : détection bayésienne de rupture en ligne (Adams et MacKay 2007)."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.econometrics import online_breaks as O
from patrick.econometrics.sample_size import SeriesTooShort

N = 900
INDEX = pd.bdate_range("2015-01-01", periods=N)


def _series(seed, shift=0.0, scale=1.0, at=500):
    z = np.random.default_rng(seed).standard_normal(N)
    z[at:] = z[at:] * scale + shift
    return pd.Series(z, index=INDEX)


def _positions(res):
    return [(INDEX.get_loc(b["detected"]), INDEX.get_loc(b["start"])) for b in res["breaks"]]


def test_the_filter_is_the_exact_recursion_on_a_tiny_example():
    """Comparé à la somme sur toutes les segmentations possibles de 6 points, sans récursion."""
    from itertools import product
    from math import exp, lgamma, log, pi

    y, mean_run, mu0, var0 = np.array([0.1, -0.4, 0.2, 3.0, 2.6, 3.3]), 5.0, 0.0, 1.0

    def evidence(seg):
        n, k0, a0, b0 = len(seg), O.PRIOR_STRENGTH, O.PRIOR_SHAPE, var0 * (O.PRIOR_SHAPE - 1)
        m = float(np.mean(seg))
        bn = b0 + 0.5 * float(np.sum((seg - m) ** 2)) + k0 * n * (m - mu0) ** 2 / (2 * (k0 + n))
        return lgamma(a0 + n / 2) - lgamma(a0) + a0 * log(b0) - (a0 + n / 2) * log(bn) + 0.5 * log(k0 / (k0 + n)) - n / 2 * log(2 * pi)

    weights = dict.fromkeys(range(len(y) + 1), 0.0)
    for cuts in product((0, 1), repeat=len(y)):                    # cuts[t] = 1 : une rupture suit la valeur t
        prior = np.prod([1 / mean_run if c else 1 - 1 / mean_run for c in cuts])
        start, ll = 0, 0.0
        for t, c in enumerate(cuts):
            if c:
                ll += evidence(y[start:t + 1])
                start = t + 1
        if start < len(y):
            ll += evidence(y[start:])
        weights[len(y) - start] += prior * exp(ll)
    total = sum(weights.values())
    best = max(weights, key=weights.get)
    old = O.RECENT
    try:
        O.RECENT = 3
        recent, mode, _ = O.run_length_filter(y, mean_run, mu0, var0)
    finally:
        O.RECENT = old
    assert recent[-1] == pytest.approx(sum(weights[k] for k in range(4)) / total, rel=1e-9)
    assert mode[-1] == best == 3


@pytest.mark.parametrize("change", [{"shift": 1.5}, {"scale": 2.5}])
def test_a_clear_change_is_announced_within_twenty_periods(change):
    for seed in range(4):
        hits = [(d, s) for d, s in _positions(O.online_breaks(_series(seed, **change))) if 500 <= d <= 520]
        assert hits, f"rupture manquée (graine {seed})"
        assert abs(hits[0][1] - 500) <= 10


def test_a_stable_series_raises_few_alerts():
    counts = [len(O.online_breaks(_series(seed))["breaks"]) for seed in range(10)]
    assert np.mean(counts) <= 2


def test_capping_extreme_values_removes_most_alerts_due_to_fat_tails():
    def alerts(scale):
        return sum(len(O.online_breaks(pd.Series(np.random.default_rng(s).standard_t(3, N), index=INDEX), scale=scale)["breaks"]) for s in range(5))
    assert alerts("robust") < alerts("raw")


def test_the_past_does_not_change_when_the_future_does():
    x = _series(1)
    y = x.copy()
    y.iloc[600:] = 50.0
    a, b = O.online_breaks(x), O.online_breaks(y)
    assert a["recent"][:600] == b["recent"][:600]
    assert [k for k in a["breaks"] if k["detected"] < str(INDEX[600].date())] == [k for k in b["breaks"] if k["detected"] < str(INDEX[600].date())]


def test_the_cap_on_run_lengths_barely_changes_the_reading():
    """300 durées suivies au lieu de toutes : la probabilité bouge de moins de 0,02 à 95 % des dates et les annonces restent les mêmes."""
    y = _series(2, shift=1.5).to_numpy()
    full, short = (O.run_length_filter(y, 250.0, 0.0, 1.0, max_run=m)[0] for m in (5000, 300))
    assert np.quantile(np.abs(full - short), 0.95) < 0.02
    assert abs(int(np.argmax(full[500:] >= 0.5)) - int(np.argmax(short[500:] >= 0.5))) <= 1


def test_unusable_input_is_refused():
    with pytest.raises(SeriesTooShort):
        O.online_breaks(_series(0).iloc[:80])
    with pytest.raises(ValueError, match="constantes"):
        O.online_breaks(pd.Series(np.ones(N), index=INDEX))
    with pytest.raises(ValueError, match="entre 20 et 5000"):
        O.online_breaks(_series(0), mean_run=5)
