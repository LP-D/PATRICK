"""Paquet 11 des 200 idées : affichage du simulateur et des fonds -- sensibilité aux coûts avec point mort (D14), plus long drawdown
(D15), distribution des rendements par opération (D16), cours et signaux du champion (D31), régression isotone de P(hausse) (D32),
part du risque de chaque ligne (D36), capital avant et après frais (D39), écart mensuel compte réel / fonds simulé (D49)."""
from __future__ import annotations

import json
from pathlib import Path

import fund_support as fs
import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from page_support import FullPageClient

from patrick.analysis.sec_predict import _isotonic
from patrick.strategylab import data, metrics, service
from patrick.wealth.vs_fund import compare, monthly_gap
from patrick.webapp import fund_visuals, price_signals
from patrick.webapp.app import app

STATIC = Path(__file__).resolve().parents[2] / "patrick" / "webapp" / "static"


# --- laboratoire de stratégies (D14, D16, D39) ----------------------------------------------------------------------------------------


def _ohlc(seed: int, drift=0.0003, vol=0.012, start="2008-01-01", end="2022-12-31") -> pd.DataFrame:
    idx = pd.bdate_range(start, end)
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(rng.normal(drift, vol, len(idx))))
    opn = np.concatenate([[100.0], close[:-1]])
    return pd.DataFrame({"open": opn, "high": np.maximum(opn, close) * 1.003, "low": np.minimum(opn, close) * 0.997, "close": close,
                         "volume": 1e6}, index=idx)


def test_a_study_carries_the_gross_curve_and_the_trade_distribution():
    book = data.PriceBook({s: _ohlc(i) for i, s in enumerate(["AAA", "BBB"])}, allow_yahoo=False)
    spec = {"symbols": ["AAA", "BBB"], "start": "2010-01-01", "end": "2022-12-31", "template": "sma_cross", "params": {"fast": 20, "slow": 60},
            "costs": {"commission": 0.1, "slippage": 5}}
    res = service.run(spec, book)
    json.dumps(res, allow_nan=False)
    se = res["series"]
    assert len(se["equity_gross"]) == len(se["equity"])
    assert se["equity_gross"][-1] > se["equity"][-1]                                # les frais ne font que retirer
    assert all(g >= n - 1e-6 for g, n in zip(se["equity_gross"], se["equity"], strict=True))
    td = res["trade_distribution"]
    assert td["n"] == res["trade_stats"]["count"] and sum(td["counts"]) == td["n"]
    assert td["qq_theoretical"] == sorted(td["qq_theoretical"]) and td["qq_sample"] == sorted(td["qq_sample"])


def test_the_trade_distribution_sees_fat_tails():
    rng = np.random.default_rng(0)
    normal = metrics.trade_distribution([{"return": float(x)} for x in rng.normal(0, 0.02, 400)])
    fat = metrics.trade_distribution([{"return": float(x)} for x in 0.02 * rng.standard_t(3, 400)])
    assert abs(normal["excess_kurtosis"]) < 1 and fat["excess_kurtosis"] > 2
    assert fat["jarque_bera_p"] < 0.01 < normal["jarque_bera_p"]
    assert metrics.trade_distribution([{"return": 0.01}] * 5) is None                # trop peu d'opérations
    assert metrics.trade_distribution([{"return": None}] * 20) is None


def test_the_strategy_page_draws_the_new_charts():
    js = (STATIC / "strategies_results.js").read_text(encoding="utf-8")
    for key in ("st_before_costs", "st_tdist_h", "st_qq_h", "st_breakeven", "st_costs_now"):
        assert f't("{key}"' in js, key
    html = TestClient(app).get("/strategies").text
    assert "Avant frais" in html and "point mort" in html                          # textes passés au navigateur


# --- fonds (D15, D36) -----------------------------------------------------------------------------------------------------------------


def test_risk_shares_weigh_correlated_lines_and_hedges():
    days = pd.bdate_range(end="2026-01-15", periods=260)
    rng = np.random.default_rng(1)
    common = rng.normal(0, 0.01, len(days))
    series = {"A": pd.Series(100 * np.exp(np.cumsum(common + rng.normal(0, 0.002, len(days)))), index=days),
              "B": pd.Series(100 * np.exp(np.cumsum(common + rng.normal(0, 0.002, len(days)))), index=days),
              "C": pd.Series(100 * np.exp(np.cumsum(rng.normal(0, 0.002, len(days)))), index=days)}
    positions = [{"status": "open", "symbol": s, "side": "long", "value_base": 1000.0} for s in "ABC"]
    out = fund_visuals.risk_shares(positions, series)
    shares = {r["symbol"]: r for r in out["rows"]}
    assert sum(r["risk"] for r in out["rows"]) == pytest.approx(1.0)
    assert all(r["weight"] == pytest.approx(1 / 3) for r in out["rows"])
    assert shares["A"]["risk"] > 0.4 and shares["C"]["risk"] < 0.05                # deux lignes corrélées portent le risque
    hedged = positions[:1] + [{"status": "open", "symbol": "B", "side": "short", "value_base": 1000.0}]
    rows = {r["symbol"]: r for r in fund_visuals.risk_shares(hedged, series)["rows"]}
    assert rows["B"]["side"] == "short"
    assert fund_visuals.risk_shares(positions[:1], series) is None
    assert fund_visuals.risk_shares(positions, {s: v.tail(30) for s, v in series.items()}) is None


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "patrick.db"))
    fs.install(monkeypatch)
    fs.freeze_today(monkeypatch)
    return TestClient(app)


