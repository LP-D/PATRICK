"""Lectures d'un backtest déjà fait (`strategylab.diagnostics`) : chaque formule contre un calcul à la main ou une simulation dont la réponse est connue."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.strategylab import backtest, data, diagnostics

ZERO = backtest.Costs(commission=0, min_fee=0, fixed=0, slippage=0, borrow=0, cash_rate=0, financing_spread=0)


def _market(close: pd.DataFrame, high=None, low=None, opn=None):
    frames = {c: pd.DataFrame({"open": (opn if opn is not None else close)[c], "high": (high if high is not None else close)[c],
                               "low": (low if low is not None else close)[c], "close": close[c], "volume": np.nan}) for c in close}
    return data.build_market(list(close), [], data.PriceBook(frames, allow_yahoo=False))[0]


def _walk(n: int, k: int, seed: int, mean=0.0003, vol=0.01) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    return pd.DataFrame(100 * np.exp(np.cumsum(rng.normal(mean, vol, (n, k)), axis=0)), index=pd.bdate_range("2010-01-04", periods=n), columns=[f"A{i}" for i in range(k)])


# ------------------------------------------------------------------ IM12 : MFE et MAE
def _bars():
    idx = pd.bdate_range("2020-01-01", periods=40)
    close = pd.DataFrame({"A": np.full(40, 100.0)}, index=idx)
    high, low = close.copy(), close.copy()
    high.iloc[5], low.iloc[5] = 150.0, 50.0          # jour d'entrée
    high.iloc[7], low.iloc[8] = 110.0, 80.0          # pendant la position
    high.iloc[10], low.iloc[10] = 130.0, 70.0        # jour de sortie
    return idx, _market(close, high, low)


@pytest.mark.parametrize(("at", "mfe", "mae"), [("close", 0.30, -0.30), ("open", 0.50, -0.50)])
def test_excursions_only_count_sessions_when_the_position_was_held(at, mfe, mae):
    idx, m = _bars()
    trade = {"symbol": "A", "side": 1, "entry": idx[5].date().isoformat(), "entry_price": 100.0, "exit": idx[10].date().isoformat(), "exit_price": 100.0, "days": 5}
    short = {**trade, "side": -1}
    diagnostics.excursions([trade, short], m, at)
    assert (trade["mfe"], trade["mae"]) == pytest.approx((mfe, mae))
    assert (short["mfe"], short["mae"]) == pytest.approx((-mae, -mfe))


def test_excursion_of_a_real_trade_never_contradicts_its_result():
    close = _walk(600, 2, 1)
    m = _market(close, close * 1.01, close * 0.99)
    rules = {"all": [{"left": {"ind": "price"}, "op": ">", "right": {"ind": "sma", "n": 10}}]}
    res = backtest.run(m, backtest.Strategy(long_entry=rules, rebalance="never"), ZERO, close.index[20], close.index[-1], 10_000, lag=1)
    diagnostics.excursions(res.trades, m)
    assert len(res.trades) > 20
    for t in res.trades:
        price = t["exit_price"] / t["entry_price"] - 1
        assert t["mae"] - 1e-9 <= min(price, 0) and t["mfe"] + 1e-9 >= max(price, 0)
    out = diagnostics.excursion_summary(res.trades)
    assert out["winners"] + out["losers"] == out["n"] and out["mae_losers"] < 0 < out["mfe_winners"] and 0 < out["kept"] <= 1


# ------------------------------------------------------------------ AM12 : régimes
def test_regimes_only_use_the_day_before():
    ref = _walk(900, 1, 2)["A0"]
    full = diagnostics.regimes(ref)
    changed = ref.copy()
    changed.iloc[700:] *= np.linspace(1, 3, 200)
    assert full.iloc[:701].equals(diagnostics.regimes(changed).iloc[:701])       # la séance 700 est classée sans connaître son propre cours
    assert full.iloc[:diagnostics.VOL_DAYS + diagnostics.VOL_HISTORY].isna().all() and full.iloc[400:].notna().all()


def test_regime_rows_cover_every_known_session_and_recover_known_regimes():
    rng = np.random.default_rng(3)
    vol = np.repeat([0.005, 0.02, 0.005, 0.02], 750)
    ref = pd.Series(100 * np.exp(np.cumsum(rng.normal(0.0004, 1, 3000) * vol)), index=pd.bdate_range("2005-01-03", periods=3000))
    ret = ref.pct_change().fillna(0.0)
    out = diagnostics.by_regime(ret, ret, ref, "REF")
    assert sum(r["days"] for r in out["rows"]) + out["unknown"] == 3000
    rows = {r["key"]: r for r in out["rows"]}
    for trend in ("up", "down"):
        if rows[f"{trend}_calm"]["enough"] and rows[f"{trend}_tense"]["enough"]:
            assert rows[f"{trend}_tense"]["vol"] > 1.5 * rows[f"{trend}_calm"]["vol"]
    for r in out["rows"]:
        if r["enough"]:
            assert r["annual"] == pytest.approx(r["bench_annual"])
        else:
            assert "sharpe" not in r


def test_regime_sharpe_standard_error_matches_simulation():
    rng = np.random.default_rng(4)
    r = rng.normal(0.0005, 0.01, (4000, 500))
    sr = r.mean(axis=1) / r.std(axis=1, ddof=1) * np.sqrt(252)
    s = 0.05
    assert np.sqrt((1 + s * s / 2) / 500 * 252) == pytest.approx(sr.std(), rel=0.05)


# ------------------------------------------------------------------ QT14 : décomposition
@pytest.mark.parametrize("at", ["close", "open"])
def test_decomposition_terms_add_up_exactly(at):
    close = _walk(700, 3, 5)
    m = _market(close, close * 1.01, close * 0.99, close.shift(1).bfill() * 1.001)
    rules = {"all": [{"left": {"ind": "price"}, "op": ">", "right": {"ind": "sma", "n": 20}}]}
    costs = backtest.Costs(commission=0.001, min_fee=1, fixed=0, slippage=0.0005, borrow=0.01, cash_rate=0.02, financing_spread=0.01)
    res = backtest.run(m, backtest.Strategy(long_entry=rules), costs, close.index[30], close.index[-1], 10_000, lag=1, at=at)
    out = diagnostics.decomposition(res.weights, m.returns()[m.traded], res.daily)
    assert out["market"] + out["timing"] + out["cash"] + out["costs"] == pytest.approx(out["total"], abs=1e-12)
    assert out["total"] == pytest.approx(res.daily["ret"].mean() * 252) and out["costs"] < 0


def test_different_holidays_leave_nothing_unexplained():
    """Deux places aux jours fériés différents : sans frais ni liquidités rémunérées, tout le rendement est du marché ou du choix du moment."""
    close = _walk(600, 2, 5)
    frames = {}
    for k, c in enumerate(close):
        px = close[c].drop(close.index[20 + 7 * k::25])
        frames[c] = pd.DataFrame({"open": px, "high": px, "low": px, "close": px, "volume": np.nan})
    m = data.build_market(list(close), [], data.PriceBook(frames, allow_yahoo=False))[0]
    res = backtest.run(m, backtest.Strategy(rebalance="never"), ZERO, close.index[5], close.index[-1], 10_000)
    assert diagnostics.decomposition(res.weights, m.returns()[m.traded], res.daily)["cash"] == pytest.approx(0, abs=1e-12)


def test_a_constant_exposure_has_no_timing_and_a_perfect_choice_of_dates_is_all_timing():
    close = _walk(1000, 1, 6, mean=0.0)
    ret = close.pct_change().fillna(0.0)
    fixed = pd.DataFrame(0.5, index=close.index, columns=close.columns)
    daily = lambda w: pd.DataFrame({"ret": (w.shift(1).fillna(0) * ret).sum(axis=1), "ret_gross": (w.shift(1).fillna(0) * ret).sum(axis=1)})
    held = diagnostics.decomposition(fixed, ret, daily(fixed))
    assert abs(held["timing"]) < 1e-3 and held["costs"] == 0 and held["cash"] == pytest.approx(0, abs=1e-12)
    clairvoyant = (ret.shift(-1) > 0).astype(float)
    best = diagnostics.decomposition(clairvoyant, ret, daily(clairvoyant))
    assert best["timing"] > 0.9 * best["total"] > 0.5


# ------------------------------------------------------------------ QT12 : alpha et bêtas
def _factors(n: int, seed: int) -> dict[str, pd.Series]:
    c = _walk(n, 5, seed)
    return dict(zip(diagnostics.FACTOR_ETFS, (c[k] for k in c), strict=True))


def _newey_west(X: np.ndarray, u: np.ndarray, lags: int) -> np.ndarray:
    g = X * u[:, None]
    S = g.T @ g
    for k in range(1, lags + 1):
        c = g[k:].T @ g[:-k]
        S += (1 - k / (lags + 1)) * (c + c.T)
    inv = np.linalg.inv(X.T @ X)
    return np.sqrt(np.diag(inv @ S @ inv))


def test_factor_model_recovers_known_betas_and_newey_west_errors():
    closes = _factors(3000, 7)
    spy, bonds = closes["SPY"].pct_change().fillna(0), closes["IEF"].pct_change().fillna(0)
    noise = pd.Series(np.random.default_rng(8).normal(0, 0.002, 3000), index=spy.index)
    ret = 0.6 * spy + 0.3 * bonds + 0.0002 + noise                          # alpha quotidien de 0,02 %, soit 5 % l'an
    out = diagnostics.factor_model(ret, closes)
    beta = {b["key"]: b for b in out["betas"]}
    assert beta["market"]["value"] == pytest.approx(0.6, abs=0.03) and beta["bonds"]["value"] == pytest.approx(0.3, abs=0.03)
    assert abs(beta["size"]["value"]) < 0.03 and abs(beta["value"]["value"]) < 0.03
    assert out["alpha"]["low"] < 0.0504 < out["alpha"]["high"] and out["alpha"]["low"] > 0 and out["r2"] > 0.9
    y = ((1 + ret).resample("W-FRI").prod() - 1).iloc[1:]
    both = pd.concat([y.rename("y"), diagnostics.factor_returns(closes)], axis=1, join="inner").dropna()
    X = np.column_stack([np.ones(len(both)), both.drop(columns="y").to_numpy()])
    coef = np.linalg.lstsq(X, both["y"].to_numpy(), rcond=None)[0]
    se = _newey_west(X, both["y"].to_numpy() - X @ coef, diagnostics.HAC_LAGS)
    assert out["alpha"]["t"] == pytest.approx(coef[0] / se[0], rel=1e-6) and beta["market"]["t"] == pytest.approx(coef[1] / se[1], rel=1e-6)


def test_factor_model_says_why_it_is_missing():
    closes = _factors(3000, 7)
    ret = closes["SPY"].pct_change().fillna(0)
    assert diagnostics.factor_model(ret, {k: v for k, v in closes.items() if k != "IWM"}) == {"available": False, "reason": "no_prices", "missing": ["IWM"]}
    assert diagnostics.factor_model(ret.iloc[:200], closes)["reason"] == "short"
    assert diagnostics.factor_model(ret * 0, closes)["reason"] == "flat"


# ------------------------------------------------------------------ QT13 : instruments au hasard
def _rotation(k: int, n: int, seed: int) -> pd.DataFrame:
    """Un instrument détenu à la fois, tiré au hasard chaque mois : aucun talent."""
    rng = np.random.default_rng(seed)
    pick = np.repeat(rng.integers(0, k, n // 21 + 1), 21)[:n]
    return pd.DataFrame(np.eye(k)[pick], index=pd.bdate_range("2010-01-04", periods=n), columns=[f"A{i}" for i in range(k)])


def test_random_picks_reject_no_skill_at_the_nominal_rate():
    p = []
    for seed in range(200):
        close = _walk(500, 6, 1000 + seed)
        p.append(diagnostics.random_picks(_rotation(6, 500, seed), close.pct_change().fillna(0.0), close, n=99, seed=seed)["p_value"])
    p = np.array(p)
    assert 0.01 <= (p <= 0.05).mean() <= 0.10 and p.mean() == pytest.approx(0.5, abs=0.07)


def test_random_picks_detect_a_real_choice_and_keep_exposure_and_turnover():
    close = _walk(1000, 6, 9)
    ret = close.pct_change().fillna(0.0)
    best = ret.rolling(21).sum().shift(-21)                               # clairvoyance d'un mois : un vrai talent, impossible en vrai
    held = pd.DataFrame(np.eye(6)[best.fillna(0).to_numpy().argmax(axis=1)], index=close.index, columns=close.columns)
    out = diagnostics.random_picks(held, ret, close, n=200)
    assert out["available"] and out["p_value"] < 0.01 and out["actual"] > out["percentiles"]["95"]
    perm = held.iloc[:, [3, 1, 0, 5, 4, 2]]
    assert (perm.sum(axis=1) == held.sum(axis=1)).all()
    assert np.allclose(np.abs(np.diff(perm.to_numpy(), axis=0)).sum(axis=1), np.abs(np.diff(held.to_numpy(), axis=0)).sum(axis=1))


def test_random_picks_say_when_there_is_nothing_to_judge():
    close = _walk(400, 6, 10)
    ret = close.pct_change().fillna(0.0)
    equal = pd.DataFrame(1 / 6, index=close.index, columns=close.columns)
    assert diagnostics.random_picks(equal, ret, close)["reason"] == "no_choice"
    assert diagnostics.random_picks(equal.iloc[:, :3], ret, close)["reason"] == "few"


# ------------------------------------------------------------------ OP8 : un indicateur partagé n'est calculé qu'une fois
def test_an_indicator_shared_by_several_settings_is_computed_once(monkeypatch):
    from patrick.strategylab import indicators, service
    calls = {"asked": 0, "done": 0}
    compute, inner = indicators.compute, indicators._compute
    monkeypatch.setattr(indicators, "compute", lambda *a: calls.update(asked=calls["asked"] + 1) or compute(*a))
    monkeypatch.setattr(indicators, "_compute", lambda *a: calls.update(done=calls["done"] + 1) or inner(*a))
    close = _walk(900, 2, 11)
    frames = {c: pd.DataFrame({"open": close[c], "high": close[c], "low": close[c], "close": close[c], "volume": np.nan}) for c in close}
    service.run({"symbols": list(close), "start": "2011-01-03", "end": "2013-06-03", "template": "sma_cross",
                 "robustness": {"random": False, "bootstrap": False, "neighbourhood": True}}, data.PriceBook(frames, allow_yahoo=False))
    assert calls["done"] <= 10 and calls["asked"] > 40                  # 25 réglages voisins, 10 moyennes distinctes
