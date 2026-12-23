"""OP1 : l'aperçu d'un ordre ne rejoue plus deux fois la stratégie. La référence (chronologie sans l'ordre candidat) ne sert qu'à écarter les
violations déjà présentes : inutile quand le rejeu n'en a aucune, gardée en mémoire sinon -- et toujours égale à un rejeu neuf."""
from __future__ import annotations

import datetime as dt
from concurrent.futures import ThreadPoolExecutor

import fund_support as fs
import pandas as pd
import pytest

from patrick.fund import engine, prices, rules, service, store

TODAY = dt.date(2026, 1, 16)


@pytest.fixture(autouse=True)
def _quotes(monkeypatch):
    fs.install(monkeypatch)
    rules.clear_baselines()


@pytest.fixture
def simulations(monkeypatch):
    calls = []
    real = engine.simulate

    def counted(strategy, orders, market, end=None):
        calls.append(len(orders))
        return real(strategy, orders, market, end=end)
    monkeypatch.setattr(engine, "simulate", counted)
    return calls


def req(sid, symbol="MC.PA", **kw):
    return {"strategy_id": sid, "instrument_kind": "equity", "symbol": symbol, "side": "long", "date": "2026-01-07",
            "position_id": "pos_0123456789", "fees_mode": "manual", "fees": 1, "quantity": 2, **kw}


def cto(conn, capital=100_000):
    return store.create_strategy(conn, "Macro CTO", "CTO", capital, "2026-01-05")


def test_a_valid_order_is_simulated_once(conn, simulations):
    sid = cto(conn)
    assert service.quote(conn, req(sid), TODAY)["ok"]
    assert len(simulations) == 1


def test_a_refused_order_replays_the_reference_only_once(conn, simulations):
    sid = cto(conn)
    first = service.quote(conn, req(sid, quantity=5000), TODAY)
    assert not first["ok"] and simulations.count(0) == 1                            # la référence : aucun ordre
    second = service.quote(conn, req(sid, quantity=6000), TODAY)                    # seule la quantité change : même référence
    third = service.quote(conn, req(sid, "TTE.PA", quantity=60_000), TODAY)         # autre titre candidat : la référence ne le lit pas
    assert not second["ok"] and not third["ok"] and simulations.count(0) == 1
    assert len(simulations) < 40                                                    # essais de la quantité qui passerait (AM1) : quelques rejeux


def _anomaly(conn):
    """Stratégie qui porte déjà une anomalie : son capital a été réduit après un achat."""
    sid = cto(conn)
    service.place_order(conn, req(sid, "AAPL", position_id="pos_aaaaaaaaaa", quantity=20), TODAY)
    service.place_order(conn, {"strategy_id": sid, "instrument_kind": "cfd", "symbol": "^GSPC", "side": "long", "date": "2026-01-08",
                               "quantity": 2, "position_id": "pos_bbbbbbbbbb", "spec": {"leverage": 5}}, TODAY)
    conn.execute("UPDATE fund_strategy SET initial_capital = 3000 WHERE strategy_id = ?", (sid,))
    conn.commit()
    return sid


def _context(conn, sid, candidate_symbol="MC.PA", **kw):
    prep = service._prepare(conn, req(sid, candidate_symbol, **kw), TODAY)
    market, _ = prices.build_market(conn, prep["orders"] + [prep["candidate"]], "EUR", opened_on="2026-01-05")
    return prep["strategy"], prep["orders"], prep["candidate"], market


def _fresh(strategy, orders, candidate, market, today):
    """Le calcul d'avant OP1 : référence rejouée à chaque fois."""
    return rules.validate(strategy, orders, candidate, market, today, baseline=engine.simulate(strategy, orders, market, end=today))[0]


def test_an_old_anomaly_still_does_not_block_and_the_answer_equals_a_fresh_replay(conn):
    sid = _anomaly(conn)
    for kw in ({"date": "2026-01-12"}, {"date": "2026-01-12", "quantity": 5000}, {"date": "2026-01-06"}, {"symbol": "AAPL", "date": "2026-01-07"}):
        symbol = kw.pop("symbol", "MC.PA")
        args = _context(conn, sid, symbol, **kw)
        for _ in range(2):                                                          # calculée, puis relue
            assert rules.validate(*args, TODAY)[0] == _fresh(*args, TODAY)
    assert engine.simulate(*_context(conn, sid)[:2], args[3], end=TODAY).violations  # l'anomalie existe bien


def _changed(name, strategy, orders, market, today):
    if name == "order":
        orders = [{**orders[0], "quantity": orders[0]["quantity"] + 1}, *orders[1:]]
    elif name == "strategy":
        strategy = {**strategy, "initial_capital": 2000.0}
    elif name == "close":
        market.bars["AAPL"] = market.bars["AAPL"].assign(close=lambda d: d["close"] * 1.5)
    elif name == "split":
        market.bars["AAPL"] = market.bars["AAPL"].assign(split=lambda d: (d.index == pd.Timestamp("2026-01-13")) * 2.0)
    elif name == "sessions":
        market.bars["AAPL"] = market.bars["AAPL"].iloc[5:]
    elif name == "fx":
        market.fx["USD"] = market.fx["USD"] * 1.5
    elif name == "rate":
        market.ref_rates = {"USD": 0.2}
    elif name == "rate_history":
        market.ref_rate_history = {"USD": pd.Series([0.3], index=pd.DatetimeIndex(["2026-01-01"]))}
    elif name == "today":
        today = dt.date(2026, 1, 14)
    return strategy, orders, market, today


@pytest.mark.parametrize("name", ["order", "strategy", "close", "split", "sessions", "fx", "rate", "rate_history", "today"])
def test_everything_that_can_change_the_reference_forces_a_new_replay(conn, simulations, name):
    strategy, orders, _, market = _context(conn, _anomaly(conn))
    rules.baseline_violations(strategy, orders, market, TODAY)
    before = len(simulations)
    rules.baseline_violations(strategy, orders, market, TODAY)
    assert len(simulations) == before                                               # rien n'a changé : relue
    strategy, orders, market, today = _changed(name, strategy, orders, market, TODAY)
    seen = rules.baseline_violations(strategy, orders, market, today)
    assert len(simulations) == before + 1
    assert list(seen) == [(v["day"], v["message"]) for v in engine.simulate(strategy, orders, market, end=today).violations]


def test_a_correction_compares_with_the_timeline_that_holds_the_corrected_order(conn):
    sid = _anomaly(conn)
    order = next(o for o in store.list_orders(conn, sid) if o["action"] == "open" and o["symbol"] == "AAPL")
    strategy, orders, _, market = _context(conn, sid)
    for quantity in (10.0, 500.0):
        candidate = {**order, "quantity": quantity}
        for _ in range(2):
            assert rules.validate(strategy, orders, candidate, market, TODAY)[0] == _fresh(strategy, orders, candidate, market, TODAY)


def test_the_cache_is_bounded_and_safe_between_threads(conn):
    strategy, orders, _, market = _context(conn, _anomaly(conn))
    capitals = [2000.0 + i for i in range(rules.MAX_BASELINES + 4)] * 3
    expected = {c: [(v["day"], v["message"]) for v in engine.simulate({**strategy, "initial_capital": c}, orders, market, end=TODAY).violations]
                for c in set(capitals)}
    with ThreadPoolExecutor(4) as pool:
        got = list(pool.map(lambda c: (c, list(rules.baseline_violations({**strategy, "initial_capital": c}, orders, market, TODAY))), capitals))
    assert all(seen == expected[c] for c, seen in got)
    assert len(rules._BASELINES) <= rules.MAX_BASELINES
