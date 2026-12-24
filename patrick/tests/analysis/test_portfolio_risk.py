"""Risque et simulation de portefeuille (`patrick/analysis/portfolio_risk.py`) : VaR/ES, contributions, crises, marche avant sans fuite, écarts."""
from __future__ import annotations

import json
import math

import numpy as np
import pandas as pd
import pytest

from patrick.analysis import portfolio_risk as pr
from patrick.tracking import db as trackdb
from patrick.wealth import ledger


def _prices(n=900, seed=3, start="2019-01-01", drifts=(0.0004, 0.0003, 0.0002, 0.0001), vols=(0.012, 0.01, 0.008, 0.005)):
    rng = np.random.default_rng(seed)
    common = rng.normal(0, 1, n)
    idx = pd.bdate_range(start, periods=n)
    out = {}
    for i, (d, v) in enumerate(zip(drifts, vols, strict=True)):
        eps = rng.normal(0, 1, n)
        r = d + v * (0.5 * common + math.sqrt(0.75) * eps) if i < 2 else d + v * eps
        out[f"A{i}"] = pd.Series(100 * np.cumprod(1 + r), index=idx)
    return out


def _provider(series):
    return lambda s: series.get(s)


def _holdings(weights: dict[str, float], cash: float = 0.0, dat: float = 0.0, total: float = 10_000.0):
    rows = [{"symbol": s, "value": w * total, "weight": w, "is_term_deposit": False} for s, w in weights.items()]
    if dat:
        rows.append({"symbol": "DAT:x", "value": dat * total, "weight": dat, "is_term_deposit": True})
    return {"source": "real", "total": total, "cash": cash * total, "rows": rows, "accounts": []}


def test_var_es_orders_and_horizon_scaling():
    rng = np.random.default_rng(0)
    r = rng.normal(0.0004, 0.01, 4000)
    v = pr.var_es(r, 0.95)
    assert v["es_hist"] >= v["hist"] > 0 and v["es_gauss"] >= v["gauss"] > 0
    assert abs(v["hist"] - v["gauss"]) < 0.002 and abs(v["cf"] - v["gauss"]) < 0.002            # échantillon gaussien : les trois s'accordent
    assert pr.var_es(r[:10])["hist"] is None
    assert pr.var_es(r, 0.99)["hist"] > v["hist"]


def test_horizon_scales_the_mean_by_h_and_the_deviation_by_root_h():
    """Somme de h rendements indépendants : moyenne h·mu, écart-type racine(h)·sd. Multiplier la moyenne par racine(h) surestime la perte si mu > 0."""
    rng = np.random.default_rng(0)
    r = rng.normal(0.002, 0.01, 4000)
    mu, sd, z, pdf = float(r.mean()), float(r.std(ddof=1)), -1.6448536269514722, 0.10313564037537139
    v = pr.var_es(r, 0.95, horizon=10)
    assert v["gauss"] == pytest.approx(-(10 * mu + z * sd * math.sqrt(10)))
    assert v["es_gauss"] == pytest.approx(-(10 * mu - math.sqrt(10) * sd * pdf / 0.05))
    v1 = pr.var_es(r, 0.95)
    assert v["hist"] == pytest.approx(-(10 * mu + math.sqrt(10) * (-v1["hist"] - mu)))                # même règle pour l'historique
    assert v["es_hist"] == pytest.approx(-(10 * mu + math.sqrt(10) * (-v1["es_hist"] - mu)))
    truth = -float(np.quantile(rng.normal(0.002, 0.01, (200_000, 10)).sum(axis=1), 0.05))              # réponse connue par simulation directe
    assert v["gauss"] == pytest.approx(truth, rel=0.05) and v["hist"] == pytest.approx(truth, rel=0.07) and v["cf"] == pytest.approx(truth, rel=0.07)


def test_cornish_fisher_shrinks_skewness_and_kurtosis_with_the_horizon():
    """Pour une somme de h rendements indépendants, l'asymétrie est divisée par racine(h) et l'excès d'aplatissement par h."""
    rng = np.random.default_rng(4)
    draw = lambda size: 0.01 * (16.0 - rng.gamma(16.0, 1.0, size)) / math.sqrt(16.0)                   # asymétrie -0,5, excès 0,375
    r = draw(20_000)
    truth = -float(np.quantile(draw((200_000, 10)).sum(axis=1), 0.01))
    v = pr.var_es(r, 0.99, horizon=10)
    assert v["cf"] == pytest.approx(truth, rel=0.03)
    assert pr.var_es(r, 0.99)["cf"] * math.sqrt(10) > truth * 1.05                                     # l'ancienne règle (racine du temps sur la VaR à un jour)


