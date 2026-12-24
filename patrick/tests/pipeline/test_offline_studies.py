"""Outils hors ligne : comparaison d'une option (`compare_options`) et modèle hiérarchique par classe (QT36)."""
from __future__ import annotations

import json
import os

import numpy as np
import pandas as pd
import pytest

from patrick.config.schema import RunConfig
from patrick.core import paths
from patrick.pipeline import compare_options, hierarchical

DAYS = pd.bdate_range("2015-01-01", periods=1500)
LONG = pd.bdate_range("2010-01-01", periods=2100)


def _walk(seed, n=1500):
    return 100 * np.exp(np.cumsum(np.random.default_rng(seed).normal(0, 0.01, n)))


# ------------------------------------------------------------------------------------------------------- comparaison d'une option
def _case(algo="LightGBM"):
    config = RunConfig.model_validate({
        "universe": {"yf_tickers": ["AAA", "BBB"], "fred_series": {}}, "objective": {"target_symbol": "AAA", "horizons": [5]},
        "features": {"families": ["technical"]}, "sampler": {"candidates": ["none"]}, "validation": {"n_wf_folds": 3},
        "models": {"calibration": False}})
    return {"run_id": "r", "config_json": config.model_dump_json(), "snapshot_id": "s", "seed": 1, "regime": "GLOBAL", "n_features": 5,
            "sampler": "none", "algo": algo, "params_json": '{"n_estimators": 20}'}


@pytest.fixture()
def raw(monkeypatch, tmp_path):
    from patrick.pipeline import engine
    monkeypatch.setattr(engine, "download_ohlc", lambda *a, **k: None)
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "db" / "p.db"))
    monkeypatch.setenv("PATRICK_FEATURE_CACHE_ROOT", str(tmp_path / "features"))
    return pd.DataFrame({"AAA": _walk(1), "BBB": _walk(2)}, index=DAYS)


def test_an_empty_patch_changes_nothing_and_an_option_changes_something(raw):
    same = compare_options.compare_target(raw, _case(), 5, {})
    assert len(same["AUC_dir"]) == 3 and same["AUC_dir"] == [0, 0, 0] and same["Brier_up"] == [0, 0, 0]
    other = compare_options.compare_target(raw, _case(), 5, {"models": {"options": {"recency_half_life": 200}}})
    assert any(other["AUC_dir"])
    swapped = compare_options.compare_target(raw, _case(), 5, {}, algo="AdditiveModel")
    assert any(swapped["AUC_dir"])


def test_other_algorithms_of_the_run_do_not_block_an_option(raw, monkeypatch):
    case = _case()
    case["config_json"] = json.dumps(compare_options.merged(json.loads(case["config_json"]), {"models": {"algos": ["LightGBM", "GRU"]}}))
    seen = []
    monkeypatch.setattr(compare_options, "evaluate", lambda r, config, case, horizon: seen.append(config.models.algos) or [])
    compare_options.compare_target(raw, case, 5, {"models": {"options": {"recency_half_life": 200}}})
    assert seen == [["LightGBM"], ["LightGBM"]]


def test_a_family_is_added_to_the_champion_ones_on_the_second_side_only(raw, monkeypatch):
    seen = []
    monkeypatch.setattr(compare_options, "evaluate", lambda r, config, case, horizon: seen.append(config.features.families) or [])
    compare_options.compare_target(raw, _case(), 5, {}, families=("jumps", "technical"))
    assert seen == [["technical"], ["technical", "jumps"]]


def test_nothing_is_saved_in_the_store(raw, monkeypatch):
    from patrick.data.store import DataStore
    monkeypatch.setattr(DataStore, "save", lambda *a, **k: pytest.fail("écriture dans le magasin d'instantanés"))
    assert compare_options.compare_target(raw, _case(), 5, {}, families=("jumps",))["AUC_dir"]


@pytest.mark.parametrize("algo, patch, family", [
    ("XGBoost", {"selection": {"correlation_prefilter": True}}, ()),
    ("XGBoost", {"models": {"options": {"cost_loss": 5}}}, ()),
    ("LightGBM", {"models": {"options": {"lgbm_subsample_freq": 1}}}, ()),
    ("LightGBM", {"models": {"options": {"early_stopping_rounds": 5}}}, ()),
    ("XGBoost", {}, ("jumps", "permutation_entropy")),
    ("XGBoost", {"models": {"options": {"monotone": True}}}, ()),
])
def test_every_delivered_command_reaches_the_model(raw, monkeypatch, algo, patch, family):
    """Un écart exactement nul voudrait dire que l'option n'est pas branchée."""
    rng = np.random.default_rng(0)
    wide = raw.assign(**{f"S{k}": 100 * np.exp(np.cumsum(rng.normal(0, 0.01, len(raw)))) for k in range(8)})
    case = _case(algo)
    case["params_json"] = '{"n_estimators": 60, "subsample": 0.6}'
    small = {"features": {"pool_prefilter": 20}}                        # la présélection n'agit que sur un pool plus grand que ce seuil
    if "monotone" in str(patch):
        from patrick.models import monotone
        small["objective"] = {"task": "value"}                          # les vraies variables à signe connu manquent dans ces données d'essai
        monkeypatch.setattr(monotone, "SIGNS", ((r"_\w+", True, False, 1, "essai"),))
    case["config_json"] = json.dumps(compare_options.merged(json.loads(case["config_json"]), small))
    got = compare_options.compare_target(wide, case, 5, patch, families=family)
    assert any(any(values) for values in got.values()), got


