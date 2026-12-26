"""Lot 8 des 200 idées quant (26/12/2026) : exécution d'une trajectoire de poids, tendance, valeur relative, saisonnalité, combinaison, contrôle,
exécution. Chaque stratégie : aucune information future (résultat inchangé quand on tronque les cours) et un cas dont la réponse est connue."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from patrick.strategylab import (
    backtest,
    combine,
    control,
    data,
    execution,
    relative_value,
    seasonal,
    weight_path,
)
from patrick.strategylab import trend_factors as tf

COSTS = backtest.Costs(commission=0.001, slippage=0.0005, borrow=0.01, cash_rate=0.02, financing_spread=0.01)
FREE = backtest.Costs(commission=0, slippage=0, borrow=0, cash_rate=0, financing_spread=0)


def _closes(k: int = 12, n: int = 1500, seed: int = 0, common: float = 0.6) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    r = 0.0002 + 0.01 * (common * rng.standard_normal((n, 1)) + math.sqrt(1 - common ** 2) * rng.standard_normal((n, k)))
    return pd.DataFrame(100 * np.exp(np.cumsum(r, axis=0)), index=pd.bdate_range("2010-01-04", periods=n), columns=[f"A{i}" for i in range(k)])


def _market(close: pd.DataFrame):
    frames = {c: pd.DataFrame({"open": close[c].shift(1).fillna(close[c]), "high": close[c], "low": close[c], "close": close[c], "volume": 1e6}) for c in close}
    return data.build_market(list(close), [], data.PriceBook(frames, allow_yahoo=False))[0]


# ------------------------------------------------------------------ moteur de poids
def test_weight_path_matches_the_engine():
    close = _closes(3, 600)
    m = _market(close)
    start, end = close.index[100], close.index[-1]
    ref = backtest.run(m, backtest.Strategy(rebalance="monthly"), COSTS, start, end)
    rebal = backtest._calendar_mask(m.index, "monthly")
    due = np.append(rebal[1:], False)                                    # décidé la veille du jour de rééquilibrage du moteur
    due[99] = True
    w = pd.DataFrame(1 / 3, index=m.index, columns=list(close)).where(pd.Series(due, index=m.index))
    ours = weight_path.simulate(m, w, COSTS, start, end)
    np.testing.assert_allclose(ours["ret"].iloc[1:], ref.daily["ret"].iloc[1:], atol=1e-12)
    np.testing.assert_allclose(ours["ret"].iloc[0], ref.daily["ret"].iloc[0], atol=1e-12)
    np.testing.assert_allclose(ours["net"], ref.daily["net"], atol=1e-12)


def test_weight_path_by_hand():
    idx = pd.bdate_range("2020-01-01", periods=30)
    close = pd.DataFrame({"A": [100.0, 100, 110, 121] + [121.0] * 26}, index=idx)
    w = pd.DataFrame(np.nan, index=idx, columns=["A"])
    w.iloc[0], w.iloc[2] = 1.0, 0.0                                      # achat à la clôture 1, vente à la clôture 3
    out = weight_path.simulate(_market(close), w, backtest.Costs(commission=0.01, slippage=0, cash_rate=0, borrow=0), idx[0], idx[-1])
    assert out["ret"].iloc[0] == 0
    assert out["ret"].iloc[1] == pytest.approx(-0.01)                    # 1 % de frais sur 100 % acheté, payé en liquidités
    total = (1 + out["ret"]).prod()
    assert total == pytest.approx((1.21 - 0.01) - 1.21 * 0.01)
    assert out["net"].iloc[-1] == pytest.approx(0)
    with pytest.raises(backtest.BacktestError):
        weight_path.simulate(_market(close), w, FREE, idx[0], idx[-1], lag=0)


def test_band_trades_to_the_edge():
    idx = pd.bdate_range("2020-01-01", periods=40)
    close = pd.DataFrame({"A": [100.0] * 5 + [200.0] * 35, "B": 100.0}, index=idx)
    w = pd.DataFrame(0.5, index=idx, columns=["A", "B"])
    out = weight_path.simulate(_market(close), w, FREE, idx[0], idx[-1], band=0.05)
    assert out["turnover"].iloc[1] == pytest.approx(0.9)                 # de 0 au bord 0,45, deux fois
    drift = 0.9 / (0.9 + 0.45 + 0.1)
    assert out["turnover"].iloc[5] == pytest.approx((drift - 0.55) + (0.45 - 0.45 / 1.45), abs=1e-9)
    assert out["turnover"].iloc[6:].abs().max() < 1e-12


# ------------------------------------------------------------------ aucune information future
_WIDE = 1 + 0.01 * np.random.default_rng(5).random((1500, 12))
STRATEGIES = {
    "SX1": lambda c: tf.time_series_momentum(c),
    "SX1_long": lambda c: tf.time_series_momentum(c, long_only=True),
    "SX2": lambda c: tf.constant_volatility(tf.sorted_portfolio(tf.momentum_score(c)), c),
    "SX3": lambda c: tf.sorted_portfolio(tf.residual_momentum_score(c, c.pct_change(fill_method=None).mean(axis=1))),
    "SX4": lambda c: relative_value.reversal_weights(c, spread=relative_value.corwin_schultz(c * _WIDE[:len(c)], c / _WIDE[:len(c)], c)),
    "SX5": lambda c: relative_value.pairs_weights(c, {("A0", "A1"): relative_value.kalman_pair(c, "A0", "A1")}),
    "SX5_ref": lambda c: relative_value.pairs_weights(c, {("A0", "A1"): relative_value.rolling_pair(c, "A0", "A1")}),
    "SX6": lambda c: relative_value.pairs_weights(c, {("A0", "A1"): relative_value.ou_pair(c, "A0", "A1")}),
    "SX7": lambda c: relative_value.pca_residual_weights(c, factors=2),
    "SX9": lambda c: tf.low_beta_weights(c, c.pct_change(fill_method=None).mean(axis=1)),
    "SX12": lambda c: seasonal.same_month_weights(c.iloc[::1], 0.3),
    "SX13": lambda c: combine.risk_budget_weights(c.pct_change(fill_method=None).fillna(0.0)),
    "SX14": lambda c: combine.own_trend_weights(c.pct_change(fill_method=None).fillna(0.0)),
    "SX22": lambda c: execution.partial_trading([tf.trend_signal(c, 63), tf.trend_signal(c, 252)], [0.02, 0.005], 100.0),
}


def _cointegrated_closes() -> pd.DataFrame:
    c = _closes()
    rng = np.random.default_rng(9)
    x = np.zeros(len(c))
    for t in range(1, len(c)):
        x[t] = 0.93 * x[t - 1] + 0.01 * rng.standard_normal()
    return c.assign(A0=c["A1"] * np.exp(x))


@pytest.mark.parametrize("name", list(STRATEGIES))
def test_no_future_information(name):
    close = _cointegrated_closes()
    if name == "SX12":
        close.index = pd.bdate_range("2004-01-01", periods=len(close), freq="3B")
    full = STRATEGIES[name](close)
    assert full.fillna(0).abs().to_numpy().sum() > 0, "la stratégie ne prend jamais position : le test ne dirait rien"
    for cut in (1203, 1377):
        part = STRATEGIES[name](close.iloc[:cut])
        # la dernière séance d'une série n'est pas encore une fin de période connue : comparée seulement là où une décision existe
        pd.testing.assert_frame_equal(part.iloc[:-1], full.iloc[:cut - 1], check_freq=False, atol=1e-9, rtol=1e-7)


# ------------------------------------------------------------------ tendance et facteurs
def test_trend_signal_sign_size_and_gross():
    idx = pd.bdate_range("2015-01-01", periods=600)
    rng = np.random.default_rng(1)
    up = 100 * np.exp(np.cumsum(0.002 + 0.005 * rng.standard_normal(600)))
    down = 100 * np.exp(np.cumsum(-0.002 + 0.010 * rng.standard_normal(600)))
    c = pd.DataFrame({"U": up, "D": down}, index=idx)
    w = tf.time_series_momentum(c).dropna().iloc[-1]
    assert w["U"] > 0 > w["D"]
    assert w.abs().sum() <= 2 + 1e-12
    lo = tf.time_series_momentum(c, long_only=True).dropna().iloc[-1]
    assert lo["D"] == 0
    assert 0 < lo["U"] <= 1
    assert tf.trend_signal(c, 252).abs().max().max() <= 1


def test_constant_volatility_targets_its_own_volatility():
    rng = np.random.default_rng(2)
    vol = np.repeat([0.005, 0.02], 1000)
    r = pd.DataFrame(rng.standard_normal((2000, 1)) * vol[:, None], columns=["A"], index=pd.bdate_range("2010-01-01", periods=2000))
    close = 100 * (1 + r).cumprod()
    w = tf.constant_volatility(pd.DataFrame(1.0, index=r.index, columns=["A"]), close, target=0.12)
    out = weight_path.quick_returns(w, r, 0.0)
    assert out.iloc[400:1000].std() * math.sqrt(252) == pytest.approx(0.12, rel=0.1)
    assert out.iloc[1300:].std() * math.sqrt(252) == pytest.approx(0.12, rel=0.1)


def test_residual_momentum_ignores_the_market_part():
    n, rng = 900, np.random.default_rng(3)
    mk = pd.Series(0.002 + 0.01 * rng.standard_normal(n), index=pd.bdate_range("2012-01-02", periods=n))
    beta = np.array([2.0, 0.2, 1.0, 1.0])
    drift = np.array([0.0, 0.0, 0.0, 0.0010])                             # D : seul gain propre ; A : gain dû au seul bêta
    r = mk.to_numpy()[:, None] * beta + drift * np.r_[np.zeros(500), np.ones(400)][:, None] + 0.004 * rng.standard_normal((n, 4))
    close = pd.DataFrame(100 * np.cumprod(1 + r, axis=0), index=mk.index, columns=list("ABCD"))
    assert tf.momentum_score(close).iloc[-1].idxmax() == "A"
    assert tf.residual_momentum_score(close, mk).iloc[-1].idxmax() == "D"


def test_low_beta_weights_prefer_low_beta():
    n, rng = 700, np.random.default_rng(4)
    mk = pd.Series(0.01 * rng.standard_normal(n), index=pd.bdate_range("2012-01-02", periods=n))
    r = mk.to_numpy()[:, None] * np.array([0.3, 0.7, 1.2, 1.8]) + 0.002 * rng.standard_normal((n, 4))
    w = tf.low_beta_weights(pd.DataFrame(100 * np.cumprod(1 + r, axis=0), index=mk.index, columns=list("ABCD")), mk).dropna().iloc[-1]
    np.testing.assert_allclose(w.to_numpy(), [0.75, 0.25, 0, 0], atol=1e-12)   # rangs 1 et 2, milieu 2,5


# ------------------------------------------------------------------ valeur relative
def test_corwin_schultz_recovers_the_spread():
    """Cours en séance simulé (390 pas), échangé alternativement au prix acheteur ou vendeur : l'écart estimé suit l'écart vrai."""
    rng = np.random.default_rng(30)
    days, steps = 1200, 390
    mid = np.exp(np.cumsum(0.01 / math.sqrt(steps) * rng.standard_normal(days * steps))).reshape(days, steps)
    side = rng.choice([-0.5, 0.5], size=(days, steps))
    cols = {}
    for true in (0.001, 0.01, 0.03):
        px = mid * (1 + true * side)
        cols[true] = (px.max(axis=1), px.min(axis=1), px[:, -1])
    h, lo, c = (pd.DataFrame({k: v[i] for k, v in cols.items()}) for i in range(3))
    got = relative_value.corwin_schultz(h, lo, c, window=1000).iloc[-1]
    assert got[0.001] < got[0.01] < got[0.03]
    assert got[0.03] == pytest.approx(0.03, rel=0.25)


def test_kalman_recovers_a_moving_hedge_ratio():
    rng = np.random.default_rng(6)
    x = 3 + np.cumsum(0.02 * rng.standard_normal(3000))
    b = np.linspace(0.8, 1.6, 3000)
    states, innov, sd = relative_value.kalman_hedge(0.5 + b * x + 0.02 * rng.standard_normal(3000), x, delta=1e-4)
    fitted = states[500:, 0] + states[500:, 1] * x[500:]
    np.testing.assert_allclose(fitted, 0.5 + b[500:] * x[500:], atol=0.12)
    assert (innov[500:] / sd[500:]).std() < 1.5


def test_hysteresis_by_hand():
    z = np.array([0, -2.1, -1.0, -0.4, 2.5, 1.0, 0.2, -3, -3.0])
    ok = np.array([True] * 8 + [False])
    assert relative_value.hysteresis(z, 2.0, 0.5, ok).tolist() == [0, 1, 1, 0, -1, -1, 0, 1, 0]


def test_ou_fit_and_thresholds():
    p = relative_value.OU(0.4, 12.0, 0.25)
    rng = np.random.default_rng(7)
    phi, x = math.exp(-p.mu / 252), np.empty(60_000)
    x[0] = p.theta
    sd = p.stationary_sd * math.sqrt(1 - phi ** 2)
    for t in range(1, len(x)):
        x[t] = p.theta + phi * (x[t - 1] - p.theta) + sd * rng.standard_normal()
    fit = relative_value.fit_ou(x)
    assert fit is not None
    assert (fit.theta, fit.mu, fit.sigma) == (pytest.approx(0.4, abs=0.01), pytest.approx(12, rel=0.12), pytest.approx(0.25, rel=0.02))
    low, high = relative_value.optimal_thresholds(p, 0.003)
    assert low < p.theta < high
    wide = relative_value.optimal_thresholds(p, 0.02)
    assert wide[0] < low                                                 # frais plus lourds : on entre plus loin de la moyenne
    assert wide[1] > high                                                # et on sort plus loin


def test_ou_exit_solves_the_paper_equation():
    """F(b) = (b - c) F'(b) (Leung et Li, 2015, théorème 1), vérifiée par différence finie, avec la moyenne pour origine."""
    p = relative_value.OU(0.0, 10.0, 0.3)
    _, b = relative_value.optimal_thresholds(p, 0.004)
    h = 1e-4
    f = np.exp(relative_value._log_F(p, np.array([b - h, b, b + h]), 0.05, 1.0))
    assert f[1] == pytest.approx((b - 0.004) * (f[2] - f[0]) / (2 * h), rel=0.02)


