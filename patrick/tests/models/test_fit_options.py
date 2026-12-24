"""Options d'ajustement (`models/fit_options.py`) : arrêt anticipé purgé (AM31), pondération récente (AM29), `subsample_freq` de LightGBM."""
from __future__ import annotations

import numpy as np
import pytest
from sklearn.base import is_classifier

from patrick.config.schema import RunConfig
from patrick.models import fit_options as fo
from patrick.models.registry import get_classifier
from patrick.models.value import ValueModel, get_regressor
from patrick.pipeline import engine, identity


def _data(n=400, seed=0, d=6):
    rng = np.random.default_rng(seed)
    X = rng.normal(size=(n, d))
    r = 0.004 * X[:, 0] + rng.normal(0, 0.01, n)
    q = np.quantile(r, [0.25, 0.75])
    return X, np.where(r < q[0], 0, np.where(r < 0, 1, np.where(r < q[1], 2, 3))), r


def _config(options=None, algos=("LightGBM",), task="direction", sampler=("none",)):
    return RunConfig.model_validate({"name": "o", "objective": {"target_symbol": "^GSPC", "task": task}, "output": {"dir": "runs"},
                                     "selection": {"criterion": "IC" if task == "value" else "AUC_dir"},
                                     "sampler": {"candidates": list(sampler)},
                                     "models": {"algos": list(algos), **({"options": options} if options is not None else {})}})


def test_no_option_means_the_same_config_the_same_model_and_no_argument():
    plain, empty = _config(), _config(options={})
    assert empty.model_dump_json() == plain.model_dump_json() and '"options"' not in plain.model_dump_json()
    assert identity._config_hash(empty) == identity._config_hash(plain)
    assert fo.fit_options(plain, 5) == {}
    assert type(get_classifier("LightGBM")).__name__ == "LGBMClassifier"


def test_an_active_option_changes_the_hash_and_survives_the_stored_json():
    config = _config({"lgbm_subsample_freq": 1})
    assert identity._config_hash(config) != identity._config_hash(_config())
    again = RunConfig.from_stored_json(config.model_dump_json())
    assert again.models.options == config.models.options and fo.fit_options(again, 5) == {"options": {"lgbm_subsample_freq": 1, "gap": 5}}


def test_the_time_options_refuse_a_sampler_that_adds_undated_rows():
    with pytest.raises(ValueError, match="sampler"):
        _config({"early_stopping_rounds": 20}, sampler=("none", "SMOTE"))
    with pytest.raises(ValueError, match="sampler"):
        _config({"recency_half_life": 250}, sampler=("SMOTE",))
    with pytest.raises(ValueError, match="valeur exacte"):
        _config({"monotone": True})


def test_the_validation_block_is_the_end_of_the_train_after_a_gap_of_one_horizon():
    end, start = fo.purged_tail(1000, 0.15, 21)
    assert start == 850 and end == 829                       # dernière étiquette d'ajustement : ligne 828, réalisée en 849
    assert fo.purged_tail(110, 0.15, 21) is None               # trop court : pas d'arrêt anticipé plutôt qu'une sonde minuscule


def test_the_probe_never_sees_the_gap_nor_the_validation_labels(monkeypatch):
    X, y, _ = _data()
    fitted = []
    original = fo.clone

    def spy(model):
        copy = original(model)
        fit = copy.fit
        copy.fit = lambda Xf, yf, **k: (fitted.append(len(yf)), fit(Xf, yf, **k))[1]
        return copy

    monkeypatch.setattr(fo, "clone", spy)
    get_classifier("GradientBoosting", n_estimators=20, options={"early_stopping_rounds": 5, "gap": 21}).fit(X, y)
    assert fitted == [400 - 60 - 21, 400]                      # la sonde s'arrête avant le trou ; le modèle final voit tout le train


