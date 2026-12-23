"""Laboratoire de stratégies, lot D (23/12/2026) : indice d'ulcère, concentration des gains, opérations indépendantes, exécution retardée, risque de
grosse perte, écart de Sharpe (Ledoit et Wolf 2008) et plateau de paramètres. Séries à réponse connue, graines fixées."""
from __future__ import annotations

import json
import math

import numpy as np
import pandas as pd
import pytest

from patrick.strategylab import backtest, data, metrics, robustness, service


def _ohlc(seed: int, drift=0.0003, vol=0.012, start="2004-01-01", end="2015-12-31") -> pd.DataFrame:
    idx = pd.bdate_range(start, end)
    close = 100 * np.exp(np.cumsum(np.random.default_rng(seed).normal(drift, vol, len(idx))))
    opn = np.concatenate([[100.0], close[:-1]])
    return pd.DataFrame({"open": opn, "high": np.maximum(opn, close), "low": np.minimum(opn, close), "close": close, "volume": 1e6}, index=idx)


def _book(**frames) -> data.PriceBook:
    return data.PriceBook(frames or {"AAA": _ohlc(1), "BBB": _ohlc(2)}, allow_yahoo=False)


def _short(**kw) -> dict:
    return _spec(symbols=["AAA"], start="2013-01-01", **kw)


def _spec(**kw) -> dict:
    return {"symbols": ["AAA", "BBB"], "start": "2006-01-01", "end": "2015-12-31", "template": "sma_cross", "params": {"fast": 40, "slow": 160},
            "robustness": {"random": False}, **kw}


# ------------------------------------------------------------------ QT11 : indice d'ulcère et ratio de Martin
def test_ulcer_index_and_martin_ratio_match_hand_computation():
    idx = pd.bdate_range("2020-01-01", periods=5)
    eq = pd.Series([100.0, 90.0, 80.0, 100.0, 110.0], index=idx)              # baisses : 0, -10 %, -20 %, 0, 0
    core = metrics.core(eq.pct_change().fillna(0.0), eq, cash_rate=0.02)
    assert core["ulcer"] == pytest.approx(math.sqrt((0.1 ** 2 + 0.2 ** 2) / 5))
    assert core["martin"] == pytest.approx((core["cagr"] - 0.02) / core["ulcer"])


def test_martin_ratio_is_undefined_without_any_drawdown():
    eq = pd.Series(100 * 1.001 ** np.arange(50), index=pd.bdate_range("2020-01-01", periods=50))
    core = metrics.core(eq.pct_change().fillna(0.0), eq)
    assert core["ulcer"] == 0 and math.isnan(core["martin"])


# ------------------------------------------------------------------ AM14 : part du gain due aux cinq meilleures opérations
def _trades(pnls, days=1):
    d = pd.bdate_range("2020-01-01", periods=len(pnls) * days + 1)
    return [{"return": p / 1000, "pnl": float(p), "side": 1, "days": days, "symbol": "A",
             "entry": d[i * days].date().isoformat(), "exit": d[(i + 1) * days].date().isoformat()} for i, p in enumerate(pnls)]


def test_top_trades_share_of_a_known_series():
    top = metrics.trade_stats(_trades([100] * 5 + [10] * 10 + [-10] * 5))["top"]
    assert top == {"state": "ok", "n": 5, "pnl": 500.0, "total": 550.0, "rest": 50.0, "share": pytest.approx(500 / 550)}


def test_top_trades_share_can_exceed_one_when_the_rest_loses():
    top = metrics.trade_stats(_trades([100] * 5 + [-40] * 10))["top"]
    assert top["share"] == pytest.approx(5.0) and top["rest"] == -400


@pytest.mark.parametrize("pnls", [[100] * 5 + [-50] * 10, [100] * 5 + [-100] * 10])
def test_top_trades_have_no_share_without_a_total_gain(pnls):
    top = metrics.trade_stats(_trades(pnls))["top"]
    assert top["state"] == "no_gain" and top["share"] is None and top["pnl"] == 500


def test_top_trades_with_five_trades_or_fewer_say_so():
    assert metrics.trade_stats(_trades([100, 50, 20]))["top"]["state"] == "few"


