"""Vague 4 : impact de marché en racine carrée (QT1), taille limite d'un fonds (QT2), repères et résultats des ordres (AF3, AF4)."""
from __future__ import annotations

import fund_support as fs
import numpy as np
import pandas as pd
import pytest

from patrick.fund import fees, insight, kpis, prices, service, store


@pytest.fixture(autouse=True)
def _quotes(monkeypatch):
    fs.install(monkeypatch)
    monkeypatch.setattr(prices, "download_bars", _wobbling)


def _wobbling(symbol, start=None):
    """Cours factices avec une vraie volatilité (la dérive seule n'en a presque pas) et un volume modeste."""
    df, ccy = fs.fake_download(symbol, start)
    if df is not None:
        swing = 1 + 0.02 * np.where(np.arange(len(df)) % 2, 1, -1)
        df = df.assign(volume=50_000.0, **{c: df[c] * swing for c in ("open", "high", "low", "close")})
    return df, ccy


def _strategy(conn, category="lab", **kw):
    return store.create_strategy(conn, "Labo", "CTO", 1_000_000, "2026-01-05", category=category, **kw)


def _req(sid, **kw):
    return {"strategy_id": sid, "instrument_kind": "equity", "symbol": "MC.PA", "side": "long", "quantity": 500, "date": "2026-01-08", **kw}


def _fees(conn, sid, **kw):
    return service.quote(conn, _req(sid, position_id="pos_0123456789", **kw), today=fs.TODAY)["preview"]["fees"]


def test_impact_grows_like_the_square_root_of_the_share_traded():
    one = fees.market_impact(1e5, 0.01, 0.02, 1.0)
    assert one == pytest.approx(1e5 * 0.02 * 0.1)
    assert fees.market_impact(4e5, 0.04, 0.02, 1.0) == pytest.approx(8 * one)              # taille ×4 : coût ×8
    assert fees.market_impact(1e5, 0.0, 0.02, 1.0) == fees.market_impact(1e5, 0.01, float("nan"), 1.0) == 0.0


def test_off_by_default_and_fees_unchanged(conn):
    sid = _strategy(conn)
    before = _fees(conn, sid)
    assert before["impact"] == 0 and store.get_strategy(conn, sid)["impact_coef"] is None
    store.set_impact(conn, sid, 1)
    after = _fees(conn, sid)
    bars = prices.ensure_bars(conn, "MC.PA").df
    vol = bars["close"][bars.index <= "2026-01-08"].tail(21).pct_change().std()
    assert after["impact"] == pytest.approx(500 * bars["close"].loc["2026-01-08"] * vol * np.sqrt(500 / 50_000), rel=1e-6)
    assert after["total"] == pytest.approx(before["total"] + after["impact"], abs=0.011)
    assert (after["commission"], after["spread"], after["fx"]) == (before["commission"], before["spread"], before["fx"])
    store.set_impact(conn, sid, "")
    assert _fees(conn, sid) == before


def test_impact_reads_nothing_after_the_order(conn):
    sid = _strategy(conn)
    store.set_impact(conn, sid, 1)
    before = _fees(conn, sid)["impact"]
    with conn:
        conn.execute("UPDATE fund_price SET volume = 1, close = close * 3 WHERE day > '2026-01-08'")
    assert _fees(conn, sid)["impact"] == before


def test_only_a_laboratory_fund_without_flat_fee_has_the_option(conn):
    with pytest.raises(store.FundError, match="laboratoire"):
        store.set_impact(conn, _strategy(conn, "quant"), 1)
    with pytest.raises(store.FundError, match="forfaitaires"):
        store.set_impact(conn, _strategy(conn, fee_flat=1), 1)
    for bad in (-1, 9, "x", True):
        with pytest.raises(store.FundError):
            store.set_impact(conn, _strategy(conn), bad)
    sid = _strategy(conn)
    store.set_impact(conn, sid, 1)
    assert _fees(conn, sid, instrument_kind="cfd", symbol="^GSPC", quantity=2)["impact"] == 0          # pas de volume qui ait un sens


def test_capacity_is_where_the_impact_eats_the_gain(conn):
    sid = _strategy(conn)
    service.place_order(conn, _req(sid), today=fs.TODAY)
    strategy, orders = store.get_strategy(conn, sid), store.list_orders(conn, sid)
    market, _ = prices.build_market(conn, orders, "EUR", opened_on="2026-01-05")
    cap = kpis.capacity(strategy, orders, market, 5_000.0)
    k = cap["multiple"]
    o = orders[0]
    bars = market.bars["MC.PA"]
    vol = bars["close"].pct_change().rolling(20, min_periods=5).std().loc[o["ts"]]
    at_limit = fees.market_impact(k * 500 * o["price"], k * 500 / 50_000, vol, 1.0)
    assert at_limit == pytest.approx(k * 5_000.0) and cap["capital"] == pytest.approx(k * 1_000_000) and cap["coverage"] == 1
    assert kpis.capacity(strategy, orders, market, -10.0)["reason"] == "no_gain"
    assert kpis.capacity(strategy, [], market, 10.0) is None
    paid = {**strategy, "impact_coef": 1.0}                                             # impact déjà déduit du gain : même limite
    assert kpis.capacity(paid, orders, market, 5_000.0 - cap["impact_now"])["multiple"] == pytest.approx(k)
    market.bars["MC.PA"] = bars.assign(volume=0.0)
    assert kpis.capacity(strategy, orders, market, 5_000.0)["reason"] == "no_volume"


def test_marks_and_results_of_the_orders(conn):
    sid = _strategy(conn)
    won = service.place_order(conn, _req(sid, quantity=1, price=10), today=fs.TODAY)["preview"]["position_id"]
    service.place_order(conn, {"strategy_id": sid, "action": "close", "position_id": won, "date": "2026-01-09"}, today=fs.TODAY)
    lost = service.place_order(conn, _req(sid, quantity=1, price=9000), today=fs.TODAY)["preview"]["position_id"]
    service.place_order(conn, {"strategy_id": sid, "action": "close", "position_id": lost, "date": "2026-01-09"}, today=fs.TODAY)
    short = service.place_order(conn, _req(sid, instrument_kind="cfd", symbol="^GSPC", side="short", quantity=1), today=fs.TODAY)["preview"]["position_id"]
    snap = service.strategy_snapshot(conn, store.get_strategy(conn, sid), fs.TODAY)
    assert insight.order_marks(snap["orders"]) == [{"t": "2026-01-08", "buy": 2, "sell": 1}, {"t": "2026-01-09", "buy": 0, "sell": 2}]
    results = insight.order_results(snap)
    assert [results[p]["result"] for p in (won, lost, short)] == ["gain", "loss", "open"]


def test_missing_schema_pieces_are_recreated(tmp_path):
    from patrick.tracking import db

    conn = db.connect(tmp_path / "x.db")
    conn.executescript("DROP TABLE fund_request; DROP TABLE wealth_corporate_action; ALTER TABLE fund_strategy DROP COLUMN impact_coef;")
    done = db.repair_schema_drift(conn, "une-base-jamais-vue")
    assert set(done) >= {"fund_request", "wealth_corporate_action", "fund_strategy.impact_coef"}
    assert pd.read_sql("SELECT * FROM fund_request", conn).empty
    assert store.list_strategies(conn) == []
