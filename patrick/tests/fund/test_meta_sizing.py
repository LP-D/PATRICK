"""I41 (200 idées, 2026-12-11) : la probabilité du méta-modèle fixe la taille des positions du simulateur."""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.simulate import engine


def test_bet_size_is_zero_at_one_half_grows_with_the_probability_and_waits_for_the_meta_model():
    size = engine.meta_bet_size(np.array([np.nan, 0.3, 0.5, 0.6, 0.9]))
    assert size[0] == 0 and size[1] == 0 and size[2] == 0
    assert 0 < size[3] < size[4] <= 1


def test_positions_shrink_where_the_primary_model_is_usually_wrong():
    rng = np.random.default_rng(0)
    n = 600
    conf = rng.uniform(0.3, 0.9, n)
    right = rng.uniform(size=n) < conf                       # le modèle principal a raison d'autant plus qu'il est confiant
    y_pred = np.where(rng.uniform(size=n) < 0.5, 3, 0)
    y_true = np.where(right, y_pred, 3 - y_pred)
    p_up = np.where(y_pred == 3, 0.5 + conf / 2, 0.5 - conf / 2)
    df = pd.DataFrame({"y_pred": y_pred, "y_true": y_true, "y_proba": conf, "p_up": p_up})
    pos, info = engine._meta_sized(np.ones(n), df, horizon=1)
    assert info["n_sized"] > 400 and np.all(pos[:100] == 0)
    late = slice(200, None)
    assert pos[late][conf[late] > 0.75].mean() > pos[late][conf[late] < 0.45].mean()