@pytest.mark.parametrize("side", ["long", "long_short"])
def test_net_trade_pnl_adds_up_to_the_contributions(side):
    """Frais d'entrée compris : le P&L net des opérations somme exactement au P&L de la stratégie sur les instruments (retournements inclus)."""
    s = service.normalise(_spec(params={"fast": 10, "slow": 40, "side": side}, costs={"commission": 0.5, "slippage": 20}))
    strat, _ = service.compile_strategy(s)
    m, _, _ = data.build_market(s["symbols"], [], _book())
    res = service.run_once(m, s, strat, service.costs_of(s))
    assert len(res.trades) > 20
    assert sum(t["pnl"] for t in res.trades) == pytest.approx(sum(res.contributions.values()), abs=1e-6)
    assert sum(t["costs"] for t in res.trades) == pytest.approx(res.costs_total, abs=1e-6)       # l'ordre d'un retournement n'est compté qu'une fois


def test_a_trade_that_only_pays_its_costs_is_a_loser():
    """Cours immobile : l'opération perd exactement ses frais d'entrée et de sortie, elle ne peut pas être « gagnante »."""
    n = 60
    px = pd.DataFrame({k: 100.0 for k in ("open", "high", "low", "close", "volume")}, index=pd.bdate_range("2020-01-01", periods=n))
    m, _, _ = data.build_market(["FLAT"], [], _book(FLAT=px))
    first, last = px.index[5], px.index[25]
    strat = backtest.Strategy(long_entry={"all": [{"left": {"ind": "month"}, "op": "<=", "right": {"value": first.month}}]}, rebalance="never")
    res = backtest.run(m, strat, backtest.Costs(commission=0.01, slippage=0, cash_rate=0), first, last + pd.Timedelta(days=30), 10_000)
    trade = res.trades[0]
    assert trade["exit"] is not None and trade["costs"] == pytest.approx(200, rel=0.02)
    assert trade["pnl"] == pytest.approx(-trade["costs"]) and metrics.trade_stats(res.trades)["win_rate"] == 0


# ------------------------------------------------------------------ AM13 : opérations indépendantes
def test_independent_trades_do_not_count_overlaps_twice():
    t = lambda a, b, s="A": {"symbol": s, "entry": a, "exit": b, "return": 0.01, "pnl": 1.0, "side": 1, "days": 1}
    same = [t("2020-01-01", "2020-01-10", s) for s in "ABCDE"]
    assert metrics.independent_trades(same) == 1
    assert metrics.independent_trades([t("2020-01-01", "2020-01-10"), t("2020-01-10", "2020-01-20")]) == 2      # l'une finit quand l'autre commence
    # une longue opération qui en recouvre trois courtes : trois périodes distinctes, pas une ni quatre
    assert metrics.independent_trades([t("2020-01-01", "2020-12-31"), t("2020-01-02", "2020-01-05", "B"), t("2020-02-02", "2020-02-05", "B"),
                                       t("2020-03-02", "2020-03-05", "B")]) == 3
    assert metrics.independent_trades([t("2020-01-01", None), t("2020-06-01", None, "B")]) == 1                # encore ouvertes : elles se chevauchent
    assert metrics.independent_trades([]) == 0


# ------------------------------------------------------------------ AM11 : exécution un et deux jours plus tard
def test_delay_rows_equal_a_study_run_with_that_delay():
    a = service.run(_spec(), _book())
    rows = a["robustness"]["delay"]["rows"]
    assert [r["extra"] for r in rows] == [0, 1, 2] and [r["lag"] for r in rows] == [1, 2, 3]
    assert rows[0]["sharpe"] == a["summary"]["sharpe"]
    b = service.run(_spec(execution={"lag": 3}), _book())["summary"]
    assert (rows[2]["cagr"], rows[2]["sharpe"], rows[2]["max_dd"]) == (b["cagr"], b["sharpe"], b["max_dd"])


def test_delay_beyond_the_engine_limit_is_marked_not_computed():
    rows = service.run(_spec(execution={"lag": 4}), _book())["robustness"]["delay"]["rows"]
    assert rows[1]["sharpe"] is not None and rows[2]["lag"] == 6 and rows[2]["sharpe"] is None


