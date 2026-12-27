"""Banc `models/ml_bench.py` : pas de fuite, reprise, AUC pondérée exacte, taille du test, règle de verdict."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from sklearn.metrics import roc_auc_score

from patrick.models import ml_bench as bench

SYMBOLS = ("^GSPC", "GC=F")


@pytest.fixture(scope="module")
def panel():
    rng = np.random.default_rng(0)
    dates = pd.bdate_range("2013-01-01", "2025-09-30")
    frame = pd.DataFrame({s: 100 * np.exp(np.cumsum(rng.normal(0, 0.01, len(dates)))) for s in (*SYMBOLS, "^VIX", "^TNX")}, index=dates)
    return bench.Panel(frame, targets=SYMBOLS)


def test_no_training_label_reaches_the_test_block_and_features_are_causal(panel):
    for horizon in bench.HORIZONS:
        cell = panel.cell("^GSPC", horizon, 2)
        last = cell.asset.dates[cell.train[-1]]
        assert cell.asset.calendar[cell.asset.calendar.get_loc(last) + horizon] < bench.FOLD_CUTS[2] <= cell.asset.dates[cell.test[0]]
        assert cell.X_tr.shape[1] == 24 and set(np.unique(cell.y_tr)) == {0, 1, 2, 3}
        assert np.array_equal(cell.y_tr >= 2, cell.up_tr == 1)
    close, vix, rate = (panel.frame[c] for c in ("^GSPC", "^VIX", "^TNX"))
    short = bench.features(close[:2000], vix[:2000], rate[:2000])
    pd.testing.assert_frame_equal(bench.features(close, vix, rate).iloc[:2000], short)


def test_a_run_resumes_where_it_stopped_and_rejects_invalid_probabilities(panel, tmp_path):
    calls = []

    def constant(cell):
        calls.append(cell.fold)
        return np.full(len(cell.test), 0.5)
    entry = bench.Entry("constant", constant)
    assert bench.run(tmp_path, panel, [entry], (0, 2)) == 2 and bench.load(tmp_path, panel, entry) is None
    assert bench.run(tmp_path, panel, [entry]) == 2 and len(calls) == 20
    assert bench.run(tmp_path, panel, [entry]) == 0 and len(calls) == 20
    pred = bench.load(tmp_path, panel, entry)
    assert pred is not None and set(pred["symbol"]) == set(SYMBOLS)
    with pytest.raises(ValueError, match="invalide"):
        bench.compute(tmp_path, panel, bench.Entry("faux", lambda c: np.full(len(c.test), 1.5)), "GC=F", 5)


def test_weighted_auc_matches_scikit_learn_with_ties():
    rng = np.random.default_rng(1)
    y, p, w = rng.integers(0, 2, 300), rng.integers(0, 20, 300) / 20, rng.integers(0, 3, (300, 5)).astype(float)
    got = bench.weighted_auc(y, p, w)
    assert np.allclose(got, [roc_auc_score(y, p, sample_weight=w[:, j]) for j in range(5)])


def test_report_sees_a_real_gain_and_nothing_in_noise(panel, tmp_path):
    def noise(seed):
        return lambda c: np.random.default_rng([seed, c.fold, c.horizon, len(c.asset.symbol)]).uniform(0.45, 0.55, len(c.test))

    def informed(c):
        return np.clip(noise(1)(c) + 0.05 * (c.up_te - 0.5), 0, 1)
    entries = [bench.Entry("logit", noise(2)), bench.Entry("lgbm", noise(3)), bench.Entry("bruit", noise(4), "logit", "A"),
               bench.Entry("signal", informed, "logit", "B")]
    bench.run(tmp_path, panel, entries)
    levels, gaps = bench.report(tmp_path, panel, entries, n_boot=300)
    assert levels.loc["signal", "auc"] > 0.7 and levels.loc["logit", "auc"] == pytest.approx(0.5, abs=0.03)
    assert gaps.set_index("modele")["verdict"].to_dict() == {"bruit": "sans avantage", "signal": "gardé"}
    assert ((gaps["low"] < gaps["gap"]) & (gaps["gap"] < gaps["high"])).all()


def test_holm_and_the_verdict_rule():
    assert np.allclose(bench.holm(np.array([0.01, 0.04, 0.03])), [0.03, 0.06, 0.06])
    up, down, flat = {"gap": 0.01, "p_holm": 0.01}, {"gap": -0.01, "p_holm": 0.01}, {"gap": 0.01, "p_holm": 0.5}
    assert bench.verdict(up, flat, (True, True), 1) == "gardé"
    assert bench.verdict(up, flat, (True, False), 1) == "sans avantage"
    assert bench.verdict(up, down, (True, True), 1) == "écarté"
    assert bench.verdict(flat, flat, (True, True), 1) == "sans avantage" and bench.verdict(flat, flat, (True, True), 11) == "écarté"


def test_crps_of_a_normal_matches_its_simulation():
    draws = np.random.default_rng(2).normal(0.3, 1.2, (2, 200_000))
    expected = np.abs(draws[0] - 1.0).mean() - 0.5 * np.abs(draws[0] - draws[1]).mean()
    assert bench.crps_normal(np.array([1.0]), np.array([0.3]), np.array([1.2]))[0] == pytest.approx(expected, abs=0.01)


def test_the_placebo_removes_direction_but_keeps_volatility_and_co_movement(panel):
    frame = panel.frame
    fake = bench.placebo(frame, seed=3)
    real_r, fake_r = (np.log(f[list(SYMBOLS)]).diff().dropna() for f in (frame, fake))
    assert np.allclose(real_r.abs(), fake_r.abs()) and np.allclose(real_r.prod(axis=1), fake_r.prod(axis=1))
    assert (np.sign(real_r) != np.sign(fake_r)).to_numpy().mean() == pytest.approx(0.5, abs=0.05)
    pd.testing.assert_series_equal(fake["^VIX"], frame["^VIX"])


def test_the_reference_entries_run_and_the_frequency_has_no_ranking(panel):
    from patrick.models.ml_entries import ENTRIES
    cell = panel.cell("GC=F", 5, 0)
    got = {e.name: e.run(cell) for e in ENTRIES}
    assert set(bench.REFERENCES) <= set(got) and np.ptp(got["frequence"]) == 0
    assert all(p.shape == cell.test.shape and p.min() >= 0 and p.max() <= 1 for p in got.values())
