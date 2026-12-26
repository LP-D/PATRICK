"""VO1, VO2, VO6 à VO12 : modèles de volatilité quotidienne, jugés sur des séries dont la réponse est connue."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.econometrics import har_extended as X
from patrick.econometrics import realized_garch as RG
from patrick.econometrics import realized_measures as RM
from patrick.econometrics import rough_vol as RV
from patrick.econometrics import score_driven as G
from patrick.econometrics import vol_combination as C
from patrick.econometrics.sample_size import SeriesTooShort

TRUE_RG = {"omega": 0.05, "beta": 0.6, "gamma": 0.35, "xi": -0.1, "phi": 1.0, "tau1": -0.05, "tau2": 0.1, "s2": 0.2}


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
def test_measures_recover_the_true_variance_and_split():
    ohlc, true = _ohlc(3000, steps=400)
    m = RM.daily_measures(ohlc)
    ratio = (m["session"] / true.reindex(m.index)).mean()
    assert ratio == pytest.approx(0.90, abs=0.03)          # 400 pas par jour : l'amplitude observée est trop courte, -10 % attendus (Garman et Klass 1980)
    assert (m["overnight"] / true.reindex(m.index)).mean() == pytest.approx(0.16, abs=0.02)
    assert m["down"].sum() == pytest.approx(m["up"].sum(), rel=0.08)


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


# ---------------------------------------------------------------- VO1
def test_realized_garch_recovers_its_parameters():
    d = RG.simulate_realized_garch(4000, TRUE_RG, seed=3)
    fit = RG.fit_realized_garch(d["r"], d["x"])
    assert fit["converged"]
    for name, tol in (("beta", 0.05), ("gamma", 0.05), ("phi", 0.08), ("tau2", 0.03), ("s2", 0.02)):
        assert fit["params"][name] == pytest.approx(TRUE_RG[name], abs=tol), name
    assert np.corrcoef(np.log(fit["variance"]), np.log(d["h"]))[0, 1] > 0.98


def test_realized_garch_forecast_is_causal_and_close_to_truth():
    d = RG.simulate_realized_garch(1500, TRUE_RG, seed=4)
    f = RG.realized_garch_forecasts(d["r"], d["x"], 1000, 250)["var"]
    assert np.corrcoef(np.log(f), np.log(d["h"].reindex(f.index)))[0, 1] > 0.97
    changed = d.copy()
    changed.iloc[1101:] *= 3
    g = RG.realized_garch_forecasts(changed["r"], changed["x"], 1000, 250)["var"]
    pd.testing.assert_series_equal(f.iloc[:102], g.iloc[:102])


def test_realized_garch_degenerate_inputs():
    idx = pd.bdate_range("2010-01-04", periods=400)
    with pytest.raises(ValueError, match="constante"):
        RG.fit_realized_garch(pd.Series(0.01, index=idx), pd.Series(1e-4, index=idx))
    with pytest.raises(SeriesTooShort):
        RG.fit_realized_garch(pd.Series(0.01, index=idx[:50]), pd.Series(1e-4, index=idx[:50]))
    with pytest.raises(ValueError, match="beta"):
        RG.simulate_realized_garch(10, {**TRUE_RG, "beta": 0.9})


# ---------------------------------------------------------------- VO2
def test_gas_recovers_its_parameters():
    fit = G.fit_gas_t(G.simulate_gas_t(5000, 0.2, 0.08, 0.97, 6.0, seed=1))
    assert fit["params"]["alpha"] == pytest.approx(0.08, abs=0.025)
    assert fit["params"]["beta"] == pytest.approx(0.97, abs=0.015)
    assert fit["params"]["nu"] == pytest.approx(6.0, abs=1.5)


def test_gas_moves_less_than_garch_after_an_isolated_jump():
    r = G.simulate_gas_t(1200, 0.0, 0.08, 0.97, 6.0, seed=2)
    r.iloc[1100] = 0.15                                                          # 15 écarts-types
    f = G.gas_t_forecasts(r, 1000, 250)["var"]
    before, after = f.loc[r.index[1100]], f.loc[r.index[1101]]
    assert after / before < np.exp(0.08 * 1.1 * 8.5)                               # borne du score : alpha fois nu environ
    with pytest.raises(ValueError, match="constante"):
        G.fit_gas_t(pd.Series(0.0, index=r.index))
    with pytest.raises(SeriesTooShort):
        G.fit_gas_t(r.iloc[:100])


# ---------------------------------------------------------------- VO7, VO11, VO12
def test_overnight_and_session_add_up_and_continuous_markets_are_refused(measures):
    f = X.overnight_session_forecasts(measures, 500, 250)
    assert np.allclose(f["overnight"] + f["session"], f["var"])
    assert (f["overnight"] / f["var"]).mean() == pytest.approx(0.16 / 1.16, abs=0.06)
    with pytest.raises(ValueError, match="nuit"):
        X.overnight_session_forecasts(RM.daily_measures(_ohlc(800, night=0.0)[0]), 500, 250)


def test_calendar_effect_is_recovered(measures):
    days = measures.index[10::20]
    m = measures.copy()
    m.loc[days, "total"] *= 1.8
    effect = X.event_effect(m, {"emploi": days})
    assert effect["emploi"]["multiplier"] == pytest.approx(1.8, rel=0.15)
    assert effect["emploi_veille"]["p"] > 0.01
    plain, cal = X.har_variant_forecasts(m, "har", 500, 250), X.calendar_har_forecasts(m, {"emploi": days}, 500, 250)
    loss = C.qlike_table(m["total"], {"plain": plain, "cal": cal}).mean()
    assert loss["cal"] < loss["plain"]
    with pytest.raises(ValueError, match="10 annonces"):
        X.calendar_har_forecasts(m, {"rare": days[:3]}, 500, 250)


def test_event_on_a_closed_day_moves_to_the_next_session():
    idx = pd.bdate_range("2024-01-01", periods=10)
    d = X.event_dummies(idx, {"e": pd.DatetimeIndex(["2024-01-06"])})               # un samedi
    assert d["e"].idxmax() == pd.Timestamp("2024-01-08") and d["e_veille"].idxmax() == pd.Timestamp("2024-01-05")


# ---------------------------------------------------------------- VO8
@pytest.mark.parametrize("horizon", [1, 5])
def test_rough_kernel_is_the_exact_gaussian_forecast(horizon):
    """Comparé à l'espérance conditionnelle calculée directement sur la covariance du mouvement brownien fractionnaire, accroissements depuis x_0."""
    h, m = 0.14, 12
    t = np.arange(1, m + horizon, dtype=float)
    cov = 0.5 * (t[:, None] ** (2 * h) + t[None, :] ** (2 * h) - np.abs(t[:, None] - t[None, :]) ** (2 * h))
    beta = np.linalg.solve(cov[:m - 1, :m - 1], cov[:m - 1, -1])                       # poids de x_1..x_{m-1}, x_0 = 0
    w = RV.kernel(h, horizon, m)
    assert np.allclose(w[:-1][::-1], beta)
    assert w.sum() == pytest.approx(1.0)


def test_rough_recovers_hurst_and_beats_the_last_value():
    x = RV.simulate_fbm(5000, 0.15, seed=1) * 0.5
    assert RV.hurst_variogram(x) == pytest.approx(0.15, abs=0.03)
    assert RV.fit_hurst(x) == pytest.approx(0.15, abs=0.04)
    v = pd.Series(np.exp(x - 9), index=pd.bdate_range("2005-01-03", periods=len(x)))
    f = RV.rough_forecasts(v, 2000, 1000)
    err = np.log(v).reindex(f.index) - np.log(f["var"])
    naive = np.log(v).diff().reindex(f.index)
    assert err.std() < naive.std()
    changed = v.copy()
    changed.iloc[2501:] *= 5
    assert np.allclose(f["var"].iloc[:502], RV.rough_forecasts(changed, 2000, 1000)["var"].iloc[:502])


def test_rough_degenerate_inputs():
    with pytest.raises(ValueError, match="constante"):
        RV.fit_hurst(np.ones(800))
    with pytest.raises(ValueError, match="trop courte"):
        RV.fit_hurst(np.arange(100.0))
    with pytest.raises(ValueError, match="H doit"):
        RV.kernel(0.6)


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
