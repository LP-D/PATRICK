"""Lot 8 des 200 idées quant (`docs/research/quant-8-strategies-2026-12-26.md`) : outils gardés.
Chacun retrouve une réponse connue ; aucun ne lit l'avenir (résultat inchangé quand on
tronque les cours)."""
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
    weight_path,
)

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


# ------------------------------------------------------------------ aucune information future
def test_no_future_information():
    close = _closes()
    score = lambda c: [c.pct_change(k, fill_method=None).fillna(0.0) for k in (63, 252)]
    plans = {"partielle": lambda c: execution.partial_trading(score(c), [0.02, 0.005], 100.0),
             "hebdomadaire": lambda c: weight_path.on_schedule(score(c)[0], "weekly"), "mensuelle": lambda c: weight_path.on_schedule(score(c)[0], "monthly")}
    for plan in plans.values():
        full = plan(close)
        for cut in (1203, 1377):
            # la dernière séance d'une série n'est pas encore une fin de période connue
            pd.testing.assert_frame_equal(plan(close.iloc[:cut]).iloc[:-1], full.iloc[:cut - 1], check_freq=False)
    m, short = _market(close), _market(close.iloc[:1203])
    w = plans["partielle"](close)
    a = weight_path.simulate(m, w, COSTS, close.index[300], close.index[1202])
    b = weight_path.simulate(short, w.iloc[:1203], COSTS, close.index[300], close.index[1202])
    pd.testing.assert_frame_equal(a, b)


# ------------------------------------------------------------------ combinaison


def test_equal_risk_holds_with_negative_correlations():
    rng = np.random.default_rng(31)
    for _ in range(30):
        x = rng.standard_normal((60, 5)) @ rng.standard_normal((5, 5)) * np.array([1, 5, 0.2, 1, 10])
        cov = np.cov(x, rowvar=False)
        w = combine.equal_risk_weights(cov)
        share = w * (cov @ w) / (w @ cov @ w)
        assert (w > 0).all()
        np.testing.assert_allclose(share, 0.2, atol=1e-5)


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