def test_delay_destroys_a_signal_that_only_knows_the_next_session():
    """Rendements alternés +1 % / -1 % : acheter après une baisse gagne à J+1 et perd à J+2 (le signal tombe à contretemps)."""
    n = 600
    close = 100 * np.cumprod(np.where(np.arange(n) % 2 == 0, 1.01, 0.99))
    px = pd.DataFrame({"open": close, "high": close, "low": close, "close": close, "volume": 1.0}, index=pd.bdate_range("2010-01-01", periods=n))
    rule = {"all": [{"left": {"ind": "ret", "n": 1}, "op": ">", "right": {"value": 0}}]}
    spec = {"symbols": ["ALT"], "start": "2010-01-05", "end": "2012-12-31", "template": "custom", "rules": {"long_entry": rule, "decision": "daily"},
            "robustness": {"random": False, "bootstrap": False}, "costs": {"commission": 0, "slippage": 0, "cash_rate": 0}}
    rows = service.run(spec, _book(ALT=px))["robustness"]["delay"]["rows"]
    assert rows[0]["cagr"] * rows[1]["cagr"] < 0 and rows[0]["cagr"] == pytest.approx(rows[2]["cagr"], rel=0.1)


# ------------------------------------------------------------------ QT10 : risque de grosse perte en un an
def test_ruin_probabilities_of_a_constant_loss_are_certain():
    r = pd.Series(-0.001, index=pd.bdate_range("2015-01-01", periods=1000))                 # -22,3 % en 252 séances
    out = robustness.ruin(r, n=200)
    assert out["available"] and [x["p"] for x in out["rows"]] == [1.0, 0.0, 0.0] and [x["loss"] for x in out["rows"]] == [0.2, 0.3, 0.5]


def test_ruin_matches_a_direct_simulation_of_independent_returns():
    rng = np.random.default_rng(0)
    r = pd.Series(rng.normal(0, 0.015, 6000), index=pd.bdate_range("2000-01-01", periods=6000))
    sim = np.cumprod(1 + rng.normal(r.mean(), r.std(), (20000, 252)), axis=1)
    sim = np.hstack([np.ones((len(sim), 1)), sim])
    dd = (sim / np.maximum.accumulate(sim, axis=1) - 1).min(axis=1)
    out = robustness.ruin(r, n=4000)
    for row in out["rows"]:
        assert row["p"] == pytest.approx((dd <= -row["loss"]).mean(), abs=0.05)
    assert out["rows"][0]["p"] >= out["rows"][1]["p"] >= out["rows"][2]["p"]


def test_ruin_needs_one_year_of_history():
    assert robustness.ruin(pd.Series(0.0, index=pd.bdate_range("2020-01-01", periods=200)))["available"] is False


def test_shorter_bootstrap_paths_leave_the_default_draws_unchanged():
    r = np.arange(50.0)
    full = robustness.stationary_bootstrap(r, 4, 5, 1)
    assert full.shape == (4, 50) and (full == robustness.stationary_bootstrap(r, 4, 5, 1, length=50)).all()
    long = robustness.stationary_bootstrap(r, 4, 5, 1, length=80)
    assert long.shape == (4, 80) and long.max() < 50


# ------------------------------------------------------------------ QT8 : écart de Sharpe (Ledoit et Wolf 2008)
def _pairs(n_sim: int, T: int, seed: int, phi=0.2, rho=0.5, sharpe=(0.03, 0.03), vol=(0.01, 0.02)) -> np.ndarray:
    """`n_sim` couples de séries AR(1) corrélées, chocs de Student à 6 degrés de liberté, de Sharpe quotidien vrai imposé."""
    rng = np.random.default_rng(seed)
    e = rng.standard_t(6, size=(n_sim, T + 50, 2)) / math.sqrt(6 / 4)
    e[..., 1] = rho * e[..., 0] + math.sqrt(1 - rho ** 2) * e[..., 1]
    x = np.zeros_like(e)
    for t in range(1, T + 50):
        x[:, t] = phi * x[:, t - 1] + e[:, t]
    x = x[:, 50:] * math.sqrt(1 - phi ** 2)
    return (x + np.array(sharpe)) * np.array(vol)


def _rejections(sims: np.ndarray, n: int = 499, block: int | None = None) -> float:
    idx = pd.bdate_range("2000-01-01", periods=sims.shape[1])
    kw = {} if block is None else {"block": block}
    p = [robustness.sharpe_gap(pd.Series(x[:, 0], index=idx), pd.Series(x[:, 1], index=idx), n=n, seed=i, **kw)["p_value"] for i, x in enumerate(sims)]
    return float(np.mean(np.array(p) <= 0.05))