def test_pca_buys_the_name_that_fell_alone():
    close = _closes(12, 400, seed=11, common=0.8)
    shock = np.zeros(400)
    shock[-3:] = -0.025
    close["A3"] *= np.exp(np.cumsum(shock))
    w = relative_value.pca_residual_weights(close, factors=1, min_speed=1.0).ffill()["A3"]
    assert w.iloc[-1] > 0.05 > w.iloc[-4]                                # une part d'un douzième, prise pendant la chute


# ------------------------------------------------------------------ saisonnalité
def test_night_and_day_compound_to_the_session():
    c = pd.DataFrame({"A": [100.0, 102, 101]})
    o = pd.DataFrame({"A": [100.0, 101, 103]})
    night, day = seasonal.night_and_day(o, c)
    np.testing.assert_allclose((1 + night) * (1 + day) - 1, c.pct_change())
    assert seasonal.breakeven_fee(night) == pytest.approx((0.01 + 1 / 102) / 4)


def test_announcement_weights_hold_the_meeting_session_only():
    idx = pd.bdate_range("2020-01-01", periods=40)
    price = np.full(40, 100.0)
    price[20:] = 110                                                     # la hausse a lieu le jour de la réunion
    m = _market(pd.DataFrame({"A": price}, index=idx))
    w = seasonal.announcement_weights(m.index, ["A"], [idx[20].date().isoformat()])
    out = weight_path.simulate(m, w, FREE, idx[0], idx[-1])
    assert (1 + out["ret"]).prod() == pytest.approx(1.10)
    assert int((out["net"] > 0).sum()) == 1
    table = seasonal.announcement_table(pd.Series(price, index=idx).pct_change().fillna(0), [idx[20], idx[5]])
    assert table.set_index("offset").loc[0, "mean_bp"] == pytest.approx(500)


