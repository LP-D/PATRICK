"""A34 : bornes de classe paramétrables et mesure de sensibilité de l'étiquette (mêmes lignes évaluées pour chaque réglage)."""
from __future__ import annotations

from dataclasses import replace

import numpy as np
import pandas as pd

from patrick.features.target import METHOD_2, build_target
from patrick.research import target_sensitivity as T


def _series(n=1200, seed=0):
    rng = np.random.default_rng(seed)
    return pd.Series(100 * np.exp(np.cumsum(rng.normal(0, 0.01, n))), index=pd.bdate_range("2015-01-01", periods=n))


def test_wider_class_quantiles_give_fewer_strong_labels():
    s = _series()
    base, _, _ = build_target(s, 5, 800, spec=replace(METHOD_2, sign_first=True))
    wide, _, _ = build_target(s, 5, 800, spec=replace(METHOD_2, sign_first=True, class_quantiles=(0.20, 0.80)))
    assert wide.isin([0, 3]).mean() < base.isin([0, 3]).mean()
    assert ((wide >= 2) == (base >= 2)).all()            # la direction (signe) ne dépend pas des bornes


def test_default_quantiles_are_unchanged():
    assert METHOD_2.class_quantiles == (0.25, 0.75)


def test_sensitivity_scores_every_setting_on_the_same_rows():
    res = T.sensitivity(_series(), 5)
    assert set(res) == set(T.SETTINGS)
    assert len({r["n"] for r in res.values()}) == 1
    assert all("d_auc" in r for name, r in res.items() if name != "base")


def test_sensitivity_refuses_a_short_history():
    assert T.sensitivity(_series(n=300), 5) is None