def test_sharpe_gap_rejects_about_five_percent_at_equal_sharpe():
    """Taille du test sur 400 couples (erreur de tirage : 1,1 point). La mesure publiée porte sur 4 000 couples par cas : voir `sharpe_gap`."""
    assert 0.02 <= _rejections(_pairs(400, 1250, seed=101)) <= 0.085


def test_sharpe_gap_sees_a_real_gap():
    assert _rejections(_pairs(100, 1250, seed=102, sharpe=(0.12, 0.0))) > 0.8


def test_sharpe_gap_standard_error_matches_the_dispersion_of_the_estimate():
    idx = pd.bdate_range("2000-01-01", periods=2000)
    outs = [robustness.sharpe_gap(pd.Series(x[:, 0], index=idx), pd.Series(x[:, 1], index=idx), n=50) for x in _pairs(300, 2000, seed=103)]
    assert np.mean([o["se"] for o in outs]) == pytest.approx(np.std([o["gap"] for o in outs]), rel=0.12)


def test_sharpe_gap_is_symmetric_deterministic_and_annualised():
    x = _pairs(1, 1500, seed=104)[0]
    idx = pd.bdate_range("2000-01-01", periods=1500)
    a, b = pd.Series(x[:, 0], index=idx), pd.Series(x[:, 1], index=idx)
    ab, ba = robustness.sharpe_gap(a, b, cash_rate=0.02), robustness.sharpe_gap(b, a, cash_rate=0.02)
    assert ab == robustness.sharpe_gap(a, b, cash_rate=0.02)
    assert ab["gap"] == pytest.approx(-ba["gap"]) and ab["p_value"] == ba["p_value"] and ab["low"] == pytest.approx(-ba["high"])
    sh = lambda s: (s.mean() - 0.02 / 252) / s.std() * math.sqrt(252)
    assert ab["gap"] == pytest.approx(sh(a) - sh(b), rel=1e-3) and ab["low"] < ab["gap"] < ab["high"]


def test_sharpe_gap_unavailable_cases_say_why():
    r = pd.Series(np.random.default_rng(0).normal(0, 0.01, 1000), index=pd.bdate_range("2000-01-01", periods=1000))
    near = r.copy()
    near.iloc[0] -= 0.001                                                      # mêmes rendements, un seul jour de frais d'écart
    assert robustness.sharpe_gap(r, near)["reason"] == "identical"
    assert robustness.sharpe_gap(r.iloc[:100], r.iloc[:100] * -1)["reason"] == "short"
    assert robustness.sharpe_gap(r, None)["reason"] == "no_benchmark"
    assert robustness.sharpe_gap(r, r * 0)["reason"] == "flat"


def test_a_benchmark_that_starts_later_is_compared_on_common_dates_only():
    late = _ohlc(9, start="2010-01-01")
    out = service.run(_spec(benchmark="LATE"), _book(AAA=_ohlc(1), BBB=_ohlc(2), LATE=late))["robustness"]["sharpe_gap"]
    assert out["available"] and out["start"] >= "2010-01-01" and out["days"] <= len(late)


def test_a_late_benchmark_is_measured_from_its_first_price_against_the_strategy_on_the_same_dates():
    late = _ohlc(9, start="2010-01-01")
    book = {"AAA": _ohlc(1), "BBB": _ohlc(2), "LATE": late}
    out = service.run(_spec(benchmark="LATE"), _book(**book))
    bench, px = out["benchmark"], late["close"]
    alone = metrics.core(px.pct_change().fillna(0.0), px, out["spec"]["costs"]["cash_rate"] / 100)
    assert bench["since"] == px.index[0].date().isoformat()
    for key in ("sharpe", "vol", "cagr", "skew", "var95", "years", "max_dd"):
        assert bench["metrics"][key] == pytest.approx(alone[key]), key          # aucun rendement nul inventé avant 2010
    assert bench["strategy"]["years"] == pytest.approx(alone["years"]) and out["summary"]["years"] > alone["years"] + 3
    check = {c["key"]: c for c in out["verdict"]["checks"]}["beats_benchmark"]
    assert check["value"] == [bench["strategy"]["sharpe"], bench["metrics"]["sharpe"]]
    curve = dict(zip(out["series"]["dates"], zip(out["series"]["benchmark"], out["series"]["equity"], strict=True), strict=True))
    assert all((v[0] is None) == (d < bench["since"]) for d, v in curve.items())


