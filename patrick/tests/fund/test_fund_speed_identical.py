"""Vague 4, OP2 à OP4 et OP20 : lecture groupée, téléchargements de front et moteur allégé, à résultats strictement identiques."""
from __future__ import annotations

import datetime as dt
import threading

import fund_support as fs
import numpy as np
import pandas as pd
import pytest

from patrick.fund import engine, prices, service, store

NOW = dt.datetime.now(dt.UTC)


@pytest.fixture(autouse=True)
def _quotes(monkeypatch):
    fs.install(monkeypatch)


class PlainMarket(engine.MarketData):
    """Les questions du moteur posées au tableau lui-même, sans rien garder en mémoire : la définition que le moteur doit respecter."""

    def split_factor_after(self, symbol, day):
        df = self.bars.get(symbol)
        after = df["split"][(df.index > day) & (df["split"] > 0)] if df is not None else []
        return float(np.prod(after.to_numpy(dtype=float))) if len(after) else 1.0

    def dividend_on(self, symbol, day):
        df = self.bars.get(symbol)
        if df is None or day not in df.index or pd.isna(df.loc[day, "dividend"]):
            return 0.0
        return float(df.loc[day, "dividend"])

    def range_on(self, symbol, day):
        df = self.bars.get(symbol)
        if df is None or day not in df.index or df.loc[day, ["open", "high", "low"]].isna().any():
            return None
        return tuple(float(df.loc[day, k]) for k in ("open", "high", "low"))

    def weekend_sessions(self, symbol):
        df = self.bars.get(symbol)
        return None if df is None else df.index[df.index.dayofweek >= 5]


def _random_market(rng) -> dict:
    bars = {}
    for symbol, weekend in (("AAA", False), ("BBB", False), ("COIN", True), ("FUT", False)):
        idx = pd.date_range("2026-01-01", "2026-04-30") if weekend else pd.bdate_range("2026-01-01", "2026-04-30")
        close = 100 * np.exp(np.cumsum(rng.normal(0, 0.03, len(idx))))
        df = pd.DataFrame({"open": close * rng.uniform(0.98, 1.02, len(idx)), "close": close, "volume": 1e6,
                           "dividend": np.where(rng.random(len(idx)) < 0.05, 0.7, 0.0), "split": 0.0}, index=idx)
        df["high"], df["low"] = df[["open", "close"]].max(axis=1) * 1.01, df[["open", "close"]].min(axis=1) * 0.99
        df.loc[df.index[rng.integers(5, 60, 2)], ["high", "dividend"]] = np.nan
        if symbol == "BBB":
            df.loc[df.index[40], "split"], df.loc[df.index[55], "split"] = 2.0, 3.0
        bars[symbol] = df
    return bars


@pytest.mark.parametrize("seed", range(6))
def test_engine_answers_exactly_like_the_plain_reading(seed):
    rng = np.random.default_rng(seed)
    bars = _random_market(rng)
    fx = {"USD": bars["COIN"]["close"] / 110}
    orders = []
    for n in range(60):
        symbol = str(rng.choice(["AAA", "BBB", "COIN", "FUT"]))
        kind = {"AAA": "equity", "BBB": "etf", "COIN": "cfd", "FUT": "future"}[symbol]
        days = bars[symbol].index
        a = int(rng.integers(0, len(days) - 10))
        b = a + int(rng.integers(0, 9))
        price = float(bars[symbol]["close"].iloc[a])
        spec = {} if kind in engine.EQUITY_KINDS else {"stop": price * 0.95, "target": price * 1.06, "leverage": 5, "multiplier": 2, "margin_per_unit": 9}
        common = {"position_id": f"p{n}", "symbol": symbol, "instrument_kind": kind, "side": "short" if spec and n % 2 else "long",
                  "currency": "USD" if n % 3 else "EUR", "fx_rate": 0.9 if n % 3 else 1.0, "fees": 1.5}
        orders.append({**common, "order_id": 2 * n, "ts": days[a].date().isoformat(), "action": "open", "quantity": 1.0 + n % 7, "price": price, "spec": spec})
        if n % 4:
            orders.append({**common, "order_id": 2 * n + 1, "ts": days[b].date().isoformat(), "action": "reduce" if n % 5 == 0 else "close",
                           "quantity": 0.5, "price": float(bars[symbol]["close"].iloc[b]), "spec": {}})
    strategy = {"strategy_id": "s", "initial_capital": 20_000, "opened_on": "2026-01-02"}
    fast, plain = (engine.simulate(strategy, orders, cls(bars=bars, fx=fx), end="2026-04-28") for cls in (engine.MarketData, PlainMarket))
    pd.testing.assert_frame_equal(fast.daily, plain.daily, check_exact=True)
    assert repr(fast.positions) == repr(plain.positions)
    assert (fast.violations, fast.alert_days) == (plain.violations, plain.alert_days)
    assert {p["status"] for p in fast.positions} >= {"open", "closed", "stop"} and fast.daily["dividends_cum"].iloc[-1] > 0