def test_announcement_dates_are_known_and_scheduled():
    assert len(seasonal.ECB_DECISIONS) == len(set(seasonal.ECB_DECISIONS)) == 144
    assert "2020-03-15" not in seasonal.fed_decisions()
    assert all(pd.Timestamp(d).weekday() < 5 for d in seasonal.ECB_DECISIONS + seasonal.fed_decisions())


def test_same_month_score_finds_the_seasonal_name():
    idx = pd.bdate_range("2004-01-01", "2014-12-31")
    rng = np.random.default_rng(12)
    r = 0.003 * rng.standard_normal((len(idx), 5))
    r[idx.month == 6, 2] += 0.004
    s = seasonal.same_month_score(pd.DataFrame(100 * np.cumprod(1 + r, axis=0), index=idx, columns=list("ABCDE")))
    assert s.loc["2013-05-31"].idxmax() == "C"
    assert s.loc["2007-05-31"].isna().all()                              # moins de cinq mois de juin passés


# ------------------------------------------------------------------ combinaison
def test_loss_correlation_reads_losses_only():
    r = np.array([[-1.0, -1.0], [2, -1], [-1, 3], [1, 1]])
    assert combine.loss_correlation(r)[0, 1] == pytest.approx(1 / 2)
    assert np.linalg.eigvalsh(combine.loss_correlation(np.random.default_rng(0).standard_normal((50, 6)))).min() >= -1e-12


