"""Rejeu d'un fonds et préparation d'ordres figés (VF25, 2027-01-01) : valeurs relevées AVANT le découpage de `engine.simulate` et de
`service._prepare`. Elles couvrent tous les instruments et toutes les étapes d'une journée ; une différence, même au centime, veut dire que
des ordres, des frais ou des valeurs de fonds ont changé."""
from __future__ import annotations

import datetime as dt

import fund_support as fs
import numpy as np
import pandas as pd
import pytest

from patrick.fund import engine, service, store


def _bars(seed: int, n: int = 60) -> pd.DataFrame:
    idx = pd.bdate_range("2026-01-01", periods=n)
    close = 100 + 6 * np.sin(np.arange(n) / 5 + seed) + 0.1 * np.arange(n)
    return pd.DataFrame({"open": close - 0.5, "high": close + 1, "low": close - 1, "close": close, "volume": 1e6,
                         "dividend": np.where(np.arange(n) == 20, 0.8, 0.0), "split": np.where(np.arange(n) == 30, 2.0 * (seed == 1), 0.0)}, index=idx)


def _replay():
    bars = {"ACT": _bars(0), "ETF": _bars(1), "CFD": _bars(2), "FUT": _bars(3)}
    days = bars["ACT"].index
    fx = {"USD": pd.Series(0.9 + 0.001 * np.arange(60), index=days)}

    def order(n, i, action, pos, symbol, kind, qty=0.0, side="long", currency="EUR", **spec):
        return {"order_id": n, "ts": days[i].date().isoformat(), "action": action, "position_id": pos, "symbol": symbol, "instrument_kind": kind,
                "side": side, "currency": currency, "fx_rate": 1.0 if currency == "EUR" else float(fx["USD"].iloc[i]), "quantity": qty,
                "price": float(bars[symbol]["close"].iloc[i]), "fees": 1.25, "spec": spec}
    orders = [order(1, 2, "open", "a", "ACT", "equity", 20), order(2, 8, "increase", "a", "ACT", "equity", 5),
              order(3, 40, "reduce", "a", "ACT", "equity", 10), order(4, 3, "open", "b", "ETF", "etf", 10, currency="USD"),
              order(5, 45, "close", "b", "ETF", "etf", currency="USD"),
              order(6, 4, "open", "c", "CFD", "cfd", 12.5, side="short", currency="USD", leverage=5, stop=130.0, target=96.0),
              order(7, 5, "open", "d", "CFD", "cfd", 3, leverage=2, stop=60.0), order(8, 12, "modify", "d", "CFD", "cfd", stop=95.5),
              order(9, 6, "open", "e", "FUT", "future", 2, currency="USD", multiplier=5, margin_per_unit=150.0, expiry=days[35].date().isoformat()),
              order(10, 10, "increase", "e", "FUT", "future", 1, currency="USD"), order(11, 15, "reduce", "e", "FUT", "future", 1, currency="USD"),
              order(12, 50, "reduce", "a", "ACT", "equity", 40), order(13, 52, "close", "zz", "ACT", "equity")]
    strategy = {"strategy_id": "s", "initial_capital": 4000.0, "opened_on": "2026-01-02"}
    return engine.simulate(strategy, orders, engine.MarketData(bars=bars, fx=fx), end=days[-1])


SUMS = {'cash': 107900.69517928532,
 'equity_value': 190548.999753124,
 'cfd_unrealized': 100.08928284039547,
 'nav': 298549.7842152498,
 'margin_used': 11220.346756123403,
 'buying_power': 96780.43770600233,
 'gross_exposure': 229198.25504529162,
 'net_exposure': 215634.14363186568,
 'fees_cum': 669.67,
 'dividends_cum': 1388.8,
 'financing_cum': 2.4677020443408852}
POSITIONS = {'a': ('closed', '2026-03-12'),
 'b': ('closed', '2026-03-05'),
 'c': ('target', '2026-01-15'),
 'd': ('stop', '2026-01-20'),
 'e': ('expired', '2026-02-19')}


def test_the_replay_keeps_every_value():
    out = _replay()
    assert {c: float(v) for c, v in out.daily.sum().items()} == pytest.approx(SUMS, rel=1e-9)
    assert {p["position_id"]: (p["status"], p["closed_on"]) for p in out.positions} == POSITIONS
    assert [v["rule"] for v in out.violations] == ["funds", "funds", "oversell", "position"]
    assert {s for s, _ in POSITIONS.values()} >= {"closed", "target", "stop", "expired"}


ORDERS = (
    {"instrument_kind": "equity", "symbol": "MC.PA", "side": "long", "amount": 5000},
    {"instrument_kind": "equity", "symbol": "AAPL", "side": "long", "max_loss": 300, "loss_stop": 270},
    {"instrument_kind": "cfd", "symbol": "AAPL", "side": "short", "quantity": 2.5, "spec": {"leverage": 3}},
    {"instrument_kind": "future", "side": "long", "quantity": 1, "spec": {"root": "ES", "year": 2026, "month": 12}},
    {"instrument_kind": "equity", "symbol": "VOD.L", "side": "long", "quantity": 40, "fees_mode": "manual", "fees": 2},
)
PREPARED = [('2026-03-10', 6.0, 800.5, 1.0, 3.36, 0.0),
 ('2026-03-10', 31.0, 280.4, 0.8471704506946797, 11.66, 296.44775330396413),
 ('2026-03-10', 2.5, 280.4, 0.8471704506946797, 0.2, 0.0),
 ('2026-03-10', 1.0, 6603.0, 0.8471704506946797, 5.6, 0.0),
 ('2026-03-10', 40.0, 0.7402, 1.1764705882352942, 2.0, 0.0)]


def _prepared(conn, monkeypatch) -> list[tuple]:
    fs.install(monkeypatch)
    sid = store.create_strategy(conn, "Figé", "CTO", 100_000, "2026-01-05")
    out = []
    for n, req in enumerate(ORDERS):
        prep = service._prepare(conn, {"strategy_id": sid, "action": "open", "date": "2026-03-10", "fee_seed": 7 + n, **req}, dt.date(2026, 3, 20))
        c = prep["candidate"]
        out.append((c["ts"], c["quantity"], c["price"], c["fx_rate"], c["fees"], prep["planned_loss"] or 0.0))
    return out


def test_prepared_orders_keep_their_size_price_and_fees(conn, monkeypatch):
    for got, expected in zip(_prepared(conn, monkeypatch), PREPARED, strict=True):
        assert got[0] == expected[0] and got[1:] == pytest.approx(expected[1:], rel=1e-9)
