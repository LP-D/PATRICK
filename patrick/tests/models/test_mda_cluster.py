"""I19 (200 idées, 2026-12-11) : sélection par importance de permutation de groupes de variables corrélées."""
from __future__ import annotations

import numpy as np

from patrick.selection import registry
from patrick.selection.mda_cluster import cluster_labels


def _data(n=1200, seed=0):
    rng = np.random.default_rng(seed)
    strong, weak = rng.normal(size=n), rng.normal(size=n)
    copies = np.column_stack([strong + 0.15 * rng.normal(size=n) for _ in range(6)])        # 6 copies du même signal
    noise = rng.normal(size=(n, 8))
    X = np.column_stack([copies, weak + 0.1 * rng.normal(size=n), noise])
    latent = 1.2 * strong + 0.8 * weak + rng.normal(scale=0.8, size=n)
    y = np.digitize(latent, [-1.0, 0.0, 1.0])
    return X, y


def test_correlated_copies_fall_in_one_cluster():
    X, _ = _data()
    labels = cluster_labels(X)
    assert len(set(labels[:6])) == 1 and labels[6] != labels[0]


def test_the_selection_covers_both_signals_instead_of_copies_of_one():
    X, y = _data()
    picked = registry.select_features("mda_cluster", X, y, top_n=2, prefilter=15, seed=1)
    assert len(picked) == 2 and 6 in picked and any(i < 6 for i in picked)
    assert picked == registry.select_features("mda_cluster", X, y, top_n=2, prefilter=15, seed=1)      # déterministe
