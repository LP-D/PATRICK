"""I20 (200 idées, 2026-12-11) : sélection par knockoffs (FDR)."""
from __future__ import annotations

import numpy as np

from patrick.selection import registry
from patrick.selection.knockoff_select import gaussian_knockoffs, knockoff_threshold


def test_knockoffs_keep_the_correlation_structure_without_the_link():
    rng = np.random.default_rng(0)
    base = rng.normal(size=(4000, 1))
    X = np.hstack([base + 0.5 * rng.normal(size=(4000, 1)) for _ in range(3)])
    X = (X - X.mean(0)) / X.std(0)
    k = gaussian_knockoffs(X, rng)
    assert np.allclose(np.corrcoef(k, rowvar=False), np.corrcoef(X, rowvar=False), atol=0.08)


def test_threshold_and_selection_find_the_real_signals():
    w = np.array([3.0, 2.5, 2.0, 0.1, -0.1, 0.05, -0.05, 0.0])
    assert knockoff_threshold(w, q=0.5) <= 2.0 and knockoff_threshold(np.array([-1.0, 1.0]), q=0.1) == float("inf")
    rng = np.random.default_rng(1)
    X = rng.normal(size=(2000, 12))
    latent = 1.5 * X[:, 0] - 1.2 * X[:, 3] + rng.normal(size=2000)
    y = np.digitize(latent, [-1.0, 0.0, 1.0])
    picked = registry.select_features("knockoff", X, y, top_n=2, prefilter=12, seed=0)
    assert set(picked) == {0, 3}
