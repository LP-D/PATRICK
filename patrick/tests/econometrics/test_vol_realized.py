"""Mesures de variance quotidiennes, HAR étendus, combinaison et MCS par classe, jugés sur des séries dont la réponse est connue."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.econometrics import har_extended as X
from patrick.econometrics import realized_measures as RM
from patrick.econometrics import vol_combination as C
from patrick.econometrics.sample_size import SeriesTooShort


def _ohlc(n=1500, seed=0, night=0.4, steps=60, down_vol=1.0):
    """Barres issues d'un vrai trajet intrajournalier ; `night` : écart-type de l'écart d'ouverture rapporté à celui de la séance."""
    rng = np.random.default_rng(seed)
    log_s = np.zeros(n)
    for t in range(1, n):
        log_s[t] = 0.95 * log_s[t - 1] + 0.15 * rng.standard_normal()
    sigma = 0.01 * np.exp(log_s)
    dz = rng.standard_normal((n, steps)) * (sigma / np.sqrt(steps))[:, None]
    dz = np.where(dz < 0, dz * down_vol, dz)
    path = np.concatenate([np.zeros((n, 1)), np.cumsum(dz, axis=1)], axis=1)
    gap = rng.standard_normal(n) * sigma * night
    close = np.cumsum(gap + path[:, -1])
    open_ = close - path[:, -1]
    idx = pd.bdate_range("2010-01-04", periods=n)
    df = pd.DataFrame({"Open": open_, "High": open_ + path.max(axis=1), "Low": open_ + path.min(axis=1), "Close": close}, index=idx)
    return np.exp(df) * 100, pd.Series(sigma ** 2, index=idx)


@pytest.fixture(scope="module")
def measures():
    return RM.daily_measures(_ohlc()[0])


# ---------------------------------------------------------------- mesures
def test_measures_recover_the_true_variance():
    ohlc, true = _ohlc(3000, steps=400)
    m = RM.daily_measures(ohlc)
    ratio = (m["session"] / true.reindex(m.index)).mean()
    assert ratio == pytest.approx(0.90, abs=0.03)          # 400 pas par jour : l'amplitude observée est trop courte, -10 % attendus (Garman et Klass 1980)
    assert (m["overnight"] / true.reindex(m.index)).mean() == pytest.approx(0.16, abs=0.02)


def test_measures_drop_flat_bars_and_reject_bad_input():
    ohlc, _ = _ohlc(400)
    ohlc.iloc[200] = ohlc["Close"].iloc[200]
    ohlc.loc[ohlc.index[300], "Low"] *= 0.5                                       # plus bas faux, isolé
    ohlc.iloc[350:] *= 4.0                                                       # division du titre mal ajustée : un faux écart d'ouverture
    kept = RM.daily_measures(ohlc).index
    assert not kept.isin(ohlc.index[[200, 300, 350]]).any() and len(kept) == 396
    with pytest.raises(ValueError, match="Colonnes absentes"):
        RM.daily_measures(ohlc.drop(columns="High"))
    with pytest.raises(SeriesTooShort):
        RM.daily_measures(ohlc.iloc[:50])


@pytest.mark.parametrize("variant", X.VARIANTS)
def test_har_forecasts_never_read_the_future(measures, variant):
    full = X.har_variant_forecasts(measures, variant, 500, 250)
    changed = measures.copy()
    changed.iloc[901:] *= 7.0
    again = X.har_variant_forecasts(changed, variant, 500, 250)
    day = measures.index[901]                                                    # sa prévision ne dépend que des jours d'avant
    pd.testing.assert_series_equal(full.loc[:day], again.loc[:day])
    assert not np.allclose(full.iloc[-50:], again.iloc[-50:])


def test_har_beats_a_constant_on_persistent_volatility(measures):
    f = X.har_variant_forecasts(measures, "har", 500, 250)
    p = measures["total"].reindex(f.index)
    losses = C.qlike_table(p, {"har": f, "const": pd.Series(measures["total"].iloc[:500].mean(), index=f.index)}).mean()
    assert losses["har"] < losses["const"]


def test_constant_variance_and_unknown_variant_are_refused(measures):
    with pytest.raises(ValueError, match="constante"):
        RM.ols_log_forecasts(pd.Series(1e-4, index=measures.index), X.design(measures), 500, 250)
    with pytest.raises(ValueError, match="variante inconnue"):
        X.design(measures, "harx")
    with pytest.raises(ValueError, match="trop courte"):
        X.har_variant_forecasts(measures.iloc[:300], "har", 500, 250)


def test_rescale_uses_only_the_past(measures):
    r2 = measures["ret"] ** 2
    f = pd.Series(1.0, index=measures.index[500:])
    out = RM.rescale_to_target(f, r2 * 0.5, r2, 100)
    assert np.allclose(out, 2.0)
    late = r2.copy()
    late.iloc[1000:] *= 9
    assert np.allclose(RM.rescale_to_target(f, r2 * 0.5, late, 100).iloc[:400], 2.0)