def test_a_late_benchmark_gives_the_beta_of_the_common_dates():
    aaa = _ohlc(1)
    twin = aaa[aaa.index >= "2010-01-01"]                                       # même instrument, cours connus depuis 2010 seulement
    kw = {"symbols": ["AAA"], "template": "buy_hold", "params": {}, "benchmark": "TWIN", "costs": dict.fromkeys(service.COST_DEFAULTS, 0)}
    vs = service.run(_spec(**kw), _book(AAA=aaa, TWIN=twin))["benchmark"]["versus"]
    assert vs["beta"] == pytest.approx(1.0, abs=1e-6) and vs["correlation"] == pytest.approx(1.0, abs=1e-6)
    assert vs["tracking_error"] < 1e-6


def test_the_cost_break_even_against_a_late_benchmark_uses_the_common_dates():
    idx = pd.bdate_range("2010-01-01", periods=1000)
    ret = pd.Series(np.r_[np.full(500, 0.002), np.full(500, -0.0002)], index=idx)       # le gain précède la référence
    free = pd.Series(0.0001, index=idx)
    assert robustness.cost_sensitivity(ret, free, 0.0, 0.01)["breakeven_benchmark"] != 0.0
    assert robustness.cost_sensitivity(ret, free, 0.0, 0.01, since=idx[500])["breakeven_benchmark"] == 0.0


def test_a_benchmark_that_stops_early_is_measured_until_its_last_price():
    old = _ohlc(9, end="2012-12-31")
    out = service.run(_spec(benchmark="OLD"), _book(AAA=_ohlc(1), BBB=_ohlc(2), OLD=old))
    bench, px = out["benchmark"], old["close"].loc["2006-01-01":]
    alone = metrics.core(px.pct_change().fillna(0.0), px, out["spec"]["costs"]["cash_rate"] / 100)
    assert bench["since"] is None and bench["until"] == px.index[-1].date().isoformat()
    for key in ("sharpe", "vol", "cagr", "skew", "var95", "years", "max_dd"):
        assert bench["metrics"][key] == pytest.approx(alone[key]), key          # aucun rendement nul inventé après 2012
    assert bench["strategy"]["years"] == pytest.approx(alone["years"]) and out["summary"]["years"] > alone["years"] + 2
    assert out["robustness"]["sharpe_gap"]["days"] == len(px) - 1
    curve = dict(zip(out["series"]["dates"], out["series"]["benchmark"], strict=True))
    assert all((v is None) == (d > bench["until"]) for d, v in curve.items())
    assert curve[out["series"]["dates"][0]] == out["spec"]["capital"]


def test_a_benchmark_known_only_in_the_middle_gives_the_beta_of_the_common_dates():
    aaa = _ohlc(1)
    twin = aaa.loc["2009-01-01":"2012-12-31"]
    kw = {"symbols": ["AAA"], "template": "buy_hold", "params": {}, "benchmark": "TWIN", "costs": dict.fromkeys(service.COST_DEFAULTS, 0)}
    bench = service.run(_spec(**kw), _book(AAA=aaa, TWIN=twin))["benchmark"]
    assert bench["since"] == "2009-01-01" and bench["until"] == "2012-12-31"
    assert bench["versus"]["beta"] == pytest.approx(1.0, abs=1e-6) and bench["versus"]["tracking_error"] < 1e-6
    assert bench["strategy"]["sharpe"] == pytest.approx(bench["metrics"]["sharpe"], abs=1e-6)


@pytest.mark.parametrize(("missing", "cut"), [(5, False), (6, True)])
def test_a_benchmark_a_few_sessions_late_at_the_end_keeps_the_whole_study(missing, cut):
    late = _ohlc(9).iloc[:-missing]                                             # même tolérance de cinq séances que partout ailleurs
    assert (service.run(_spec(benchmark="LATE"), _book(AAA=_ohlc(1), BBB=_ohlc(2), LATE=late))["benchmark"]["until"] is not None) is cut