def test_cornish_fisher_sees_fat_left_tail_that_gaussian_misses():
    rng = np.random.default_rng(1)
    r = rng.normal(0.0005, 0.007, 5000)
    r[rng.choice(5000, 100, replace=False)] -= 0.02                                                  # mauvaises journées, dans le domaine de validité
    v = pr.var_es(r, 0.99)
    assert v["skew"] < 0 and v["kurt"] > 1 and v["cf_status"] == "ok"
    assert v["cf"] > v["gauss"] and v["es_hist"] > v["es_gauss"]


@pytest.mark.parametrize(("skew", "kurt", "ok"), [(0.0, 0.0, True), (0.0, 7.9, True), (0.0, 8.1, False), (-0.5, 2.0, True), (-2.0, 3.0, False),
                                                  (2.0, 3.0, False), (0.02, -0.05, True), (0.0, -1.2, False)])
def test_cornish_fisher_domain_matches_a_brute_force_monotonicity_check(skew, kurt, ok):
    z = np.linspace(-pr.CF_Z_RANGE, pr.CF_Z_RANGE, 20_001)
    q = z + (z * z - 1) * skew / 6 + (z ** 3 - 3 * z) * kurt / 24 - (2 * z ** 3 - 5 * z) * skew * skew / 36
    assert bool((np.diff(q) > 0).all()) is ok and pr.cornish_fisher_valid(skew, kurt) is ok


def test_cornish_fisher_out_of_domain_gives_no_number():
    rng = np.random.default_rng(1)
    r = rng.normal(0.0005, 0.007, 5000)
    r[rng.choice(5000, 60, replace=False)] -= 0.08                                                   # krachs rares : aplatissement bien au-delà de 8
    v = pr.var_es(r, 0.99)
    assert v["kurt"] > 8 and v["cf"] is None and v["cf_status"] == "out_of_domain" and v["gauss"] > 0
    assert pr.var_es(r[:10])["cf_status"] is None                                                    # trop court : non mesuré, pas « hors domaine »
    flat = pr.var_es(np.zeros(100), 0.95)
    assert flat["cf"] is None and flat["cf_status"] is None and flat["hist"] == 0.0


def _shift_of_regime(seed=2):
    """Trois ans calmes puis un an où la volatilité triple."""
    rng = np.random.default_rng(seed)
    return pd.Series(np.r_[rng.normal(0, 0.006, 750), rng.normal(0, 0.018, 250)], index=pd.bdate_range("2020-01-01", periods=1000))


def test_backtest_rejects_a_var_that_the_in_sample_count_always_accepted():
    r = _shift_of_regime()
    in_sample = int((r < -pr.var_es(r.iloc[-500:], 0.95)["hist"]).iloc[-500:].sum())
    assert abs(in_sample - 25) <= 1                                                                  # sur l'échantillon même : juste par construction
    bt = pr.var_backtest(r, 0.95, tested=500)
    assert bt["measurable"] and bt["n"] == 500 and bt["breaches"] > 1.5 * bt["expected"] and bt["p_kupiec"] < 0.01


def test_backtest_breach_rate_is_the_stated_level_on_independent_returns():
    r = pd.Series(np.random.default_rng(7).standard_t(5, 60_000) * 0.01, index=pd.RangeIndex(60_000))
    for level in pr.LEVELS:
        bt = pr.var_backtest(r, level, tested=len(r))
        assert bt["breaches"] / bt["n"] == pytest.approx(1 - level, rel=0.06), level
        assert bt["p_kupiec"] > 0.05


def test_backtest_flags_clustered_breaches():
    rng = np.random.default_rng(5)
    r = rng.normal(0, 0.006, 1500)
    for start in range(300, 1500, 200):
        r[start:start + 12] = -0.04 - 0.001 * np.arange(12)                                            # grappes de jours de perte consécutifs
    bt = pr.var_backtest(pd.Series(r), 0.95, tested=1200)
    assert bt["p_independence"] < 0.001 and bt["p_joint"] < 0.001