def test_risk_budget_equalises_risk():
    rng = np.random.default_rng(13)
    r = pd.DataFrame(rng.standard_normal((800, 2)) * [0.01, 0.02], index=pd.bdate_range("2015-01-01", periods=800), columns=["a", "b"])
    w = combine.risk_budget_weights(r, "erc").dropna().iloc[-1]
    assert w["a"] / w["b"] == pytest.approx(2, rel=0.1)
    assert w.sum() == pytest.approx(1)


def test_equal_risk_holds_with_negative_correlations():
    rng = np.random.default_rng(31)
    for _ in range(30):
        x = rng.standard_normal((60, 5)) @ rng.standard_normal((5, 5)) * np.array([1, 5, 0.2, 1, 10])
        cov = np.cov(x, rowvar=False)
        w = combine.equal_risk_weights(cov)
        share = w * (cov @ w) / (w @ cov @ w)
        assert (w > 0).all()
        np.testing.assert_allclose(share, 0.2, atol=1e-5)


def test_combine_returns_lags_and_charges():
    idx = pd.bdate_range("2020-01-01", periods=5)
    r = pd.DataFrame({"a": [0.0, 0.5, 0.25, 0.1, 0.1]}, index=idx)
    w = pd.DataFrame({"a": [1.0, np.nan, np.nan, np.nan, np.nan]}, index=idx)
    np.testing.assert_allclose(combine.combine_returns(r, w, 0.01), [0, -0.01, 0.25, 0.1, 0.1])


