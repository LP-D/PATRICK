"""QT50 : indice de queue. Taux de couverture mesurés le 24/12/2026, 100 tirages par cas, bootstrap de 100 tirages (annoncé : 95 %) :

| loi (indice vrai)     | n     | corrigé | Hill classique | médiane corrigée | médiane Hill |
|-----------------------|-------|---------|----------------|------------------|--------------|
| Student 3             | 1 000 | 79 %    | 56 %           | 2,9              | 2,5          |
| Student 3             | 2 500 | 91 %    | 36 %           | 2,9              | 2,4          |
| Student 4             | 1 000 | 93 %    | 34 %           | 3,8              | 3,0          |
| Student 4             | 2 500 | 91 %    | 18 %           | 3,7              | 2,9          |
| Student 6             | 1 000 | 92 %    | 11 %           | 5,2              | 3,5          |
| Student 6             | 2 500 | 83 %    | 10 %           | 4,8              | 3,7          |
| GARCH normal (5,58)   | 1 000 | 92 %    | 36 %           | 6,2              | 4,0          |
| GARCH normal (5,58)   | 2 500 | 86 %    | 24 %           | 5,6              | 3,7          |
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.econometrics.sample_size import SeriesTooShort
from patrick.exploration import tails as T


def _t(nu, n, seed):
    return pd.Series(np.random.default_rng(seed).standard_t(nu, n))


def test_hill_is_exact_on_a_pareto_sample():
    x = np.sort(np.random.default_rng(0).uniform(size=200_000) ** (-1 / 3))[::-1]
    assert T.hill(x, 5000) == pytest.approx(3, abs=0.12)
    assert T.corrected_alpha(x) == pytest.approx(3, abs=0.15)
    k, alpha, dist = T.choose_threshold(np.sort(np.random.default_rng(1).uniform(size=4000) ** (-1 / 3))[::-1])
    assert alpha == pytest.approx(3, abs=0.6) and dist < 0.1 and T.MIN_K <= k <= 600


def test_the_threshold_stops_where_the_power_law_stops():
    """Queue de Pareto sur les 100 plus grandes valeurs, loi uniforme en dessous : le seuil ne doit pas mordre loin dans l'uniforme."""
    rng = np.random.default_rng(1)
    x = np.sort(np.r_[2 * rng.uniform(size=100) ** (-1 / 3), rng.uniform(0, 2, 1900)])[::-1]
    k, alpha, _ = T.choose_threshold(x)
    assert k <= 130 and alpha == pytest.approx(3, abs=0.9)


def test_the_correction_removes_most_of_the_bias():
    rows = [T.tail_index(_t(6, 2000, s), "both", reps=20) for s in range(30)]
    corrected, raw = np.median([r["alpha"] for r in rows]), np.median([r["hill"] for r in rows])
    assert abs(corrected - 6) < abs(raw - 6) / 1.5


def test_the_interval_covers_far_better_than_the_classic_one():
    rows = [T.tail_index(_t(4, 1500, 200 + s), reps=80, seed=s) for s in range(40)]
    ours = np.mean([r["low"] <= 4 and (r["unbounded"] or r["high"] >= 4) for r in rows])
    classic = np.mean([r["classic_low"] <= 4 <= r["classic_high"] for r in rows])
    assert ours >= 0.75 and ours > classic + 0.2


def test_the_sides_are_read_separately_and_scale_does_not_matter():
    rng = np.random.default_rng(3)
    x = pd.Series(np.where(rng.uniform(size=5000) < 0.5, -np.abs(rng.standard_t(2, 5000)), np.abs(rng.standard_normal(5000))))
    low, up = T.tail_index(x, "lower", reps=60), T.tail_index(x, "upper", reps=60)
    assert low["verdict"] == "heavy" and up["verdict"] != "heavy" and low["alpha"] < (up["alpha"] or 99)
    assert T.tail_index(x * 100, "lower", reps=60)["alpha"] == pytest.approx(low["alpha"])


def test_the_table_keeps_an_asset_that_cannot_be_measured():
    table = T.tail_table(pd.DataFrame({"A": _t(4, 600, 1), "B": np.tile([0.0, 0.01], 300)}), reps=30)
    assert [(r["symbol"], r["side"]) for r in table["rows"]] == [("A", "lower"), ("A", "upper"), ("B", "lower"), ("B", "upper")]
    assert "error" not in table["rows"][0] and "valeurs différentes" in table["rows"][2]["error"]


def test_unusable_input_is_refused():
    with pytest.raises(SeriesTooShort):
        T.tail_index(_t(4, 100, 0))
    with pytest.raises(ValueError, match="queue inconnue"):
        T.tail_index(_t(4, 500, 0), "left")