def test_the_cost_break_even_ignores_what_follows_the_last_price():
    idx = pd.bdate_range("2010-01-01", periods=1000)
    ret = pd.Series(np.r_[np.full(500, -0.0002), np.full(500, 0.002)], index=idx)       # le gain suit la fin de la référence
    free = pd.Series(0.0001, index=idx)
    assert robustness.cost_sensitivity(ret, free, 0.0, 0.01)["breakeven_benchmark"] != 0.0
    assert robustness.cost_sensitivity(ret, free, 0.0, 0.01, until=idx[499])["breakeven_benchmark"] == 0.0


def test_a_benchmark_with_too_few_common_sessions_is_not_judged():
    late = _ohlc(9, start="2015-10-01")
    out = service.run(_spec(benchmark="LATE"), _book(AAA=_ohlc(1), BBB=_ohlc(2), LATE=late))
    assert {c["key"]: c["ok"] for c in out["verdict"]["checks"]}["beats_benchmark"] is None


def test_a_benchmark_known_from_the_start_keeps_the_whole_study():
    out = service.run(_spec(benchmark="BBB"), _book())
    assert out["benchmark"]["since"] is None and out["benchmark"]["strategy"] is None
    assert out["benchmark"]["metrics"]["years"] == pytest.approx(out["summary"]["years"])


# ------------------------------------------------------------------ QT9 : plateau autour du réglage
def test_neighbourhood_axes_are_centred_bounded_and_skip_inert_parameters():
    axes = dict(service.neighbourhood_axes(service.normalise(_spec())))
    assert list(axes) == ["fast", "slow"]
    assert axes["fast"] == [30, 35, 40, 45, 50] and axes["slow"] == [120, 140, 160, 180, 200]
    edge = dict(service.neighbourhood_axes(service.normalise(_spec(params={"fast": 5, "slow": 20}))))
    assert edge["fast"][0] == 5 and edge["slow"][0] == 20                      # jamais sous la borne du modèle
    rule = {"all": [{"left": {"ind": "price"}, "op": ">", "right": {"ind": "sma", "n": 50}}]}
    assert service.neighbourhood_axes(service.normalise(_spec(rules={"long_entry": rule}))) == []      # règles libres : les paramètres n'agissent plus


def test_neighbourhood_is_optional_and_never_counted_in_the_deflated_sharpe():
    grid = {"x": {"param": "fast", "min": 20, "max": 80, "steps": 4}}
    without = service.run(_short(robustness={"random": False, "bootstrap": False, "grid": grid}), _book())["robustness"]
    with_ = service.run(_short(robustness={"random": False, "bootstrap": False, "grid": grid, "neighbourhood": True}), _book())["robustness"]
    assert without["neighbourhood"] is None
    assert with_["dsr"] == without["dsr"] and with_["dsr"]["trials"] == 4
    nb = with_["neighbourhood"]
    assert nb["available"] and nb["tried"] == 24 and len(nb["cells"]) == 25
    around = [c for c in nb["cells"] if c["params"] != {"fast": 40, "slow": 160}]
    assert nb["positive"] == sum(c["sharpe"] > 0 for c in around if c.get("sharpe") is not None)
    assert nb["share"] == pytest.approx(nb["positive"] / nb["valid"])


def test_neighbourhood_centre_is_the_study_itself_and_invalid_settings_are_excluded():
    r = service.run(_short(params={"fast": 40, "slow": 50}, robustness={"random": False, "bootstrap": False, "neighbourhood": True}), _book())
    nb = r["robustness"]["neighbourhood"]
    centre = next(c for c in nb["cells"] if c["params"] == {"fast": 40, "slow": 50})
    assert centre["sharpe"] == r["summary"]["sharpe"]
    assert nb["invalid"] > 0 and nb["valid"] + nb["invalid"] == nb["tried"]    # moyenne rapide plus longue que la lente : réglage impossible


def test_neighbourhood_says_why_it_is_unavailable():
    r = service.run({"symbols": ["AAA"], "start": "2006-01-01", "end": "2015-12-31", "template": "buy_hold",
                     "robustness": {"neighbourhood": True, "bootstrap": False}}, _book())
    assert r["robustness"]["neighbourhood"] == {"available": False}
    json.dumps(r, allow_nan=False)
    assert backtest.MAX_LAG == 5
