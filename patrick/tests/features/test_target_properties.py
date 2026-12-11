"""A50 (paquet 9 des 200 idées) : propriétés de `features/target.build_target` pour des séries, horizons et coupes quelconques
(Hypothesis), sur le modèle de `tests/validation/test_splitters_properties.py`.

Ce qui ne doit jamais arriver : un seuil (de régime ou de classe) qui bouge quand on change un prix POSTÉRIEUR à la coupe ; une
étiquette d'entraînement (fenêtre entièrement avant la coupe) qui en dépend ; une étiquette sur les `horizon` derniers points, dont le
rendement n'est pas encore connu ; une classe hors de 0..3 ; une classe qui contredit le signe du rendement ou l'ordre des forces
(dans un même régime, un rendement plus grand n'a jamais une classe plus petite)."""
from __future__ import annotations

from dataclasses import replace

import numpy as np
import pandas as pd
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from patrick.features.target import METHOD_1, METHOD_2, build_target

PROFILE = settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.too_slow])
SPECS = {"method_1": METHOD_1, "method_1_sign": replace(METHOD_1, sign_first=True), "method_2": replace(METHOD_2, sign_first=True)}


@st.composite
def series_and_cut(draw):
    n = draw(st.integers(120, 500))
    horizon = draw(st.sampled_from([1, 2, 5, 10, 20]))
    split_idx = draw(st.integers(max(60, horizon + 40), n - horizon - 5))
    seed = draw(st.integers(0, 10_000))
    vol = draw(st.sampled_from([0.005, 0.01, 0.03]))
    drift = draw(st.sampled_from([-0.002, 0.0, 0.001, 0.004]))       # tendances fortes : q25 > 0 possible
    rng = np.random.default_rng(seed)
    prices = 100 * np.exp(np.cumsum(drift + rng.normal(0, vol, n)))
    series = pd.Series(prices, index=pd.bdate_range("2015-01-01", periods=n))
    return series, horizon, split_idx, seed


def _corrupt_after(series: pd.Series, split_idx: int, seed: int) -> pd.Series:
    """Même passé, futur (positions >= split_idx) remplacé par une tout autre trajectoire."""
    rng = np.random.default_rng(seed + 1)
    out = series.copy()
    tail = len(series) - split_idx
    out.iloc[split_idx:] = series.iloc[split_idx - 1] * np.exp(np.cumsum(rng.normal(0.01, 0.05, tail)))
    return out


@PROFILE
@given(series_and_cut(), st.sampled_from(sorted(SPECS)))
def test_no_threshold_and_no_train_label_depends_on_a_price_after_the_cut(case, spec_name):
    series, horizon, split_idx, seed = case
    spec = SPECS[spec_name]
    target, regime, thr = build_target(series, horizon, split_idx, spec=spec)
    target2, regime2, thr2 = build_target(_corrupt_after(series, split_idx, seed), horizon, split_idx, spec=spec)
    for key in thr:
        np.testing.assert_allclose(thr[key], thr2[key], equal_nan=True, err_msg=key)
    # une étiquette dont la fenêtre [d, d + horizon] finit avant la coupe ne voit que le passé
    safe = series.index[: split_idx - horizon]
    known = target.index.intersection(safe)
    pd.testing.assert_series_equal(target.loc[known], target2.reindex(known), check_names=False, check_freq=False)
    pd.testing.assert_series_equal(regime.reindex(safe), regime2.reindex(safe), check_names=False, check_freq=False)


@PROFILE
@given(series_and_cut(), st.sampled_from(sorted(SPECS)))
def test_the_last_horizon_points_have_no_label_and_classes_stay_in_range(case, spec_name):
    series, horizon, split_idx, _ = case
    target, _, _ = build_target(series, horizon, split_idx, spec=SPECS[spec_name])
    assert set(np.unique(target.to_numpy())) <= {0, 1, 2, 3}
    assert not target.index.isin(series.index[-horizon:]).any()
    assert target.index.is_monotonic_increasing and target.index.isin(series.index).all()


@PROFILE
@given(series_and_cut(), st.sampled_from(["method_1_sign", "method_2"]))
def test_classes_follow_the_sign_and_the_order_of_returns(case, spec_name):
    series, horizon, split_idx, _ = case
    target, regime, _ = build_target(series, horizon, split_idx, spec=SPECS[spec_name])
    ret = target.attrs["ret"]
    up = target.to_numpy() >= 2
    r = ret.reindex(target.index).to_numpy()
    assert (up == (r >= 0)).all()                                     # le signe donne la direction
    frame = pd.DataFrame({"r": r, "c": target.to_numpy(), "reg": regime.reindex(target.index).fillna("GLOBAL").to_numpy()})
    for _, sub in frame.groupby("reg"):
        ordered = sub.sort_values("r", kind="mergesort")["c"].to_numpy()
        assert (np.diff(ordered) >= 0).all()                          # même régime : plus de rendement, jamais moins de classe
