"""Test de résistance inverse (`analysis/risk_scenarios.py`) : le choc trouvé est le plus proche, sa probabilité est la bonne."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest
from scipy import stats

from patrick.analysis import risk_scenarios as s

COV = pd.DataFrame([[4.0, 1.2, 0.6], [1.2, 1.0, 0.1], [0.6, 0.1, 2.0]], index=list("abc"), columns=list("abc")) * 1e-4


def test_reverse_stress_reaches_the_loss_with_the_smallest_shock():
    w = {"a": 0.5, "b": 0.3, "c": 0.2}
    out = s.reverse_stress(COV, w, 0.20)
    x = np.array([next(r["move"] for r in out["rows"] if r["symbol"] == k) for k in "abc"])
    wv, inv = np.array(list(w.values())), np.linalg.inv(COV.to_numpy())
    assert wv @ x == pytest.approx(-0.20) and math.sqrt(x @ inv @ x) == pytest.approx(out["distance"])
    rng = np.random.default_rng(4)
    for y in rng.normal(size=(500, 3)):
        y = y * (-0.20 / (wv @ y))
        assert y @ inv @ y >= x @ inv @ x - 1e-9


def test_reverse_stress_probability_matches_known_tails():
    one = pd.DataFrame([[1e-4]], index=["a"], columns=["a"])
    assert s.reverse_stress(one, {"a": 1.0}, 0.02)["probability"] == pytest.approx(stats.norm.sf(2))
    fat = s.reverse_stress(one, {"a": 1.0}, 0.05, dof=4)["probability"]
    draws = np.random.default_rng(5).standard_t(4, 2_000_000) / math.sqrt(2) * 0.01
    assert fat == pytest.approx(np.mean(draws < -0.05), rel=0.05) and fat > 1000 * s.reverse_stress(one, {"a": 1.0}, 0.05)["probability"]
    with pytest.raises(ValueError, match="sans risque"):
        s.reverse_stress(one, {"a": 0.0}, 0.2)
    assert s.reverse_stress(one, {"a": 0.1}, 0.2)["impossible"]
