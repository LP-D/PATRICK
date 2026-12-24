"""CO32 : un réglage retenu au bord de l'espace de recherche se dit."""
from __future__ import annotations

from patrick.tuning.bounds import bounds_note, params_at_bounds


def test_an_optimum_at_the_edge_is_named_with_its_side():
    params = {"n_estimators": 400, "max_depth": 5, "learning_rate": 0.0101, "subsample": 0.8}
    edges = {e["param"]: e["side"] for e in params_at_bounds("LightGBM", params)}
    assert edges == {"n_estimators": "high", "learning_rate": "low"}
    note = bounds_note("LightGBM", params)
    assert "n_estimators = 400 (borne haute 400)" in note and "learning_rate" in note


def test_the_log_scale_decides_for_a_parameter_searched_in_log():
    # 0,014 : à 2 % de l'étendue linéaire [0,01 ; 0,2], mais à 11 % de l'étendue logarithmique réellement cherchée
    assert params_at_bounds("XGBoost", {"learning_rate": 0.0138}) == []


def test_the_bounds_of_the_run_count_not_the_default_ones():
    bounds = {"XGBoost": {"max_depth": [2, 5]}}
    assert params_at_bounds("XGBoost", {"max_depth": 5}) == []
    assert params_at_bounds("XGBoost", {"max_depth": 5}, bounds)[0]["bound"] == 5


def test_a_bound_that_cannot_move_and_an_interval_of_one_point_stay_silent():
    assert params_at_bounds("XGBoost", {"subsample": 1.0}) == []                             # 1,0 est le maximum permis
    assert params_at_bounds("XGBoost", {"max_depth": 4}, {"XGBoost": {"max_depth": [4, 4]}}) == []
    assert bounds_note("Stacking", {"n": 3}) == ""
