"""VO13 à VO16 : prime de variance, pente du VIX, sourire SVI et densité neutre au risque."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from scipy.stats import lognorm, norm

from patrick.econometrics import option_smile as O
from patrick.econometrics import variance_premium as VP
from patrick.econometrics.sample_size import SeriesTooShort

TRUE: O.SviParams = {"a": 0.005, "b": 0.08, "rho": -0.6, "m": 0.02, "s": 0.12}


def _chain(w_of_k, forward=100.0, discount=0.98, maturity=0.25, strikes=None):
    strikes = np.arange(70, 135, 5.0) if strikes is None else strikes
    k = np.log(strikes / forward)
    call = O.black_call(k, w_of_k(k)) * forward * discount
    put = call - discount * (forward - strikes)
    return pd.concat([pd.DataFrame({"maturity": maturity, "strike": strikes, "type": t, "price": p}) for t, p in (("C", call), ("P", put))])


def test_chain_file_parity_and_implied_variance(tmp_path):
    path = tmp_path / "chaine.csv"
    _chain(lambda k: O.svi(k, TRUE)).assign(note="x").to_csv(path, index=False)
    chain = O.read_chain(path)
    forward, discount = O.forward_and_discount(chain)
    assert forward == pytest.approx(100.0) and discount == pytest.approx(0.98)
    sm = O.smile(chain)
    assert np.allclose(sm["w"], O.svi(sm["k"], TRUE), rtol=1e-4)
    pd.DataFrame({"strike": [1]}).to_csv(path, index=False)
    with pytest.raises(ValueError, match="Colonnes absentes"):
        O.read_chain(path)


def test_svi_recovers_its_parameters_without_arbitrage():
    k = np.linspace(-0.4, 0.3, 15)
    fit = O.fit_svi(k, O.svi(k, TRUE))
    assert fit["rmse"] < 1e-5 and fit["arbitrage_free"]
    for name in ("b", "rho", "m", "s"):
        assert fit["params"][name] == pytest.approx(TRUE[name], abs=0.01), name


def test_known_butterfly_arbitrage_is_detected_and_repaired():
    """Exemple d'Axel Vogt (Gatheral et Jacquier 2014, 3.1) : sourire lisse, densité négative."""
    bad: O.SviParams = {"a": -0.0410, "b": 0.1331, "rho": 0.3060, "m": 0.3586, "s": 0.4153}
    k = np.linspace(-1.2, 1.2, 25)
    assert O.butterfly_g(k, bad).min() < 0
    assert O.fit_svi(k, O.svi(k, bad))["min_g"] > O.butterfly_g(np.linspace(-1.5, 1.5, 300), bad).min()


def test_calendar_violation_is_reported():
    lower: O.SviParams = {**TRUE, "a": 0.001}
    assert O.calendar_violations({0.25: lower, 0.5: TRUE}) == []
    found = O.calendar_violations({0.25: TRUE, 0.5: lower})
    assert found[0]["short"] == 0.25 and found[0]["gap"] == pytest.approx(-0.004)


def test_density_of_a_flat_smile_is_lognormal():
    k, sd = np.linspace(-0.3, 0.3, 13), 0.1
    d = O.risk_neutral_density(k, np.full(13, sd ** 2), 100.0)
    true = lognorm(s=sd, scale=100 * np.exp(-sd ** 2 / 2))
    assert d["mass"] == pytest.approx(1.0, abs=1e-3) and d["mean"] == pytest.approx(100.0, abs=0.05)
    assert np.allclose(d["density"], true.pdf(d["strikes"]), atol=2e-4)
    assert d["quantiles"][0.05] == pytest.approx(true.ppf(0.05), abs=0.1)