def test_backtest_uses_only_past_returns():
    r = _shift_of_regime()
    base = pr.rolling_var(r.to_numpy(), 0.95)
    t = 600
    changed = r.to_numpy().copy()
    changed[t:] = changed[t:] * 5 - 0.03                                                             # le jour t et tout le futur changent
    other = pr.rolling_var(changed, 0.95)
    assert np.isnan(base[:pr.VAR_WINDOW]).all() and np.isfinite(base[pr.VAR_WINDOW:]).all()
    assert np.array_equal(base[pr.VAR_WINDOW:t + 1], other[pr.VAR_WINDOW:t + 1])                      # la VaR du jour t ignore le rendement du jour t
    assert not np.array_equal(base[t + 1:], other[t + 1:])
    assert base[t] == pytest.approx(pr.var_es(r.to_numpy()[t - pr.VAR_WINDOW:t], 0.95)["hist"])         # et c'est bien la VaR affichée, vue de la veille


def test_backtest_is_not_measurable_on_a_short_history():
    r = _shift_of_regime()
    short = pr.var_backtest(r.iloc[:pr.VAR_WINDOW + 99], 0.95, tested=500)
    assert short["measurable"] is False and short["n"] == 99 and short["min_days"] == 100 and short["breaches"] is None and short["p_kupiec"] is None
    assert pr.var_backtest(r.iloc[:pr.VAR_WINDOW + 100], 0.95, tested=500)["measurable"] is True
    assert pr.var_backtest(r.iloc[:pr.VAR_WINDOW + 249], 0.99, tested=500)["measurable"] is False       # 99 % : 250 jours, sinon moins de 2,5 dépassements attendus
    assert pr.var_backtest(r.iloc[:pr.VAR_WINDOW + 250], 0.99, tested=500)["measurable"] is True
    assert pr.var_backtest(r.iloc[:40], 0.95, tested=500)["n"] == 0


def test_overlapping_var_agrees_with_root_time_only_when_returns_are_independent():
    rng = np.random.default_rng(8)
    eps = rng.normal(0, 0.01, 40_000)
    iid = pr.var_overlapping(eps, 0.95, 10)
    assert iid["value"] == pytest.approx(pr.var_es(eps, 0.95, 10)["gauss"], rel=0.05)
    assert iid["windows"] == 39_991 and iid["independent"] == 4_000
    ar = eps.copy()
    for i in range(1, len(ar)):
        ar[i] += 0.4 * ar[i - 1]                                                                     # rendements persistants : la racine du temps sous-estime
    assert pr.var_overlapping(ar, 0.95, 10)["value"] > 1.3 * pr.var_es(ar, 0.95, 10)["hist"]


def test_overlapping_var_counts_independent_windows_and_refuses_too_few():
    r = np.random.default_rng(9).normal(0, 0.01, 504)
    v = pr.var_overlapping(r, 0.95, 10)
    assert v["windows"] == 495 and v["independent"] == 50 and v["value"] > 0 and v["thin_tail"] is False
    assert pr.var_overlapping(r, 0.99, 10)["thin_tail"] is True                                        # 0,5 fenêtre indépendante attendue au-delà
    few = pr.var_overlapping(r[:190], 0.95, 10)
    assert few["value"] is None and few["independent"] == 19


def test_risk_contributions_sum_to_portfolio_volatility_and_to_one():
    cov = pd.DataFrame([[0.0004, 0.0001, 0.0], [0.0001, 0.0009, 0.0], [0.0, 0.0, 0.0001]], index=list("abc"), columns=list("abc"))
    w = {"a": 0.5, "b": 0.3, "c": 0.2}
    rows = pr.risk_contributions(w, cov)
    wv = np.array([0.5, 0.3, 0.2])
    vol = math.sqrt(wv @ cov.to_numpy() @ wv * pr.TRADING_DAYS)
    assert sum(r["contribution"] for r in rows) == pytest.approx(vol) and sum(r["share"] for r in rows) == pytest.approx(1.0)
    eq = pd.DataFrame(np.diag([0.0004, 0.0004]), index=["x", "y"], columns=["x", "y"])
    assert [r["share"] for r in pr.risk_contributions({"x": 0.5, "y": 0.5}, eq)] == pytest.approx([0.5, 0.5])
    assert pr.risk_contributions({"x": 0.0, "y": 0.0}, eq) == []