def test_own_trend_cuts_the_loser():
    idx = pd.bdate_range("2020-01-01", periods=400)
    w = combine.own_trend_weights(pd.DataFrame({"up": 0.001, "down": -0.001}, index=idx)).dropna().iloc[-1]
    assert w.tolist() == [0.5, 0.0]


def _panel(own: float, seed: int = 14, dates: int = 200, names: int = 60) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    mom = rng.standard_normal((dates, names))
    sig = 0.8 * mom + 0.6 * rng.standard_normal((dates, names))
    out = 0.02 * mom + own * (sig - 0.8 * mom) + 0.05 * rng.standard_normal((dates, names))
    d = np.repeat(pd.bdate_range("2015-01-01", periods=dates), names)
    return pd.DataFrame({"date": d, "mom": mom.ravel(), "sig": sig.ravel(), "out": out.ravel()})


def test_double_sort_and_regression_separate_own_from_borrowed_signal():
    borrowed = combine.fama_macbeth(_panel(0.0), ["sig", "mom"], "out")
    own = combine.fama_macbeth(_panel(0.02), ["sig", "mom"], "out")
    assert abs(borrowed.loc["sig", "t"]) < 2.5 < own.loc["sig", "t"]
    assert borrowed.loc["mom", "t"] > 5
    d = combine.double_sort(_panel(0.0), "mom", "sig", "out")
    assert d["raw"].mean() > 2.5 * d["all"].mean()                       # le tri contrôlé retire l'essentiel du signal emprunté


