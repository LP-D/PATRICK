"""A16 (paquet 9 des 200 idées) : tests écrits d'après les mutants survivants de `mutation.yml` (exécution du 2026-12-08, 148 survivants
sur 1 151 ; dsr et diebold_mariano sont suivis par un autre fil). Chaque test nomme le comportement que le mutant changeait sans qu'aucun test ne le voie : bornes (`<=` contre `<`), clés des
sorties vides, valeurs par défaut, messages d'erreur, cache des positions. Les mutants équivalents (dtype `None` sur des flottants, `None`
écrit dans un masque booléen, `"NAN"` pour `"nan"`) restent vivants : aucun test ne peut les distinguer."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.validation import cpcv, purge
from patrick.validation.embargo import embargo_mask
from patrick.validation.fdr import benjamini_hochberg
from patrick.validation.pbo import compute_pbo, finite_trials, relative_oos_rank

# --- fdr ------------------------------------------------------------------------------------------------------------------------------


def test_fdr_empty_input_keeps_every_key_and_the_default_alpha():
    assert benjamini_hochberg({}) == {"alpha": 0.10, "method": "bh", "n_tested": 0, "n_raw_significant": 0, "n_bh_significant": 0,
                                      "results": {}}


def test_fdr_a_p_value_equal_to_alpha_is_raw_significant_and_ranks_start_at_one():
    out = benjamini_hochberg({"a": 0.01, "b": 0.10, "c": 0.5}, alpha=0.10)
    assert (out["alpha"], out["method"], out["n_tested"], out["n_raw_significant"]) == (0.10, "bh", 3, 2)
    a = out["results"]["a"]
    assert (a["p_value"], a["rank"], a["significant"]) == (0.01, 1, True)
    assert a["adjusted_p_value"] == pytest.approx(0.03)
    assert [out["results"][k]["rank"] for k in "abc"] == [1, 2, 3]
    assert out["results"]["b"]["adjusted_p_value"] == pytest.approx(0.15)


def test_fdr_by_adjusted_p_values_never_exceed_one():
    out = benjamini_hochberg({"a": 0.9, "b": 0.95}, method="by")
    assert [r["adjusted_p_value"] for r in out["results"].values()] == [1.0, 1.0]


def test_fdr_an_unknown_method_is_named_in_the_error():
    with pytest.raises(ValueError, match="inconnue"):
        benjamini_hochberg({"a": 0.1}, method="holm")


# --- purge ----------------------------------------------------------------------------------------------------------------------------


def test_positions_are_cached_per_index_and_the_oldest_entry_is_evicted_first():
    purge._POS_CACHE.clear()
    size = purge._POS_CACHE_MAXSIZE
    indexes = [pd.bdate_range("2020-01-01", periods=5 + k) for k in range(size + 1)]
    first = purge._positions(indexes[0])
    assert purge._positions(indexes[0]) is first                      # même objet : servi depuis le cache
    other = purge._positions(indexes[1])
    assert other[indexes[1][-1]] == len(indexes[1]) - 1
    assert purge._positions(indexes[0]) is first                      # un autre index n'écrase pas l'entrée du premier
    built = [purge._positions(i) for i in indexes[:size]]
    assert all(purge._positions(i) is built[k] for k, i in enumerate(indexes[:size]))    # le cache en garde bien `size`
    newest = purge._positions(indexes[size])
    assert purge._positions(indexes[size]) is newest                  # le plus récent reste, le plus ancien sort
    assert len(purge._POS_CACHE) == size
    purge._POS_CACHE.clear()


def test_an_absent_date_on_the_cut_after_the_last_bar_is_purged():
    all_dates = pd.bdate_range("2024-01-01", periods=10)                # du lundi 1er au vendredi 12 janvier
    saturday = pd.Timestamp("2024-01-13")
    out = purge.compute_would_purge(all_dates, pd.DatetimeIndex([saturday]), horizon=1, cut_date=saturday)
    assert list(out) == [True]


def test_an_absent_date_far_from_the_cut_is_kept():
    all_dates = pd.bdate_range("2024-01-01", periods=30)
    out = purge.compute_would_purge(all_dates, pd.DatetimeIndex([pd.Timestamp("2024-01-06")]), horizon=1, cut_date=all_dates[20])
    assert list(out) == [False]


def test_the_label_window_is_clamped_to_the_last_bar():
    all_dates = pd.bdate_range("2024-01-01", periods=10)
    out = purge.compute_would_purge(all_dates, pd.DatetimeIndex([all_dates[8]]), horizon=5, cut_date=all_dates[9])
    assert list(out) == [True]


def test_would_purge_is_indexed_by_the_base_dates_and_boolean_even_when_empty():
    all_dates = pd.bdate_range("2024-01-01", periods=10)
    base = all_dates[2:5]
    out = purge.compute_would_purge(all_dates, base, horizon=1, cut_date=all_dates[4])
    assert out.index.equals(base) and out.dtype == bool
    empty = purge.compute_would_purge(all_dates, pd.DatetimeIndex([]), horizon=1, cut_date=all_dates[4])
    assert empty.dtype == bool and len(empty) == 0


# --- embargo --------------------------------------------------------------------------------------------------------------------------


def test_a_zero_embargo_returns_the_mask_untouched():
    idx = pd.bdate_range("2024-01-01", periods=10)
    mask = np.ones(10, dtype=bool)
    assert embargo_mask(idx, mask, idx[3], 0) is mask
    assert cpcv._embargo_after_test_groups(mask, cpcv.build_groups(10, 5), (1,), 0) is mask


# --- cpcv -----------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("k", [0, 7, 8])
def test_n_paths_refuses_k_outside_one_to_n_minus_one(k):
    with pytest.raises(ValueError, match=r"k_test_groups must be in \[1, n_groups-1\]"):
        cpcv.n_paths(7, k)


def test_build_groups_errors_say_what_is_wrong():
    with pytest.raises(ValueError, match="n_groups must be >= 2"):
        cpcv.build_groups(10, 1)
    with pytest.raises(ValueError, match="history too short"):
        cpcv.build_groups(3, 5)


def test_each_split_carries_its_combination_and_index():
    groups = cpcv.build_groups(70, 7)
    for ci, combo in enumerate(cpcv.all_combinations(7, 2)):
        split = cpcv.build_split(groups, combo, 1)
        assert split.combo_index == ci and split.test_groups == combo


def test_all_splits_passes_the_embargo_through():
    no_embargo = cpcv.all_splits(70, 7, 2, horizon=3, embargo_bars=0)
    assert all(s.test_mask.sum() == 20 for s in no_embargo)
    default = cpcv.all_splits(70, 7, 2, horizon=3)
    assert any(s.test_mask.sum() < 20 for s in default)


def test_path_distribution_quantiles_std_and_empty_keys():
    values = {i: float(i) for i in range(101)}
    out = cpcv.path_performance_distribution(values)
    assert (out["q05"], out["q95"], out["median"], out["n_paths"]) == (5.0, 95.0, 50.0, 101)
    assert cpcv.path_performance_distribution({0: 2.0})["std"] == 0.0
    assert cpcv.path_performance_distribution({0: 1.0, 1: 2.0, 2: 3.0})["std"] == pytest.approx(1.0)
    assert cpcv.path_performance_distribution({0: 1.0, 1: 3.0})["std"] == pytest.approx(np.sqrt(2))
    assert cpcv.path_performance_distribution({0: 1.0, 1: None, 2: 3.0})["n_paths"] == 2      # None lu comme NaN
    empty = cpcv.path_performance_distribution({})
    assert set(empty) == {"median", "q05", "q95", "std", "n_paths"} and empty["n_paths"] == 0
    assert all(np.isnan(empty[k]) for k in ("median", "q05", "q95", "std"))


# --- pbo ------------------------------------------------------------------------------------------------------------------------------


def test_finite_trials_shapes_and_missing_values():
    assert finite_trials(np.empty((0, 4))).shape == (0, 4)
    assert finite_trials(np.array([])).shape == (0, 0)
    assert finite_trials(np.array([[0.5]])).shape == (1, 1)
    np.testing.assert_array_equal(finite_trials([[0.1, None], [0.2, 0.3]]), [[0.2, 0.3]])


def test_two_trials_are_ranked_and_two_blocks_are_enough():
    assert relative_oos_rank(np.array([0.1, 0.2]), 1) == 1.0
    assert relative_oos_rank(np.array([0.1, 0.2]), 0) == 0.0
    out = compute_pbo(np.array([[0.9, 0.1], [0.1, 0.9]]))
    assert (out["pbo"], out["n_combinations"], out["n_trials"], out["n_blocks"]) == (1.0, 2, 2, 2)


def test_pbo_untestable_output_keeps_every_key():
    out = compute_pbo(np.ones((1, 4)))
    assert np.isnan(out.pop("pbo")) and np.isnan(out.pop("mean_logit"))
    assert out == {"n_combinations": 0, "n_trials": 1, "n_blocks": 4}


def test_pbo_uses_halves_and_counts_a_median_rank_as_overfit():
    assert compute_pbo(np.random.default_rng(0).normal(size=(3, 4)))["n_combinations"] == 6
    # le meilleur en échantillon finit pile au milieu hors échantillon (logit 0) : la sélection ne généralise pas
    out = compute_pbo(np.array([[0.9, 0.5], [0.5, 0.9], [0.1, 0.1]]))
    assert out["pbo"] == 1.0 and out["mean_logit"] == 0.0


def test_pbo_and_mean_logit_are_rounded_to_four_decimals(monkeypatch):
    from patrick.validation import pbo as pbo_module

    perf = np.random.default_rng(1).normal(size=(6, 10))
    out = compute_pbo(perf)
    monkeypatch.setattr(pbo_module, "round", lambda x, n=None: x, raising=False)       # valeurs brutes, sans arrondi
    raw = compute_pbo(perf)
    assert out["n_combinations"] == 252
    for key in ("pbo", "mean_logit"):
        assert raw[key] != round(raw[key], 5)                         # le cas départage bien 4 et 5 décimales
        assert isinstance(out[key], float) and out[key] == round(raw[key], 4)