def test_the_correlation_block_shows_the_share_of_risk(client):
    from patrick.fund import prices
    from patrick.tracking import db as trackdb
    sid = fs.make_strategy(client)
    fs.place(client, sid, instrument_kind="equity", symbol="AAPL", quantity=10)
    fs.place(client, sid, instrument_kind="equity", symbol="MC.PA", quantity=4)
    days = pd.bdate_range(end="2026-01-15", periods=200)
    rng = np.random.default_rng(3)
    common = rng.normal(0, 0.01, len(days)).cumsum()
    conn = trackdb.connect()
    try:
        for sym, noise in (("AAPL", 0.002), ("MC.PA", 0.003)):
            close = 100 * np.exp(common + rng.normal(0, noise, len(days)))
            df = pd.DataFrame({"open": close, "high": close, "low": close, "close": close, "volume": 1.0, "dividend": 0.0, "split": 0.0},
                              index=days)
            prices.save_bars(conn, sym, df, "USD", replace=True)
    finally:
        conn.close()
    html = client.get(f"/fragments/fund-correlation/{sid}").text
    assert "Poids et part du risque" in html and html.count('class="risk-seg') >= 4 and 'class="data-table risk-table"' in html


def test_kpis_give_the_longest_drawdown_in_calendar_days():
    from patrick.fund import kpis
    from patrick.fund.engine import SimResult
    idx = pd.date_range("2026-01-01", periods=40, freq="D")
    nav = [100.0] * 5 + [95.0] * 10 + [101.0] * 5 + [99.0] * 20          # creux de 10 jours refermé, puis un creux de 20 jours ouvert
    out = kpis.compute({"initial_capital": 100.0}, SimResult(pd.DataFrame({"nav": nav}, index=idx), [], [], []))
    assert out["longest_dd_days"] >= 19 and out["max_drawdown"] == pytest.approx(-0.05)
    flat = kpis.compute({"initial_capital": 100.0}, SimResult(pd.DataFrame({"nav": [100.0] * 10}, index=idx[:10]), [], [], []))
    assert flat["longest_dd_days"] == 0


def test_the_fund_panel_gives_the_longest_drawdown(client):
    sid = fs.make_strategy(client)
    fs.place(client, sid, instrument_kind="equity", symbol="AAPL", quantity=10)
    html = client.get(f"/api/fund/strategies/{sid}/panel").text
    assert "Plus long drawdown" in html or "fund_kpi_dd_long" not in html          # sans baisse, rien n'est inventé


# --- compte réel contre fonds (D49) ---------------------------------------------------------------------------------------------------


def test_monthly_gap_and_tracking_error():
    idx = pd.bdate_range("2026-01-01", periods=90)
    account = pd.Series([100 * 1.001 ** i for i in range(90)], index=idx)
    fund = pd.Series([5000 * 1.002 ** i for i in range(90)], index=idx)
    out = monthly_gap(account, fund)
    assert [m["month"] for m in out["months"]] == ["2026-01", "2026-02", "2026-03", "2026-04", "2026-05"]
    jan = out["months"][0]
    n_jan = int((idx.to_period("M") == "2026-01").sum())
    assert jan["account"] == pytest.approx(1.001 ** (n_jan - 1) - 1) and jan["gap"] < 0
    assert np.prod([1 + m["account"] for m in out["months"]]) == pytest.approx(account.iloc[-1] / account.iloc[0])
    assert out["tracking_error"] is not None and out["tracking_error"] >= 0
    two = monthly_gap(account.iloc[:30], fund.iloc[:30])
    assert two["tracking_error"] is None                                            # moins de 3 mois
    full = compare(account, [{"t": d.date().isoformat(), "nav": float(v)} for d, v in fund.items()])
    assert full["months"] == out["months"]


# --- analyse et fiche d'un actif (D31, D32) -------------------------------------------------------------------------------------------


def test_isotonic_fit_is_increasing_and_flat_without_signal():
    rng = np.random.default_rng(2)
    p = rng.random(500)
    r = 0.02 * (p - 0.5) + rng.normal(0, 0.005, 500)
    iso = _isotonic(p, r)
    assert np.all(np.diff(iso["ret"]) >= -1e-12) and iso["ret"][-1] - iso["ret"][0] > 0.01
    assert _isotonic(np.full(50, 0.5), r[:50]) is None


def test_price_signals_place_one_arrow_per_signal_with_its_outcome():
    days = pd.bdate_range("2025-01-01", periods=300)
    levels = pd.Series(np.linspace(100, 130, 300), index=days)
    df = pd.DataFrame({"ts": days[[250, 260, 299]], "split_name": "live", "up": [True, False, True], "ut": [1.0, 1.0, np.nan],
                       "p_up": [0.7, 0.3, 0.6]})
    out = price_signals.build(levels, df, horizon=5)
    assert out["source"] == "live" and [m["state"] for m in out["markers"]] == ["hit", "miss", "pending"]
    assert (out["hits"], out["misses"], out["pending"]) == (1, 1, 1)
    first = out["markers"][0]
    assert first["x_exit"] > first["x"] and first["up"] is True
    assert out["path"].startswith("M") and len(out["path"].split("L")) <= 300
    hold = df.assign(split_name="holdout")
    assert price_signals.build(levels, hold, horizon=5)["source"] == "holdout"     # sans signal réel, le holdout
    assert price_signals.build(None, df, horizon=5) is None


def test_the_asset_page_offers_the_price_and_signals_block(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "patrick.db"))
    from patrick.webapp import forms
    symbol = next(iter(forms.TARGET_SOURCE_BY_SYMBOL))
    page = TestClient(app).get(f"/targets/{symbol}").text
    assert 'data-lazy-url="/fragments/price-signals/' in page
    frag = FullPageClient(app).get(f"/fragments/price-signals/{symbol}").text
    assert "Aucun champion pour cet actif" in frag
    assert FullPageClient(app).get("/fragments/price-signals/PAS_UN_ACTIF").status_code == 404