def test_decay_after_publication():
    rng = np.random.default_rng(15)
    r = pd.Series(0.01 * rng.standard_normal(6000) + np.r_[np.full(3000, 0.0012), np.zeros(3000)], index=pd.bdate_range("2000-01-03", periods=6000))
    out = combine.decay_after(r, str(r.index[3000].date()), n=400)
    assert out["high"] < 0
    assert out["before"] > 1
    assert not combine.decay_after(r, "2000-06-01")["available"]


# ------------------------------------------------------------------ contrôle
def test_purged_combinatorial_deflates_luck_and_keeps_skill():
    rng = np.random.default_rng(16)
    noise = pd.DataFrame(0.01 * rng.standard_normal((3000, 30)), columns=[f"v{i}" for i in range(30)])
    out = control.purged_combinatorial(noise)
    assert len(out["paths"]) == 7
    assert out["in_sample_best"] > 0.4
    assert out["paths"].mean() < 0.3
    skilled = noise.assign(v7=noise["v7"] + 0.0012)
    good = control.purged_combinatorial(skilled)
    assert good["best"] == "v7"
    assert good["paths"].mean() > 1


def test_synthetic_markets_keep_cross_correlation():
    close = _closes(3, 1500, common=0.9)
    want = close.pct_change().corr().to_numpy()
    got = np.mean([c.pct_change().corr().to_numpy() for c in control.synthetic_closes(close, 5)], axis=0)
    np.testing.assert_allclose(got, want, atol=0.05)
    table = control.synthetic_distribution(close, lambda c: c["A0"].pct_change().fillna(0), lambda c: c["A0"].pct_change().fillna(0), n=5)
    np.testing.assert_allclose(table["sharpe"], table["reference"])
    assert (table["max_dd"] < 0).all()


def test_cusum_by_hand_and_calibrated():
    assert control.cusum_alarm(np.array([0.0, -1, -1, -1]), 0.0, 1.0, 0.25, 1.4) == 2
    assert control.cusum_alarm(np.ones(50), 0.0, 1.0, 0.25, 1.0) is None
    r = 0.0004 + 0.01 * np.random.default_rng(19).standard_normal(4000)
    cal = control.calibrate_cusum(r, n=1500, lost_sharpe=2.0)
    assert cal["false_alarm"] == pytest.approx(0.10, abs=0.03)
    assert cal["power"] > 0.5


def test_half_life_of_a_known_signal():
    rng = np.random.default_rng(20)
    n, k, phi = 3000, 40, 0.5 ** (1 / 10)
    s = np.zeros((n, k))
    for t in range(1, n):
        s[t] = phi * s[t - 1] + math.sqrt(1 - phi ** 2) * rng.standard_normal(k)
    r = 0.01 * rng.standard_normal((n, k))
    r[2:] += 0.001 * s[:-2]                                              # la séance t + 2 dépend du signal de t
    idx = pd.bdate_range("2010-01-01", periods=n)
    close = pd.DataFrame(100 * np.cumprod(1 + r, axis=0), index=idx)
    table = control.information_by_age(pd.DataFrame(s, index=idx), close)
    assert control.half_life(table) == pytest.approx(10, rel=0.35)
    noise = pd.DataFrame(rng.standard_normal((n, k)), index=idx)
    assert control.half_life(control.information_by_age(noise, close)) is None


def test_best_of_many_controls_the_family():
    rng = np.random.default_rng(21)
    false = []
    for i in range(120):                                                 # neuf variantes sans apport : taille proche de 5 % une fois corrigée
        base = pd.Series(0.01 * rng.standard_normal(500))
        noise = pd.DataFrame({f"s{i}": base + 0.003 * rng.standard_normal(500) for i in range(9)})
        out = control.best_of_many(noise, base, n=200, mean_block=5, seed=i)
        false.append((out["p_corrected"].min() < 0.05, out["p_single"].min() < 0.05))
    corrected, single = np.mean(false, axis=0)
    assert corrected <= 0.10
    assert single > 0.20
    base = pd.Series(0.01 * rng.standard_normal(1500))
    noise = pd.DataFrame({f"s{i}": base + 0.003 * rng.standard_normal(1500) for i in range(9)})
    real = control.best_of_many(noise.assign(s0=noise["s0"] + 0.0007), base, n=500)
    assert real.loc["s0", "p_corrected"] < 0.05


