"""Paquet 8 des 200 idées : PSI lissé et seuil propre par variable (A29), ADWIN (I23), chemin de Page-Hinkley (A28, D29), rupture de
la volatilité (I22), extrapolation (I24), ensemble conforme du jour (I48), réussite glissante avec bande binomiale (D28)."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from patrick.live import extrapolation
from patrick.tracking import live_record
from patrick.validation import conformal, drift, drift_policy


def _ar1(n, phi, seed):
    rng = np.random.default_rng(seed)
    x = np.empty(n)
    x[0] = rng.normal()
    for i in range(1, n):
        x[i] = phi * x[i - 1] + math.sqrt(1 - phi * phi) * rng.normal()
    return x


def test_smoothed_psi_stays_finite_and_near_zero_on_the_same_law():
    rng = np.random.default_rng(0)
    ref = drift.decile_reference(rng.normal(size=5000))
    same = drift.psi_from_reference(ref, rng.normal(size=5000), smoothing=drift.PSI_SMOOTHING)
    assert 0 <= same < 0.01
    # 30 lignes toutes dans le même bac : l'ancienne convention (1e-4 par bac vide) explose, le lissage reste borné
    lumped = np.full(30, 0.0)
    legacy = drift.psi_from_reference(ref, lumped)
    smoothed = drift.psi_from_reference(ref, lumped, smoothing=drift.PSI_SMOOTHING)
    assert np.isfinite(smoothed) and smoothed < legacy
    # les NaN sont ignorés avec le lissage
    assert np.isfinite(drift.psi_from_reference(ref, np.r_[rng.normal(size=50), np.nan], smoothing=drift.PSI_SMOOTHING))


def test_null_threshold_follows_persistence_and_never_goes_under_the_common_one():
    rng = np.random.default_rng(1)
    ref = drift.decile_reference(rng.normal(size=5000))
    assert drift.psi_null_threshold(ref, rng.normal(size=300), window=30) is None          # 10 fenêtres < 20
    iid = drift.psi_null_threshold(ref, rng.normal(size=20 * 500), window=500)
    assert iid == pytest.approx(drift.PSI_ALERT_THRESHOLD)                                   # plancher : 0,25
    persistent = drift.psi_null_threshold(ref, _ar1(3000, 0.99, 2), window=30)
    assert persistent is not None and persistent > 0.5                                        # 30 jours d'une variable lente


def test_adwin_stays_quiet_on_a_stable_rate_and_cuts_a_collapse():
    rng = np.random.default_rng(3)
    quiet = drift.adwin_test((rng.random(250) < 0.6).astype(int))
    assert quiet["drift_detected"] is False and quiet["cut"] is None and quiet["n"] == 250
    hits = np.r_[(rng.random(100) < 0.85).astype(int), (rng.random(100) < 0.15).astype(int)]
    res = drift.adwin_test(hits)
    assert res["drift_detected"] and 70 <= res["cut"] <= 130 and res["detected_at"] >= res["cut"]
    assert res["rate_before"] > res["rate_after"]
    # une hausse de la réussite n'est pas une dérive
    assert drift.adwin_test(hits[::-1])["drift_detected"] is False


def test_page_hinkley_path_ends_on_the_statistic_and_carries_its_threshold():
    rng = np.random.default_rng(4)
    hits = list((rng.random(80) < 0.6).astype(int))
    res = drift.page_hinkley_test(hits, return_path=True)
    assert len(res["path"]) == 80 and res["path"][-1] == pytest.approx(res["ph_value"])
    assert res["threshold"] == drift.PAGE_HINKLEY_LAMBDA and min(res["path"]) >= 0
    assert "path" not in drift.page_hinkley_test(hits)


def test_assess_uses_own_thresholds_and_reports_a_volatility_break():
    today = pd.Timestamp("2027-03-01").date()
    psis = [0.4] * 10
    common = drift_policy.assess(psis, "2027-02-28", [], 5, today)
    own = drift_policy.assess(psis, "2027-02-28", [], 5, today, thresholds=[0.6] * 10)
    assert common["data_level"] == "drift" and common["action"] == "watch"
    assert own["data_level"] == "stable" and own["own_thresholds"] and "seuil propre" in own["reason"]
    # un seuil propre ne descend jamais sous le seuil commun
    low = drift_policy.assess([0.2] * 10, "2027-02-28", [], 5, today, thresholds=[0.05] * 10)
    assert low["n_significant"] == 0
    after = {"break_date": "2027-01-10", "after_training": True, "level_before": 0.01, "level_after": 0.02, "trained_until": "2026-12-31"}
    out = drift_policy.assess(None, None, [], 5, today, rupture=after)
    assert out["action"] == "rupture" and out["action_label"] == drift_policy.ACTION_LABELS["rupture"] and "x2.00" in out["reason"]
    before = {**after, "after_training": False}
    assert drift_policy.assess(None, None, [], 5, today, rupture=before)["action"] == "unmeasured"


def test_assess_runs_adwin_next_to_page_hinkley_when_testable():
    rng = np.random.default_rng(5)
    hits = list((rng.random(drift_policy.MIN_INDEPENDENT_CALLS * 2) < 0.6).astype(int))
    out = drift_policy.assess(None, None, hits, 1, pd.Timestamp("2027-03-01").date())
    assert out["concept_testable"] and out["concept_drift_adwin"] is False


def test_structural_break_finds_a_volatility_jump_after_training():
    rng = np.random.default_rng(6)
    idx = pd.bdate_range("2024-01-01", "2026-12-31")
    half = len(idx) // 2
    r = np.r_[rng.normal(0, 0.005, half), rng.normal(0, 0.03, len(idx) - half)]
    close = pd.Series(100 * np.exp(np.cumsum(r)), index=idx)
    jump = idx[half]
    res = drift_policy.structural_break(close, trained_until=jump - pd.Timedelta(days=90))
    assert res is not None and res["n_breaks"] >= 1 and res["after_training"]
    assert abs((pd.Timestamp(res["break_date"]) - jump).days) < 60 and res["level_after"] > 3 * res["level_before"]
    later = drift_policy.structural_break(close, trained_until=idx[-1])
    assert later is not None and later["after_training"] is False
    assert drift_policy.structural_break(close.iloc[:20], trained_until=None) is None


def test_extrapolation_score_ranks_a_day_against_the_training_rows():
    rng = np.random.default_rng(7)
    X = rng.normal(size=(500, 4))
    score = extrapolation.domain_score_fn(X)
    assert score is not None
    centre, far = score(np.zeros(4)), score(np.full(4, 6.0))
    assert centre < 0.1 and far == 1.0
    assert extrapolation.is_extrapolation(far) and not extrapolation.is_extrapolation(centre)
    assert not extrapolation.is_extrapolation(None) and math.isnan(score(np.array([np.nan, 0, 0, 0])))
    assert extrapolation.domain_score_fn(X[:20]) is None                          # trop peu de lignes
    assert extrapolation.domain_score_fn(np.empty((0, 0))) is None


def test_live_conformal_set_says_no_call_for_an_uninformative_model():
    rng = np.random.default_rng(8)
    n = 400
    p_sharp = rng.choice([0.1, 0.9], n)
    y_sharp = (rng.random(n) < p_sharp).astype(int)
    assert conformal.live_set(0.9, p_sharp, y_sharp) == "up"
    assert conformal.live_set(0.1, p_sharp, y_sharp) == "down"
    p_flat = rng.uniform(0.45, 0.55, n)
    y_flat = (rng.random(n) < 0.5).astype(int)
    assert conformal.live_set(0.5, p_flat, y_flat) == "both"          # quantile 80 % des scores ≈ 0,53 : 0,47-0,53 → les deux
    assert conformal.live_set(0.6, p_flat[:10], y_flat[:10]) is None             # moins de 30 passés
    assert conformal.live_set(None, p_flat, y_flat) is None


def test_rolling_record_band_contains_the_rate_and_base_rate_is_the_up_share():
    rng = np.random.default_rng(9)
    hits = (rng.random(60) < 0.6).astype(int)
    ups = (rng.random(60) < 0.55).astype(int)
    rec = live_record.rolling_record(hits, ups, 20)
    assert rec["window"] == 20 and rec["rate"][18] is None and rec["rate"][19] is not None
    for i in range(19, 60):
        assert 0 <= rec["lo"][i] <= rec["rate"][i] <= rec["hi"][i] <= 1
        assert rec["base"][i] == pytest.approx(ups[i - 19:i + 1].mean(), abs=1e-4)
        assert rec["rate"][i] == pytest.approx(hits[i - 19:i + 1].mean(), abs=1e-4)
    # Wilson à 20 appels : ± ~0,2 autour de 0,5
    flat = live_record.rolling_record([1, 0] * 10, [1] * 20, 20)
    assert flat["hi"][-1] - flat["lo"][-1] == pytest.approx(0.4, abs=0.04)
    assert live_record.rolling_record([1, 0], [1, 1], 5)["rate"] == [None, None]


def test_measure_pool_returns_smoothed_psis_and_own_thresholds(conn):
    from patrick.live import drift_measure
    from patrick.tracking import db as trackdb

    rng = np.random.default_rng(10)
    n = 2000
    pool = pd.DataFrame({"slow": _ar1(n, 0.995, 11), "fast": rng.normal(size=n), "unref": rng.normal(size=n)},
                        index=pd.bdate_range("2015-01-01", periods=n))
    for feature in ("slow", "fast"):
        trackdb.save_drift_reference(conn, "^T", 5, feature, drift.decile_reference(pool[feature].iloc[:1000]))
    measured = drift_measure.measure_pool(conn, "^T", 5, pool, ["slow", "fast", "unref"], recent_window=30)
    assert measured is not None
    psi, thresholds = measured
    assert set(psi) == set(thresholds) == {"slow", "fast"}                 # sans référence : ni PSI ni seuil
    assert thresholds["slow"] > thresholds["fast"] >= drift.PSI_ALERT_THRESHOLD
    assert drift_measure.measure_pool(conn, "^T", 5, pool.iloc[:10], ["slow"], recent_window=30) is None
    assert drift_measure.measure_pool(conn, "^T", 5, pool, ["absent"], recent_window=30) is None