@pytest.mark.parametrize("algo", list(fo.BOOSTED))
@pytest.mark.parametrize("kind", ["classifier", "regressor"])
def test_early_stopping_shortens_a_noise_model_and_exports_an_ordinary_one(algo, kind):
    rng = np.random.default_rng(1)
    X, y, r = rng.normal(size=(300, 5)), rng.integers(0, 4, 300), rng.normal(size=300)
    options = {"early_stopping_rounds": 10, "gap": 5}
    size = {fo.BOOSTED[algo]: 80}
    model = get_classifier(algo, options=options, **size) if kind == "classifier" else get_regressor(algo, options=options, **size)
    model.fit(X, y if kind == "classifier" else r)
    assert model.n_trees_ < 60                               # du bruit : la perte de validation remonte vite
    plain = fo.native(model)
    assert not isinstance(plain, fo.TemporalFit) and plain.get_params()[fo.BOOSTED[algo]] == model.n_trees_
    assert np.array_equal(plain.predict(X), model.predict(X))
    assert is_classifier(model) == (kind == "classifier")


def test_recency_weights_halve_and_average_one():
    w = fo.recency_weights(500, 100)
    assert w[-1] / w[-101] == pytest.approx(2.0) and w.mean() == pytest.approx(1.0)


def test_recent_rows_win_when_the_relation_flips():
    rng = np.random.default_rng(3)
    X = rng.normal(size=(1200, 3))
    r = np.r_[-X[:800, 0], X[800:, 0]] + rng.normal(0, 0.3, 1200)
    X_new = rng.normal(size=(300, 3))
    flat = get_regressor("LightGBM").fit(X, r).predict(X_new)
    recent = get_regressor("LightGBM", options={"recency_half_life": 100}).fit(X, r).predict(X_new)
    assert np.corrcoef(recent, X_new[:, 0])[0, 1] > 0.9 > np.corrcoef(flat, X_new[:, 0])[0, 1]


@pytest.mark.parametrize("task", ["direction", "value"])
def test_lightgbm_ignores_subsample_until_the_option_is_set(task):
    X, y, r = _data()
    build = get_classifier if task == "direction" else get_regressor
    target = y if task == "direction" else r

    def out(**kw):
        return build("LightGBM", **kw).fit(X, target).predict(X) if task == "value" else build("LightGBM", **kw).fit(X, target).predict_proba(X)

    assert np.array_equal(out(subsample=0.5), out(subsample=1.0))          # le défaut constaté : le tirage demandé n'a pas lieu
    on = {"options": {"lgbm_subsample_freq": 1, "gap": 5}}
    assert not np.array_equal(out(subsample=0.5, **on), out(subsample=1.0, **on))


def test_the_quantile_models_draw_rows_too():
    X, y, r = _data()
    params = {"n_estimators": 10, "options": {"lgbm_subsample_freq": 1, "early_stopping_rounds": 5, "gap": 5}}
    model = ValueModel("LightGBM", params=params, distribution="quantile").fit(X, y, r, gap=5)
    assert {m.get_params()["subsample_freq"] for m in model.quantile_models_} == {1}
    assert not isinstance(model.model_, fo.TemporalFit)


@pytest.mark.parametrize("algo", ["XGBoost", "RandomForest", "LogisticRegression"])
@pytest.mark.parametrize("calibration", [False, True])
def test_the_engine_fits_with_the_options_calibrated_or_not(algo, calibration):
    X, y, _ = _data()
    options = {"options": {"early_stopping_rounds": 5, "recency_half_life": 100, "gap": 5}}
    from patrick.models import uniqueness
    ind = uniqueness.build_indicator_matrix(np.arange(300), 5, 305)
    kw = {"sample_weight": uniqueness.average_uniqueness(ind), "ind_matrix": ind, "calibration": calibration, "calibration_gap": 5}
    if algo != "LogisticRegression":
        kw["n_estimators"] = 15
    off = engine._fit_eval_full(X[:300], y[:300], X[305:], y[305:], "none", algo, 42, **kw)
    on = engine._fit_eval_full(X[:300], y[:300], X[305:], y[305:], "none", algo, 42, **kw, **options)
    assert on[3] is not None and not np.array_equal(on[3], off[3])


def test_the_networks_leave_a_gap_before_their_inner_validation():
    pytest.importorskip("torch")
    net = get_classifier("MLP", epochs=1, options={"deep_purged_validation": True, "gap": 21})
    assert net.val_gap == 21 and net._inner_split(400, 60) == (319, 340)
    assert get_classifier("MLP", epochs=1)._inner_split(400, 60) == (340, 340)
    assert net._inner_split(125, 60) == (65, 65)              # trou impossible : comportement d'avant
    del net.__dict__["val_gap"]                              # modèle enregistré avant le réglage
    assert net.val_gap == 0 and "val_gap" in net.get_params()