# ------------------------------------------------------------------ exécution
def test_almgren_chriss_limits_and_optimality():
    flat = execution.almgren_chriss(1000, 5, 0.5, 0.01, 0.0, 0.0)
    np.testing.assert_allclose(flat["trades"], 200)
    assert flat["cost"] == pytest.approx(0.01 * 5 * 200 ** 2)
    lam = 0.02
    fast = execution.almgren_chriss(1000, 5, 0.5, 0.01, 0.001, lam)
    assert fast["trades"][0] > fast["trades"][-1]
    assert fast["trades"].sum() == pytest.approx(1000)
    best = fast["cost"] + lam * fast["variance"]
    rng = np.random.default_rng(22)
    for _ in range(50):
        n = fast["trades"] + (e := rng.standard_normal(5) * 5) - e.mean()
        left = 1000 - np.cumsum(n)
        assert 0.001 * 1000 ** 2 / 2 + 0.0095 * (n ** 2).sum() + lam * 0.25 * (left ** 2).sum() >= best - 1e-6


def test_optimal_days_minimises_the_cost():
    out = execution.optimal_days(2e6, 1e8, 0.015)
    grid = np.linspace(0.05, 3, 5000)
    total = 0.015 * np.sqrt(0.02 / grid) + 0.015 * np.sqrt(grid / 3)
    assert out["days"] == pytest.approx(grid[total.argmin()], rel=0.01)


def test_no_trade_zone_by_hand():
    assert execution.no_trade_half_width(0.5, 0.001, 3.0) == pytest.approx((0.5 * 0.0625 * 0.001) ** (1 / 3))
    assert execution.no_trade_half_width(1.0, 0.001, 3.0) == 0


def test_partial_trading_rate_and_shrinkage():
    a = execution.trading_rate(100.0) * 100
    assert a ** 2 + a == pytest.approx(100)                             # racine de l'équation de Gârleanu et Pedersen sans actualisation : a² + g a = g lambda
    assert execution.aim_shrinkage(0.0, 100.0) == 1
    assert execution.aim_shrinkage(0.05, 100.0) < execution.aim_shrinkage(0.01, 100.0)
    idx = pd.bdate_range("2020-01-01", periods=200)
    w = execution.partial_trading([pd.DataFrame({"A": np.r_[0.0, np.ones(199)]}, index=idx)], [0.0], 100.0)
    assert w["A"].iloc[1] == pytest.approx(execution.trading_rate(100.0))
    assert w["A"].iloc[-1] == pytest.approx(1, abs=1e-6)


def test_signal_decay_of_an_autoregression():
    rng = np.random.default_rng(23)
    s = np.zeros((5000, 3))
    for t in range(1, 5000):
        s[t] = 0.95 * s[t - 1] + rng.standard_normal(3)
    assert execution.signal_decay(pd.DataFrame(s)) == pytest.approx(0.05, abs=0.01)


def test_shortfall_by_hand():
    idx = pd.bdate_range("2020-01-01", periods=4)
    close = pd.DataFrame({"A": [100.0, 100, 103, 103], "B": [50.0, 50, 50, 50]}, index=idx)
    open_ = pd.DataFrame({"A": [100.0, 100, 101, 103], "B": [50.0, 50, 49.5, 50]}, index=idx)
    w = pd.DataFrame({"A": [0.0, 0.5, np.nan, np.nan], "B": [0.5, 0.0, np.nan, np.nan]}, index=idx)
    out = execution.shortfall(w, open_, close).iloc[0]
    assert out["to_open"] == pytest.approx(100)                          # achat 1 % plus cher, vente 1 % moins cher
    assert out["to_close"] == pytest.approx(150)
