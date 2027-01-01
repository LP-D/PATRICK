"""`scripts/mesure_auc_sans_signal.py` : les mesures et le placebo, sans lancer le pipeline."""
import importlib.util
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "mesure_auc_sans_signal.py"
spec = importlib.util.spec_from_file_location("mesure_auc_sans_signal", SCRIPT)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def test_auc_perfect_reversed_and_one_direction():
    y = np.array([0, 0, 1, 1])
    assert m.auc(y, np.array([1, 2, 3, 4])) == 1.0
    assert m.auc(y, np.array([4, 3, 2, 1])) == 0.0
    assert np.isnan(m.auc(np.ones(4), np.arange(4)))


def test_flip_keeps_size_of_returns_and_shares_the_sign():
    rng = np.random.default_rng(0)
    idx = pd.bdate_range("2020-01-01", periods=200)
    real = pd.DataFrame(np.exp(np.cumsum(rng.normal(0, 0.01, (200, 2)), axis=0)), index=idx, columns=["A", "B"]).assign(taux=1.5)
    fake = m.flip_signs(real, ["A", "B"], seed=3)
    r0, r1 = np.log(real).diff().iloc[1:], np.log(fake).diff().iloc[1:]
    assert np.allclose(r0[["A", "B"]].abs(), r1[["A", "B"]].abs())
    assert np.allclose(np.sign(r1.A / r0.A), np.sign(r1.B / r0.B))
    assert (fake.taux == 1.5).all()
    assert 0.3 < (np.sign(r1.A / r0.A) > 0).mean() < 0.7


def test_reversion_rule_is_biased_and_anchored_measure_is_not():
    """Marche aléatoire, règle « acheter après une baisse », 20 séances : l'AUC du bloc dépasse 0,5, la version ancrée non."""
    rng = np.random.default_rng(1)
    plain, anchored = [], []
    for _ in range(150):
        x = np.cumsum(rng.standard_normal(300 + 315 + 20))
        t = np.arange(300, 615)
        y, p = x[t + 20] > x[t], x[t - 60] - x[t]
        plain.append(m.auc(y, p))
        anchored.append(m.anchored_auc(y, p))
    assert np.nanmean(plain) > 0.53
    assert abs(np.mean(anchored) - 0.5) < 3.5 * np.std(anchored) / len(anchored) ** 0.5


def test_holdout_is_cut_to_the_pipeline_length():
    g = pd.DataFrame({"ts": pd.bdate_range("2024-01-01", periods=520)})
    assert m.cut_holdout(g, 1).ts.max() < pd.Timestamp("2025-04-01")
    assert len(m.cut_holdout(g, 1)) < len(m.cut_holdout(g, 20)) < len(m.cut_holdout(g, 30))


@pytest.mark.parametrize("argv", [[], ["monde", "x"], ["exporter", "x"]])
def test_usage_when_arguments_are_missing(argv, capsys):
    assert m.main(argv) == 2
    assert "theorie" in capsys.readouterr().out