def test_stress_window_uses_only_assets_listed_over_the_whole_window():
    idx = pd.bdate_range("2019-06-03", "2020-12-31")
    full = pd.Series(np.where(idx < pd.Timestamp("2020-03-23"), 100.0, 60.0), index=idx)
    late = pd.Series(50.0, index=pd.bdate_range("2020-10-01", "2020-12-31"))
    out = {w["key"]: w for w in pr.stress_windows({"F": full, "L": late}, {"F": 0.6, "L": 0.2})}
    covid = out["covid"]
    assert covid["sufficient"] and covid["return_risky"] == pytest.approx(-0.40) and covid["coverage"] == pytest.approx(0.75)
    assert covid["return_total"] == pytest.approx(-0.40 * 0.8)
    assert out["gfc"]["sufficient"] is False and out["gfc"]["return_risky"] is None            # avant le début de l'historique


def test_risk_report_is_finite_json_and_consistent():
    series = _prices()
    rep = pr.risk_report(_holdings({"A0": 0.3, "A1": 0.2, "A2": 0.2}, cash=0.2, dat=0.1), _provider(series), lookback=500)
    assert rep["available"] and rep["covered_weight"] == pytest.approx(0.7) and rep["risky_share"] == pytest.approx(0.7)
    text = json.dumps(rep, allow_nan=False)                                                          # aucune valeur non finie
    assert "NaN" not in text
    assert sum(c["share"] for c in rep["contributions"]) == pytest.approx(1.0)
    assert len(rep["dates"]) == len(rep["equity"]) == len(rep["drawdown"]) and min(rep["drawdown"]) <= 0
    assert rep["n_days"] == 500 and rep["volatility"] == pytest.approx(sum(c["contribution"] for c in rep["contributions"]))
    assert [r["level"] for r in rep["var"]] == [0.95, 0.95, 0.99, 0.99] and rep["var"][0]["overlap"] is None and rep["var"][1]["overlap"]["independent"] == 50
    assert len(rep["correlation"]["values"]) == 3 and all(abs(rep["correlation"]["values"][i][i] - 1) < 1e-9 for i in range(3))
    assert {s["shock"] for s in rep["shocks"]} == set(pr.SHOCKS) and rep["shocks"][0]["loss_total"] == pytest.approx(-0.10 * 0.7)


def test_risk_report_backtests_the_displayed_days_with_the_history_before_them():
    rep = pr.risk_report(_holdings({"A0": 0.4, "A1": 0.4}), _provider(_prices()), lookback=300)
    b95, b99 = rep["var_backtest"]
    assert (b95["level"], b99["level"]) == (0.95, 0.99) and b95["n"] == b99["n"] == 300 and b95["measurable"]   # 300 jours affichés, 300 jours testés
    assert b95["start"] == rep["start"] and b95["end"] == rep["end"]
    everything = pr.risk_report(_holdings({"A0": 0.4, "A1": 0.4}), _provider(_prices()), lookback=100_000)
    assert everything["var_backtest"][0]["n"] == everything["n_days"] - pr.VAR_WINDOW                           # pas d'historique avant : 250 jours d'amorce


def test_every_breach_is_on_the_returns_curve_even_when_it_is_thinned():
    n = 3000
    rep = pr.risk_report(_holdings({"A0": 0.5, "A1": 0.4}), _provider(_prices(n=n, start="2010-01-01")), lookback=100_000)
    curve = rep["returns_curve"]
    at = dict(zip(curve["dates"], curve["returns"], strict=True))
    assert len(curve["dates"]) < n - 1 and curve["dates"] == sorted(at)
    for bt in rep["var_backtest"]:
        assert bt["breaches"] == len(bt["days"]) > 0
        for d in bt["days"]:
            assert at[d["date"]] == pytest.approx(d["return"]) and d["return"] < -d["var"]
    assert curve["var"]["0.95"][0] is None and curve["var"]["0.95"][-1] > 0