def test_the_final_check_is_never_read(raw):
    """Changer tout ce qui suit le début du contrôle final ne change aucune mesure."""
    from patrick.pipeline import engine
    config = RunConfig.model_validate_json(_case()["config_json"])
    n_wf = engine._walk_forward_span(raw.index, config.validation.holdout_months, config.validation.min_train_frac)
    assert n_wf < len(raw)
    changed = raw.copy()
    changed.iloc[n_wf:] *= np.linspace(2, 5, len(raw) - n_wf)[:, None]
    before, after = (compare_options.evaluate(f, config, _case(), 5) for f in (raw, changed))
    # les étiquettes des 5 dernières séances d'avant le contrôle final regardent par construction 5 séances plus loin
    if config.validation.holdout_boundary_purge:
        assert before == after
    assert before[:-1] == after[:-1]


def test_real_folders_are_replaced_then_restored(monkeypatch, tmp_path):
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "vraie.db"))
    monkeypatch.setenv("PATRICK_STORE_ROOT", str(tmp_path / "store"))
    monkeypatch.setenv("PATRICK_FEATURE_CACHE_SHARED_ROOT", str(tmp_path / "partage"))
    monkeypatch.delenv("PATRICK_CACHE_ROOT", raising=False)
    with compare_options.isolated():
        assert "patrick_compare_" in paths.db_path() and "patrick_compare_" in os.environ["PATRICK_CACHE_ROOT"]
        assert "patrick_compare_" in str(paths.data_root())
        assert paths.feature_cache_shared_dir() is None                              # rien n'est publié sur le partage
        assert os.environ["PATRICK_STORE_ROOT"] == str(tmp_path / "store")
    assert paths.db_path() == str(tmp_path / "vraie.db") and "PATRICK_CACHE_ROOT" not in os.environ


def test_the_summary_counts_targets_not_folds_and_knows_which_way_is_better():
    rows = compare_options.summary({"A": {"AUC_dir": [0.01, 0.03], "Brier_up": [-0.01]}, "B": {"AUC_dir": [-0.02], "Brier_up": [-0.03]}})
    by = {r["metric"]: r for r in rows}
    assert by["AUC_dir"]["targets"] == 2 and by["AUC_dir"]["mean_diff"] == pytest.approx(0) and by["AUC_dir"]["better"] == 1
    assert by["Brier_up"]["better"] == 2 and by["AUC_dir"]["se"] == pytest.approx(0.02)


def test_nested_patch_keeps_the_other_fields():
    assert compare_options.merged({"a": {"b": 1, "c": 2}, "d": 3}, {"a": {"b": 9}}) == {"a": {"b": 9, "c": 2}, "d": 3}
    json.dumps(compare_options.merged({}, {"x": {"y": 1}}))


# ------------------------------------------------------------------------------------------------------- QT36
def test_shrinkage_goes_from_own_model_to_class_model():
    rng = np.random.default_rng(0)
    panels = {}
    for k in range(5):
        X = np.column_stack([np.ones(400), rng.normal(size=(400, 2))])
        panels[f"A{k}"] = (X, (X[:, 1] * (1 if k else -1) + rng.normal(size=400) > 0).astype(float))
    pooled, tight = hierarchical.fit_class(panels, 1e4)
    _, loose = hierarchical.fit_class(panels, 1e-6)
    np.testing.assert_allclose(tight["A0"], pooled, atol=1e-2)
    assert pooled[1] > 0 > loose["A0"][1]                              # l'actif à contresens garde son signe sans rétrécissement


def test_features_and_folds_do_not_read_the_future():
    prices = pd.DataFrame({f"A{k}": _walk(k, len(LONG)) for k in range(5)}, index=LONG)
    full = hierarchical.features(prices["A0"])
    pd.testing.assert_frame_equal(hierarchical.features(prices["A0"].iloc[:900]), full.iloc[:900], check_freq=False)
    rows = hierarchical.walk_forward(prices, 5, folds=3)
    changed = prices.copy()
    changed.iloc[1700:] *= 3                                            # après le début du dernier pli
    again = hierarchical.walk_forward(changed, 5, folds=3)
    first = [r for r in rows if r["fold"] == 1]
    assert first and first == [r for r in again if r["fold"] == 1]
    assert set(hierarchical.compare(rows)) >= {"alone", "class", "hierarchical", "gain_vs_alone", "se_vs_alone"}
