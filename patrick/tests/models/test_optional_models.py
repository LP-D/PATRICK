"""AM30 (signes imposés), QT34 (modèle additif), QT35 (processus gaussien), QT37 (perte asymétrique)."""
from __future__ import annotations

import pickle

import numpy as np
import pytest
from sklearn.base import clone

from patrick.config import defaults as D
from patrick.models import additive, cost_loss, monotone, registry
from patrick.models import calibration as calibration_lib
from patrick.models.value import get_regressor
from patrick.tuning import optuna_runner


def _classes(n=700, seed=0, d=5):
    rng = np.random.default_rng(seed)
    X = rng.normal(size=(n, d))
    score = np.abs(X[:, 0]) - 0.8 + 0.8 * X[:, 1] + rng.normal(0, 0.4, n)              # courbe en V : hors de portée d'une droite
    return X, np.digitize(score, np.quantile(score, [0.25, 0.5, 0.75]))


# ------------------------------------------------------------------------------------------------------- AM30
def test_signs_apply_only_to_documented_variables_of_the_right_target():
    names = ["IDX_GSPC_lc_mom_12_1", "AAPL_lc_mom_12_1", "HY_OAS", "HY_OAS_lag5", "IDX_GSPC_mx_varprem_z", "IDX_GSPC_ret_5d",
             "HY_OAS__prod__IDX_GSPC_ret_5d"]
    assert monotone.signs_for(names, "^GSPC") == [1, 0, 1, 0, 1, 0, 0]
    assert monotone.signs_for(["CL=F_lc_mom_12_1", "HY_OAS"], "CL=F") == [1, 0]         # crédit et terme : actions seulement
    assert monotone.signs_for(["DGS10_lc_mom_12_1"], "DGS10", "fred") == [0]
    assert all(source for *_rest, source in monotone.SIGNS)


@pytest.mark.parametrize("algo", ["XGBoost", "LightGBM", "CatBoost", "RandomForest"])
def test_a_constrained_tree_never_goes_down_when_the_variable_goes_up(algo):
    rng = np.random.default_rng(1)
    X = rng.normal(size=(500, 2))
    r = -0.5 * X[:, 0] + X[:, 1] + rng.normal(0, 0.5, 500)              # les données disent le contraire du signe imposé
    grid = np.column_stack([np.linspace(-2, 2, 60), np.zeros(60)])
    few = {"iterations": 40} if algo == "CatBoost" else {"n_estimators": 40}
    free = np.diff(get_regressor(algo, **few).fit(X, r).predict(grid))
    held = np.diff(get_regressor(algo, **few, options={"monotone": [1, 0], "gap": 5}).fit(X, r).predict(grid))
    assert free.min() < -1e-3 and held.min() >= -1e-9


# ------------------------------------------------------------------------------------------------------- QT37
def test_cost_loss_gradient_matches_a_numerical_derivative_and_the_curvature_bounds_it():
    loss = cost_loss.DirectionCostLoss(1.5, np.array([0, 1, 2, 3]))
    rng = np.random.default_rng(0)
    y, margin = rng.integers(0, 4, 40), rng.normal(size=(40, 4))
    grad, hess = loss(y, margin)
    step = 1e-4
    for k in range(4):
        bump = np.zeros((1, 4))
        bump[0, k] = step
        up, mid, down = (loss.value(y, margin + s * bump) for s in (1, 0, -1))
        np.testing.assert_allclose((up - down) / (2 * step), grad[:, k], atol=1e-6)
        assert ((up - 2 * mid + down) / step ** 2 <= hess[:, k] + 1e-4).all()
    doubled = loss(y, margin, sample_weight=np.full(40, 2.0))
    np.testing.assert_allclose(doubled[0], 2 * grad)


def test_cost_matrix_charges_only_the_wrong_side():
    assert cost_loss.cost_matrix(np.array([0, 1, 2, 3])).tolist() == [[0, 0, 2, 2], [0, 0, 1, 1], [1, 1, 0, 0], [2, 2, 0, 0]]


