"""CO31 (variables constantes sur un pli) et OP33 (premier tri par corrélation)."""
from __future__ import annotations

import numpy as np
import pytest

from patrick.config.schema import RunConfig, SelectionConfig
from patrick.pipeline import engine, fold_selection
from patrick.selection import preselect
from patrick.selection.registry import SELECTION_METHODS, select_features
from patrick.selection.shap_select import shap_order


@pytest.fixture()
def fold():
    rng = np.random.default_rng(0)
    X = rng.normal(size=(300, 30))
    y = np.digitize(X[:, 7] - X[:, 21] + rng.normal(0, 0.3, 300), [-1, 0, 1])
    X[:, [2, 11]] = 0.0
    return X, y


def test_constant_columns_are_found_and_named(fold):
    X, _ = fold
    assert np.flatnonzero(preselect.constant_columns(X)).tolist() == [2, 11]
    names = [f"v{i}" for i in range(30)]
    assert "2 variable(s)" in preselect.constant_note(X, names, True) and "v2, v11" in preselect.constant_note(X, names, True)
    assert "retirées" in preselect.constant_note(X, None, True) and "gardées" in preselect.constant_note(X, None, False)
    assert preselect.constant_note(X[:, 3:9], None, True) == ""


@pytest.mark.parametrize("method", ["shap", "rfe", "lasso"])
def test_a_constant_column_never_completes_a_short_selection(fold, method):
    X, y = fold
    small = X[:, [7, 2, 21, 11]]
    assert set(select_features(method, small, y, 4, 200, pre={"drop_constant": True})) <= {0, 2}
    assert method in SELECTION_METHODS


def test_correlation_keeps_the_informative_columns_and_returns_original_indices(fold):
    X, y = fold
    keep = preselect.kept_columns(X, y, 5, correlation=True)
    assert len(keep) == 5 and {7, 21} <= set(keep) and (np.diff(keep) > 0).all()
    order = shap_order(X, y, 5, pre={"correlation": True})
    assert sorted(order.tolist()) == keep.tolist() and set(order[:2]) == {7, 21}
    from scipy.stats import spearmanr
    assert preselect.correlation_strength(X, y)[7] == pytest.approx(abs(spearmanr(X[:, 7], y >= 2)[0]))


def test_all_constant_keeps_everything():
    assert preselect.kept_columns(np.ones((10, 3)), np.arange(10) % 4, 5, drop_constant=True).tolist() == [0, 1, 2]


def test_options_change_the_selection_cache_key_only_when_used():
    base = {"universe": {"yf_tickers": ["^GSPC"], "fred_series": {}}, "objective": {"target_symbol": "^GSPC", "horizons": [5]}}
    plain = RunConfig.model_validate(base)
    used = RunConfig.model_validate({**base, "selection": {"drop_constant": True}})
    assert {"drop_constant", "correlation_prefilter"}.isdisjoint(SelectionConfig().model_dump())
    assert fold_selection._pre(plain) == {} and fold_selection._pre(used) == {"pre": {"drop_constant": True}}
    assert fold_selection._selector_config_hash(plain, 10, 1) != fold_selection._selector_config_hash(used, 10, 1)
    assert engine._config_hash(plain) != engine._config_hash(used)