def test_density_of_a_mixture_keeps_its_left_tail():
    """Prix issus d'un mélange de deux lognormales, hors de la famille SVI : quantiles à moins de 2 % près."""
    strikes, parts = np.arange(50, 145, 5.0), ((0.8, 104.0, 0.08), (0.2, 84.0, 0.2))
    call = sum(p * f * O.black_call(np.log(strikes / f), np.full(len(strikes), s * s)) for p, f, s in parts)
    d = O.risk_neutral_density(np.log(strikes / 100), O.total_variance(np.log(strikes / 100), call / 100), 100.0)

    def cdf(x):
        return sum(p * norm.cdf(np.log(x / f) / s + s / 2) for p, f, s in parts)

    assert cdf(d["quantiles"][0.05]) == pytest.approx(0.05, abs=0.02) and cdf(d["quantiles"][0.5]) == pytest.approx(0.5, abs=0.04)
    assert d["skew"] < -0.5


def test_unusable_maturity_is_reported_not_hidden():
    good, bad = _chain(lambda k: O.svi(k, TRUE)), _chain(lambda k: O.svi(k, TRUE), maturity=0.5, strikes=np.array([95.0, 100, 105, 110]))
    out = O.analyse_chain(pd.concat([good, bad]))["maturities"]
    assert out[0.25]["error"] is None and "Trop peu de strikes" in out[0.5]["error"]
    with pytest.raises(ValueError, match="strikes"):
        O.fit_svi([0.0] * 8, [0.04] * 8)


# ---------------------------------------------------------------- VO13
def _market(n=2600, vol=0.16, seed=0):
    r = np.random.default_rng(seed).standard_normal(n) * vol / np.sqrt(252)
    return pd.Series(100 * np.exp(np.cumsum(r)), index=pd.bdate_range("2010-01-04", periods=n))


def test_variance_swap_recovers_a_known_premium():
    p = _market()
    c = VP.variance_swap_returns(p, pd.Series(20.0, index=p.index))
    out = VP.premium_summary(c)
    assert out["mean"] == pytest.approx(1 - 0.16 ** 2 / 0.2 ** 2, abs=0.05) and out["ci95"][0] > 0.2
    fair = VP.premium_summary(VP.variance_swap_returns(p, pd.Series(16.0, index=p.index)))
    assert fair["ci95"][0] < 0.03
    costly = VP.variance_swap_returns(p, pd.Series(20.0, index=p.index), cost_vol_points=1.0)
    assert np.allclose(c["short_return"] - costly["short_return"], 1 - 0.95 ** 2)
    assert (np.diff(p.index.get_indexer(c.index)) == 21).all()
    with pytest.raises(SeriesTooShort):
        VP.variance_swap_returns(p.iloc[:100], pd.Series(20.0, index=p.index))


# ---------------------------------------------------------------- VO14
def test_event_study_finds_a_planted_effect_and_counts_episodes():
    rng, n = np.random.default_rng(1), 3000
    active = np.zeros(n, dtype=bool)
    for s in range(100, 2900, 200):
        active[s:s + 20] = True
    r = 0.01 * rng.standard_normal(n)
    r[2:] += 0.006 * active[:-2]                                                 # effet sur t+2 : le lendemain de la prise de position
    idx = pd.bdate_range("2010-01-04", periods=n)
    out = VP.signal_event_study(pd.Series(active, index=idx), pd.Series(np.exp(np.cumsum(r)), index=idx), horizons=(1,), reps=300)
    assert out["n_episodes"] == 14 and out["rows"][0]["gap"] == pytest.approx(0.006, abs=0.002) and out["rows"][0]["pvalue"] < 0.02
    first = VP.signal_event_study(pd.Series(active, index=idx), pd.Series(np.exp(np.cumsum(r)), index=idx), horizons=(1,), first_day_only=True, reps=50)
    assert first["rows"][0]["n"] == 14
    with pytest.raises(ValueError, match="impossible"):
        VP.signal_event_study(pd.Series(False, index=idx), pd.Series(np.exp(np.cumsum(r)), index=idx))