def test_risk_report_reports_missing_and_short_assets_instead_of_dropping_them_silently():
    series = _prices()
    series["SHORT"] = series["A0"].iloc[-30:]
    rep = pr.risk_report(_holdings({"A0": 0.4, "A1": 0.3, "SHORT": 0.1, "NODATA": 0.1}), _provider(series))
    reasons = {e["symbol"]: e["reason"] for e in rep["excluded"]}
    assert reasons == {"SHORT": "short_history", "NODATA": "no_data"} and rep["covered_weight"] == pytest.approx(0.7)
    empty = pr.risk_report(_holdings({}), _provider(series))
    assert empty["available"] is False


def test_backtest_has_no_lookahead_and_attribution_matches_gross_return():
    series = _prices()
    df = pr.returns_frame(series)
    base = pr.backtest_method(df, "hrp", lookback=252, rebalance_days=21, cost_bps=10)
    altered = df.copy()
    altered.iloc[-100:] = altered.iloc[-100:] * 3 - 0.01                                             # le futur lointain change
    other = pr.backtest_method(altered, "hrp", lookback=252, rebalance_days=21, cost_bps=10)
    cut = len(df) - 252 - 100
    assert np.allclose(base["net"][:cut], other["net"][:cut]) and not np.allclose(base["net"][cut:], other["net"][cut:])
    assert base["contrib"].sum() == pytest.approx(np.nansum(base["gross"]))
    assert base["turnover"][0] == pytest.approx(1.0)


def test_backtest_costs_reduce_return_and_zero_cost_equals_gross():
    df = pr.returns_frame(_prices())
    free = pr.backtest_method(df, "inv_vol", cost_bps=0.0)
    paid = pr.backtest_method(df, "inv_vol", cost_bps=50.0)
    assert np.allclose(free["net"], free["gross"]) and paid["equity"][-1] < free["equity"][-1]
    assert np.nansum(paid["gross"] - paid["net"]) == pytest.approx(0.005 * paid["turnover"].sum())


def test_target_weights_are_long_only_and_sum_to_one():
    df = pr.returns_frame(_prices()).iloc[-300:]
    for m in pr.METHODS:
        w = pr.target_weights(m, df, {"A0": 0.5, "A1": 0.2, "A2": 0.2, "A3": 0.1})
        assert w.sum() == pytest.approx(1.0) and (w >= 0).all() and list(w.index) == list(df.columns), m
    inv = pr.target_weights("inv_vol", df)
    assert inv["A3"] > inv["A0"]                                                                     # la moins volatile pèse le plus
    with pytest.raises(ValueError):
        pr.target_weights("magic", df)


def test_backtest_output_and_guards():
    series = _prices()
    out = pr.backtest(_holdings({"A0": 0.3, "A1": 0.3, "A2": 0.2, "A3": 0.2}), _provider(series), n_boot=40)
    assert out["available"] and [m["method"] for m in out["methods"]] == list(pr.METHODS)
    json.dumps(out, allow_nan=False)
    m = out["methods"][0]
    assert len(m["equity"]) == len(out["dates"]) and m["sharpe_ci"]["lo"] <= m["sharpe_ci"]["point"] <= m["sharpe_ci"]["hi"]
    assert {a["symbol"] for a in m["attribution"]} == set(out["assets"])
    assert sum(m["last_weights"].values()) == pytest.approx(1.0)
    one = pr.backtest(_holdings({"A0": 1.0}), _provider(series))
    assert one["available"] is False and one["reason"] == "need_two_assets"
    short = pr.backtest(_holdings({"A0": 0.5, "A1": 0.5}), _provider({k: v.iloc[-200:] for k, v in series.items()}))
    assert short["available"] is False and short["reason"] == "short_common_window"