# ---------------------------------------------------------------- nuit, annonces
def test_night_regressors_help_when_the_night_leads_and_continuous_markets_are_refused(measures):
    m = measures.copy()
    lead = m["overnight"].rolling(5).mean().shift(1).bfill()
    m["session"] = 20 * lead * np.exp(0.2 * np.random.default_rng(0).standard_normal(len(m)))       # la séance suit la nuit des 5 jours d'avant
    m["total"] = m["session"] + m["overnight"]
    f = X.night_har_forecasts(m, 500, 250)
    loss = C.qlike_table(m["total"], {"nuit": f, "har": X.har_variant_forecasts(m, "har", 500, 250)}).mean()
    assert loss["nuit"] < loss["har"]
    later = m.copy()
    later.iloc[901:] *= 7.0
    pd.testing.assert_series_equal(f.loc[:m.index[901]], X.night_har_forecasts(later, 500, 250).loc[:m.index[901]])
    with pytest.raises(ValueError, match="nuit"):
        X.night_har_forecasts(RM.daily_measures(_ohlc(800, night=0.0)[0]), 500, 250)


def test_calendar_effect_is_recovered(measures):
    days = measures.index[10::20]
    m = measures.copy()
    m.loc[days, "total"] *= 1.8
    effect = X.event_effect(m, {"emploi": days})
    assert effect["emploi"]["multiplier"] == pytest.approx(1.8, rel=0.15)
    assert effect["emploi_veille"]["p"] > 0.01


def test_event_on_a_closed_day_moves_to_the_next_session():
    idx = pd.bdate_range("2024-01-01", periods=10)
    d = X.event_dummies(idx, {"e": pd.DatetimeIndex(["2024-01-06"])})               # un samedi
    assert d["e"].idxmax() == pd.Timestamp("2024-01-08") and d["e_veille"].idxmax() == pd.Timestamp("2024-01-05")


# ---------------------------------------------------------------- VO9, VO10
def _forecasts(n=1500, seed=0):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2010-01-04", periods=n)
    h = pd.Series(1e-4 * np.exp(np.sin(np.arange(n) / 50)), index=idx)
    p = h * rng.chisquare(5, n) / 5
    good, bad = h * np.exp(0.05 * rng.standard_normal(n)), h * np.exp(0.9 * rng.standard_normal(n))
    return p, pd.DataFrame({"good": good, "bad": bad, "const": h.mean()})


def test_combination_finds_the_good_forecast():
    p, f = _forecasts()
    out = C.combine_forecasts(p, f)
    assert out["weights"]["good"].iloc[-1] > 0.9
    assert np.allclose(out["weights"].sum(axis=1), 1.0) and (out["weights"] >= 0).all().all()
    loss = C.qlike_table(p, {"c": out["combined"], "e": out["equal"]}).mean()
    assert loss["c"] < loss["e"]
    p2 = p.copy()
    p2.iloc[800:] *= 10
    again = C.combine_forecasts(p2, f)["combined"]
    pd.testing.assert_series_equal(out["combined"].iloc[:300], again.iloc[:300])
    with pytest.raises(ValueError, match="deux prévisions"):
        C.combine_forecasts(p, f[["good"]])
    with pytest.raises(ValueError, match="Trop peu"):
        C.combine_forecasts(p.iloc[:200], f)


def test_class_mcs_keeps_the_good_model_and_drops_the_bad_one():
    losses, classes = {}, {}
    for i in range(4):
        p, f = _forecasts(seed=i)
        losses[f"a{i}"] = C.qlike_table(p, {k: f[k] for k in f})
        classes[f"a{i}"] = "x" if i < 2 else "y"
    out = C.mcs_by_class(losses, classes, reps=300)
    assert set(out) == {"x", "y"}
    for res in out.values():
        assert "good" in res["included"] and "bad" not in res["included"]
    with pytest.raises(ValueError, match="50 dates"):
        C.mcs_by_class({k: v.iloc[:20] for k, v in losses.items()}, classes)


def test_the_combination_beside_the_har_forecasts_tomorrow_from_the_past_only():
    """RP24 : la séance fictive ajoutée au bout ne change rien ; la dernière date jugée est une vraie séance."""
    ohlc = _ohlc(1600)[0]
    full, cut = C.beside_har(ohlc, night=True), C.beside_har(ohlc.iloc[:-1], night=False)
    assert full["as_of"] == ohlc.index[-1].strftime("%Y-%m-%d") and set(full["weights"]) >= {"har", "lhar", "garch"} and "night" not in cut["weights"]
    assert sum(full["weights"].values()) == pytest.approx(1) and full["gain"] == pytest.approx(1 - full["qlike"]["combined"] / full["qlike"]["har"])
    m = RM.daily_measures(ohlc)
    assert cut["sigma"]["har"] == pytest.approx(float(np.sqrt(X.har_variant_forecasts(m, "har", 1000, 250).iloc[-1])), rel=1e-9)      # prévision de la dernière vraie séance
