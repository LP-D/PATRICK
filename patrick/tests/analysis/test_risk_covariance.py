"""Risque de change et groupes de lignes (`analysis/risk_covariance.py`), sur des données dont la réponse est connue."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.analysis import risk_covariance as c


def _frame(X, names=None):
    return pd.DataFrame(X, columns=list(names) if names else [f"x{j}" for j in range(X.shape[1])], index=pd.bdate_range("2010-01-01", periods=len(X)))


# ----------------------------------------------------------------------------------------------------------------- RM23
def test_currency_share_is_exact_for_independent_moves():
    rng = np.random.default_rng(5)
    local = _frame(rng.normal(0, 0.01, (50_000, 2)), ["US", "FR"])
    fx = _frame(rng.normal(0, 0.006, (50_000, 1)), ["USD"])
    out = c.currency_risk(local, fx, {"US": "USD", "FR": "EUR"}, {"US": 0.5, "FR": 0.5})
    assert out["share"] == pytest.approx(0.09 / (0.09 + 0.5), abs=0.01) and out["rows"][0]["exposure"] == 0.5
    assert out["vol_hedged"] == pytest.approx(out["vol_local"]) and out["vol"] > out["vol_local"]
    assert c.currency_risk(local.iloc[:20], fx, {"US": "USD", "FR": "EUR"}, {"US": 0.5, "FR": 0.5})["reason"] == "too_few_days"


def test_a_currency_that_offsets_the_assets_has_a_negative_share():
    x = np.random.default_rng(6).normal(0, 0.01, 5000)
    out = c.currency_risk(_frame(x[:, None], ["US"]), _frame(-0.4 * x[:, None], ["USD"]), {"US": "USD"}, {"US": 1.0})
    assert out["share"] < 0 and out["vol_hedged"] > out["vol"]


# ----------------------------------------------------------------------------------------------------------------- RM24
def test_lines_that_are_one_bet_are_grouped():
    rng = np.random.default_rng(7)
    a, b = rng.normal(size=(2, 2000, 1))
    X = np.hstack([a + 0.4 * rng.normal(size=(2000, 4)), b + 0.4 * rng.normal(size=(2000, 1))]) * 0.01
    df = _frame(X, "pqrst")
    out = c.exposure_groups(df.cov(), dict.fromkeys("pqrst", 0.2))
    assert out["n_groups"] == 2 and out["groups"][0]["symbols"] == list("pqrs") and out["groups"][0]["risk_share"] > 0.9
    assert sum(g["risk_share"] for g in out["groups"]) == pytest.approx(1) and 1 < out["effective"] < 1.3
    alone = c.exposure_groups(pd.DataFrame(np.eye(4), index=list("abcd"), columns=list("abcd")), dict.fromkeys("abcd", 0.25))
    assert alone["n_groups"] == 4 and alone["effective"] == pytest.approx(4)
    with pytest.raises(ValueError, match="deux lignes"):
        c.exposure_groups(pd.DataFrame([[1.0]], index=["a"], columns=["a"]), {"a": 1.0})