def test_a_replaced_table_is_read_again():
    bars = _random_market(np.random.default_rng(0))
    market = engine.MarketData(bars=bars)
    day = bars["AAA"].index[10]
    market.dividend_on("AAA", day), market.range_on("AAA", day)
    bars["AAA"] = bars["AAA"].assign(dividend=4.0, open=1.0, high=2.0, low=0.5)
    assert market.dividend_on("AAA", day) == 4.0 and market.range_on("AAA", day) == (1.0, 2.0, 0.5)


def test_one_reading_gives_the_same_tables(conn):
    names = ["MC.PA", "AAPL", "EURUSD=X", "VOD.L"]
    for s in names:
        prices.ensure_bars(conn, s)
    for since in (None, "2026-01-01"):
        many = prices.load_many(conn, [*names, "INCONNU"], since)
        assert set(many) == set(names)
        for s in names:
            pd.testing.assert_frame_equal(many[s], prices.load_bars(conn, s, since), check_exact=True)
    assert prices.load_many(conn, [], None) == {} == prices.load_many(conn, ["INCONNU"], None)


def _age(conn, hours):
    stamp = (NOW - dt.timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M:%S")
    with conn:
        conn.execute("UPDATE fund_price_meta SET refreshed_at = ?", (stamp,))


def test_a_fresh_market_costs_one_query_per_group(conn):
    names = ["MC.PA", "AAPL", "TTE.PA"]
    prices.ensure_many(conn, names)
    fs.CALLS.clear()
    seen = []
    conn.set_trace_callback(lambda q: seen.append(q) if "FROM fund_price " in q else None)
    prices.ensure_many(conn, names)
    conn.set_trace_callback(None)
    assert len(seen) == 1 and fs.CALLS == []


def test_stale_symbols_are_downloaded_side_by_side_and_written_here(conn, monkeypatch):
    names = ["MC.PA", "AAPL", "TTE.PA", "VOD.L", "INCONNU"]
    alone = {s: prices.ensure_bars(conn, s) for s in names}
    _age(conn, 12)
    prices._FAILED_UNTIL.clear()
    fs.CALLS.clear()
    waiting, writers = threading.Barrier(prices.REFRESH_THREADS, timeout=5), []

    def slow(symbol, start=None):
        if symbol != "INCONNU":
            waiting.wait()                              # ne passe que si les quatre téléchargements sont en cours en même temps
        return fs.fake_download(symbol, start)
    monkeypatch.setattr(prices, "download_bars", slow)
    real = prices.save_bars
    monkeypatch.setattr(prices, "save_bars", lambda *a, **k: writers.append(threading.get_ident()) or real(*a, **k))
    together = prices.ensure_many(conn, names)
    assert sorted(s for s, _ in fs.CALLS) == sorted(names) and set(writers) == {threading.get_ident()}
    assert all(start for s, start in fs.CALLS if s != "INCONNU")                    # toujours la fin de l'historique seulement
    for s in names:
        assert (together[s].status, together[s].currency) == (alone[s].status, alone[s].currency)
        if alone[s].df is not None:
            pd.testing.assert_frame_equal(together[s].df, alone[s].df, check_exact=True)
    fs.CALLS.clear()
    prices.ensure_many(conn, names)
    assert fs.CALLS == []                                                           # frais, ou échec trop récent pour être retenté


def test_overview_counts_the_choices_once(conn, monkeypatch):
    for name in ("A", "B", "C"):
        store.create_strategy(conn, name, "CTO", 100_000, "2026-01-05")
    alone = [service.strategy_snapshot(conn, s, fs.TODAY)["kpis"] for s in store.list_strategies(conn)]
    calls, real = [], service._classes_compared
    monkeypatch.setattr(service, "_classes_compared", lambda c: calls.append(1) or real(c))
    assert repr([s["kpis"] for s in service.overview(conn, today=fs.TODAY)["strategies"]]) == repr(alone)
    assert len(calls) == 1