def test_cost_aware_xgboost_gives_probabilities_and_survives_pickle():
    X, y = _classes(1200)
    plain = registry.get_classifier("XGBoost", n_estimators=60).fit(X[:800], y[:800])
    aware = registry.get_classifier("XGBoost", n_estimators=60, options={"cost_loss": 4.0, "gap": 1}).fit(X[:800], y[:800])
    p = aware.predict_proba(X[800:])
    np.testing.assert_allclose(p.sum(axis=1), 1, atol=1e-5)
    np.testing.assert_array_equal(aware.predict(X[800:]), aware.classes_[p.argmax(axis=1)])
    np.testing.assert_array_equal(pickle.loads(pickle.dumps(aware)).predict_proba(X[800:]), p)
    assert not np.allclose(p, plain.predict_proba(X[800:]))
    assert clone(aware).cost_weight == 4.0 and "cost_weight" not in aware.get_xgb_params()
    missing = registry.get_classifier("XGBoost", n_estimators=10, options={"cost_loss": 1.0, "gap": 1}).fit(X[y != 1], y[y != 1])
    assert missing.classes_.tolist() == [0, 2, 3]


def test_cost_loss_option_does_not_reach_a_value_model():
    assert type(get_regressor("XGBoost", options={"cost_loss": 2.0, "gap": 1})).__name__ == "XGBRegressor"


# ------------------------------------------------------------------------------------------------------- QT34, QT35
@pytest.mark.parametrize("algo", [additive.ADDITIVE_ALGO, additive.GP_ALGO])
def test_new_models_follow_the_contract_of_the_grid(algo):
    X, y = _classes()
    X[:, 4] = 1.0                                                          # variable constante
    model = registry.get_classifier(algo, seed=1).fit(X[:500], y[:500], sample_weight=np.ones(500))
    p = model.predict_proba(X[500:])
    assert p.shape == (200, 4) and np.isfinite(p).all() and p.min() >= 0
    np.testing.assert_allclose(p.sum(axis=1), 1)
    line = registry.get_classifier("LogisticRegression", seed=1).fit(X[:500], y[:500])
    truth = y[500:]
    assert (model.predict(X[500:]) == truth).mean() > (line.predict(X[500:]) == truth).mean() + 0.05
    np.testing.assert_array_equal(pickle.loads(pickle.dumps(model)).predict_proba(X[500:]), p)
    np.testing.assert_allclose(model.proba_function(X, 2)(X[500:]), p[:, 2])
    clone(model)
    r = X[:, 1] + X[:, 0] ** 2
    fitted = get_regressor(algo, seed=1).fit(X[:500], r[:500])
    assert np.corrcoef(fitted.predict(X[500:]), r[500:])[0, 1] > 0.8
    assert algo in D.LINEAR_ALGOS and algo not in D.DEFAULT_ML_ALGOS and algo not in D.DEFAULT_OPTUNA_BOUNDS


@pytest.mark.parametrize("algo", [additive.ADDITIVE_ALGO, additive.GP_ALGO])
def test_new_models_are_tuned_inside_their_own_bounds(algo):
    X, y = _classes(300)
    params, _score = optuna_runner.tune_config(X, y, algo, "none", n_trials=3, horizon=2)
    assert set(params) == set(D.LINEAR_DEFAULT_OPTUNA_BOUNDS[algo])


def test_the_additive_model_is_the_sum_of_its_curves():
    X, y = _classes()
    model = registry.get_classifier(additive.ADDITIVE_ALGO).fit(X, y)
    total = sum(model.curve(j, X[:, j]) for j in range(X.shape[1])) + model.model_.intercept_[:, None]
    np.testing.assert_allclose(total.T, model.model_.decision_function(model.hinges_.transform(X)))


def test_the_gaussian_process_falls_back_to_the_base_rate_far_from_its_data():
    X, y = _classes(400)
    model = registry.get_classifier(additive.GP_ALGO, length_scale=0.3).fit(X, y)
    near, far = model.predict_proba(X[:50]), model.predict_proba(np.full((1, 5), 60.0) * [1, -1, 1, -1, 1])
    assert np.abs(far - 0.25).max() < 0.02 < np.abs(near - 0.25).max()


# ------------------------------------------------------------------------------------------------------- défaut corrigé
@pytest.mark.parametrize("algo", list(D.LINEAR_ALGOS))
def test_every_linear_model_can_be_calibrated(algo):
    """`OrdinalLogit` plantait dès qu'un run demandait des probabilités calibrées : sa classe n'était pas un estimateur scikit-learn."""
    X, y = _classes(500)
    model = registry.get_classifier(algo, seed=1).fit(X[:350], y[:350])
    calibrated = calibration_lib.fit_prefit_calibrator(model, X[350:], y[350:], "sigmoid")
    assert np.isfinite(calibrated.predict_proba(X[:10])).all()