def test_rebalance_gaps_are_arithmetic_and_flag_the_band():
    series = _prices()
    h = _holdings({"A0": 0.5, "A1": 0.2, "A2": 0.1, "A3": 0.1}, cash=0.1)
    out = pr.rebalance_gaps(h, _provider(series), method="equal", tolerance=0.05, cost_bps=20)
    assert out["available"] and sum(r["gap"] for r in out["rows"]) == pytest.approx(0.0, abs=1e-9)
    by = {r["symbol"]: r for r in out["rows"]}
    assert by["A0"]["target"] == pytest.approx(0.225) and by["A0"]["gap"] == pytest.approx(-0.275) and by["A0"]["outside_band"]
    assert by["A3"]["gap"] == pytest.approx(0.125) and by["A3"]["amount"] == pytest.approx(0.125 * 10_000)
    assert out["cost_estimate"] == pytest.approx(out["turnover_amount"] * 0.002) and out["n_outside"] == 3 and not by["A1"]["outside_band"]
    assert out["rows"][0]["symbol"] == "A0"                                             # tri par écart décroissant
    tight = pr.rebalance_gaps(_holdings({"A0": 0.25, "A1": 0.25, "A2": 0.25, "A3": 0.25}), _provider(series), "equal", tolerance=0.02)
    assert tight["n_outside"] == 0 and tight["turnover_amount"] == pytest.approx(0.0, abs=1e-6)


def test_resolve_holdings_consolidates_real_accounts_and_keeps_cash_and_term_deposits(tmp_path):
    conn = trackdb.connect(str(tmp_path / "w.db"))
    series = _prices()
    price = float(series["A0"].iloc[-1])
    real = ledger.create_account(conn, "PEA test", "PEA", "real")
    ledger.add_movement(conn, real, {"ts": "2026-01-05", "kind": "deposit", "amount": 10_000})
    ledger.add_movement(conn, real, {"ts": "2026-01-06", "kind": "buy", "symbol": "A0", "quantity": 20, "price": price})
    ledger.add_movement(conn, real, {"ts": "2026-01-07", "kind": "term_deposit", "amount": 1_000, "rate": 0.03, "maturity": "2027-01-07"})
    fic = ledger.create_account(conn, "Fictif", "CTO", "fictive")
    ledger.add_movement(conn, fic, {"ts": "2026-01-05", "kind": "deposit", "amount": 5_000})
    h = pr.resolve_holdings(conn, _provider(series), "real")
    assert {r["symbol"] for r in h["rows"]} >= {"A0"} and sum(r["weight"] for r in h["rows"]) + h["cash"] / h["total"] == pytest.approx(1.0)
    assert any(r["is_term_deposit"] for r in h["rows"]) and set(pr.risky_weights(h)) == {"A0"}
    assert pr.resolve_holdings(conn, _provider(series), "fictive")["total"] == pytest.approx(5_000)
    assert pr.resolve_holdings(conn, _provider(series), real)["source"] == real and len(h["accounts"]) == 2
    assert pr.resolve_holdings(conn, _provider(series), "acc_unknown")["rows"] == []
    assert h["warnings"] == []


def test_negative_cash_does_not_produce_weights_above_one(tmp_path):
    conn = trackdb.connect(str(tmp_path / "w.db"))
    series = _prices()
    acc = ledger.create_account(conn, "Incomplet", "CTO", "real")
    ledger.add_movement(conn, acc, {"ts": "2026-01-05", "kind": "deposit", "amount": 1_000})
    ledger.add_movement(conn, acc, {"ts": "2026-01-06", "kind": "buy", "symbol": "A0", "quantity": 100, "price": float(series["A0"].iloc[-1])})
    h = pr.resolve_holdings(conn, _provider(series), "real")
    assert h["cash"] < 0 and h["warnings"] == ["negative_cash"]
    assert sum(r["weight"] for r in h["rows"]) == pytest.approx(1.0) and pr.risk_report(h, _provider(series))["warnings"] == ["negative_cash"]


def test_ledoit_wolf_is_estimated_once_per_window_whatever_the_number_of_methods(monkeypatch):
    """OP6 : une seule règle comparée (HRP) lit la covariance ; aucune fenêtre n'est estimée deux fois."""
    windows = []
    real = pr._ledoit_wolf
    monkeypatch.setattr(pr, "_ledoit_wolf", lambda df: windows.append((df.index[0], df.index[-1])) or real(df))
    series = _prices()
    holdings = {"source": "t", "total": 1.0, "rows": [{"symbol": s, "weight": 0.25, "is_term_deposit": False} for s in list(series)[:4]]}
    out = pr.backtest(holdings, series.get, n_boot=5)
    assert out["available"] and len(windows) == len(set(windows)) == -(-out["n_days"] // out["rebalance_days"])
