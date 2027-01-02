"""Page `/risque` et API `/api/risque/*` : lecture seule, paramètres bornés, cache court, aucune écriture dans le registre patrimoine."""
from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from test_portfolio_risk import _prices

from patrick.tracking import db as trackdb
from patrick.wealth import ledger
from patrick.webapp.app import app
from patrick.webapp.routes import risk as risk_routes


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "patrick.db"))
    series = _prices()
    monkeypatch.setattr(risk_routes.wealth_prices, "make_provider", lambda *a, **k: (lambda s: series.get(s)))
    risk_routes._cache.clear()
    risk_routes._provider.clear()
    conn = trackdb.connect()
    acc = ledger.create_account(conn, "PEA test", "PEA", "real")
    ledger.add_movement(conn, acc, {"ts": "2019-01-02", "kind": "deposit", "amount": 50_000})
    for sym, qty in (("A0", 100), ("A1", 80), ("A2", 60), ("A3", 40)):
        ledger.add_movement(conn, acc, {"ts": "2019-01-03", "kind": "buy", "symbol": sym, "quantity": qty, "price": float(series[sym].iloc[1])})
    conn.close()
    yield TestClient(app), acc
    risk_routes._cache.clear()
    risk_routes._provider.clear()


def _movement_count(acc: str) -> int:
    conn = trackdb.connect()
    try:
        return len(ledger.list_movements(conn, acc))
    finally:
        conn.close()


def test_page_and_navigation_entry(client):
    c, _ = client
    r = c.get("/risque")
    assert r.status_code == 200 and "rk-root" in r.text and 'href="/risque"' in c.get("/").text


def test_report_api_returns_finite_sections(client):
    c, acc = client
    before = _movement_count(acc)
    r = c.get("/api/risque/report?source=real&lookback=500")
    assert r.status_code == 200 and "NaN" not in r.text
    d = r.json()
    assert d["available"] and d["n_days"] == 500 and len(d["contributions"]) == 4 and len(d["stress"]) == 6 and len(d["var"]) == 4
    assert d["risky_share"] == pytest.approx(d["covered_weight"]) and 0 < d["risky_share"] <= 1
    assert _movement_count(acc) == before                                                            # lecture seule
    one = c.get(f"/api/risque/report?source={acc}&lookback=0").json()
    assert one["available"] and one["n_days"] > 500
    empty = c.get("/api/risque/report?source=fictive").json()
    assert empty["available"] is False and empty["risky_share"] == 0


def test_backtest_and_rebalance_api(client):
    c, _ = client
    bt = c.get("/api/risque/backtest?source=real&lookback=252&rebalance=21&cost=10")
    assert bt.status_code == 200 and "NaN" not in bt.text
    d = bt.json()
    assert d["available"] and [m["method"] for m in d["methods"]] == ["equal", "inv_vol", "hrp", "current"]
    gaps = c.get("/api/risque/rebalance?source=real&method=equal&tolerance=0.05&cost=10").json()
    assert gaps["available"] and len(gaps["rows"]) == 4 and abs(sum(r["gap"] for r in gaps["rows"])) < 1e-9


def test_parameters_are_validated(client):
    c, _ = client
    assert c.get("/api/risque/backtest?lookback=5").status_code == 422
    assert c.get("/api/risque/backtest?rebalance=0").status_code == 422
    assert c.get("/api/risque/backtest?cost=-1").status_code == 422
    assert c.get("/api/risque/report?lookback=-3").status_code == 422
    assert c.get("/api/risque/rebalance?method=magic").status_code == 422
    assert c.get("/api/risque/rebalance?tolerance=0.9").status_code == 422


def test_sources_lists_accounts_and_results_are_cached(client, monkeypatch):
    c, acc = client
    assert [s["account_id"] for s in c.get("/api/risque/sources").json()] == [acc]
    calls = []
    real = risk_routes.pr.risk_report
    monkeypatch.setattr(risk_routes.pr, "risk_report", lambda *a, **k: calls.append(1) or real(*a, **k))
    c.get("/api/risque/report?source=real&lookback=300")
    c.get("/api/risque/report?source=real&lookback=300")
    c.get("/api/risque/report?source=real&lookback=301")
    assert len(calls) == 2


def test_the_three_calls_of_a_page_share_one_price_provider(client, monkeypatch):
    c, _ = client
    made = []
    series = _prices()
    monkeypatch.setattr(risk_routes.wealth_prices, "make_provider", lambda *a, **k: made.append(1) or (lambda s: series.get(s)))
    risk_routes._provider.clear()
    for url in ("/api/risque/report?source=real", "/api/risque/backtest?source=real", "/api/risque/rebalance?source=real&method=equal"):
        assert c.get(url).status_code == 200
    assert made == [1]
    risk_routes._provider[False] = (risk_routes._provider[False][0] - risk_routes.PROVIDER_TTL_S - 1, risk_routes._provider[False][1])
    c.get("/api/risque/report?source=real&lookback=333")
    assert made == [1, 1]


@pytest.fixture
def cache():
    risk_routes._cache.clear()
    yield risk_routes._cached
    risk_routes._cache.clear()


def test_a_full_cache_drops_only_its_oldest_entry(cache):
    for i in range(risk_routes.CACHE_MAX):
        cache(("k", i), lambda i=i: {"v": i})
    cache(("k", "new"), lambda: {"v": "new"})
    again = []
    for i in range(1, risk_routes.CACHE_MAX):
        cache(("k", i), lambda i=i: again.append(i) or {"v": i})
    assert again == [] and len(risk_routes._cache) == risk_routes.CACHE_MAX
    cache(("k", 0), lambda: again.append(0) or {"v": 0})
    assert again == [0]


def test_a_recomputed_entry_becomes_the_newest(cache, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(risk_routes.time, "monotonic", lambda: clock[0])
    for i in range(risk_routes.CACHE_MAX):
        cache(("k", i), dict)
    clock[0] += risk_routes.CACHE_TTL_S + 1
    cache(("k", 0), lambda: {"fresh": True})                                                          # périmée, recalculée : elle n'est plus la plus ancienne
    cache(("k", "new"), dict)
    assert ("k", 0) in risk_routes._cache and ("k", 1) not in risk_routes._cache


def test_two_identical_simultaneous_calls_compute_once(cache):
    calls, started, release = [], threading.Event(), threading.Event()

    def slow():
        calls.append(1)
        started.set()
        assert release.wait(10)
        return {"v": 42}

    with ThreadPoolExecutor(4) as pool:
        first = pool.submit(cache, ("same",), slow)
        assert started.wait(10)
        others = [pool.submit(cache, ("same",), slow) for _ in range(2)]
        assert pool.submit(cache, ("other",), lambda: {"v": 1}).result(10) == {"v": 1}                  # une autre clé n'attend pas
        time.sleep(0.2)
        release.set()
        assert [f.result(10) for f in (first, *others)] == [{"v": 42}] * 3
    assert calls == [1]


def test_an_error_reaches_the_waiting_calls_but_does_not_block_the_next(cache):
    started, release = threading.Event(), threading.Event()

    def broken():
        started.set()
        assert release.wait(10)
        raise ValueError("cours illisibles")

    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(cache, ("err",), broken)
        assert started.wait(10)
        second = pool.submit(cache, ("err",), broken)
        time.sleep(0.2)
        release.set()
        for f in (first, second):
            with pytest.raises(ValueError, match="cours illisibles"):
                f.result(10)
    assert cache(("err",), lambda: {"v": "ok"}) == {"v": "ok"} and ("err",) not in risk_routes._inflight


# ------------------------------------------------------------------------------------------------ blocs chargés après le rapport
def test_the_last_report_is_served_with_its_date_even_when_expired(client, monkeypatch):
    c, _ = client
    empty = c.get("/api/risque/report/last?lookback=500").json()
    assert empty == {"result": None, "computed_at": None, "fresh": False}
    now = c.get("/api/risque/report?lookback=500").json()
    fresh = c.get("/api/risque/report/last?lookback=500").json()
    assert fresh["fresh"] and fresh["result"] == now and fresh["computed_at"][:2] == "20"
    monkeypatch.setattr(risk_routes, "CACHE_TTL_S", 0.0)
    old = c.get("/api/risque/report/last?lookback=500").json()
    assert not old["fresh"] and old["result"] == now and c.get("/api/risque/report/last?lookback=400").json()["result"] is None


def test_models_and_factors_api(client):
    c, _ = client
    d = c.get("/api/risque/models").json()
    assert d["var"]["available"] and [r["model"] for r in d["var"]["levels"][0]["rows"]][:2] == ["hist", "ewma"] and d["cov"]["rows"][0]["model"] == "ledoit_wolf"
    f = c.get("/api/risque/factors").json()                                                           # aucun cours de facteur dans ce monde
    assert not f["available"] and f["missing"] == ["equities", "rates", "dollar", "oil"]


def test_liquidity_api_reads_volumes_without_touching_the_database(client, monkeypatch):
    import pandas as pd

    from patrick.fund import prices as fund_prices
    c, acc = client
    before = _movement_count(acc)
    bars = pd.DataFrame({"close": 100.0, "volume": 1000.0}, index=pd.bdate_range("2026-01-01", periods=30))
    monkeypatch.setattr(fund_prices, "download_bars", lambda s, start=None: (None if s == "A3" else bars, "EUR"))
    d = c.get("/api/risque/liquidity").json()
    days = {r["symbol"]: r["days"] for r in d["rows"]}
    assert days["A0"] == pytest.approx(1.0) and days["A3"] is None and 0 < d["measured_share"] < 1 and _movement_count(acc) == before


def test_compare_api_on_accounts_and_unknown_fund(client):
    c, acc = client
    d = c.get(f"/api/risque/compare?a=real&b={acc}&lookback=300").json()
    assert d["available"] and d["n"] == 300 and d["correlation"] == pytest.approx(1)
    assert c.get("/api/risque/compare?a=real&b=fictive").json()["reason"] == "empty"
    assert c.get("/api/risque/compare?a=real&b=fund:rien").status_code == 404 and c.get("/api/risque/funds").json() == []


def test_dividends_change_the_returns_not_the_weights(client, monkeypatch):
    """RP9 : option éteinte par défaut ; le fournisseur ajusté ne sert qu'aux rendements."""
    c, _ = client
    plain = _prices()
    adjusted = {s: v * (1 + 0.0004 * pd.Series(range(len(v)), index=v.index)) for s, v in plain.items()}

    def make(*a, total_return=False, **k):
        get = lambda s: (adjusted if total_return else plain).get(s)
        get.state = {"unadjusted": ["A1"] if total_return else []}
        return get
    monkeypatch.setattr(risk_routes.wealth_prices, "make_provider", make)
    risk_routes._provider.clear()
    off, on = (c.get(f"/api/risque/report?source=real&lookback=500{q}").json() for q in ("", "&dividends=1"))
    assert off["dividends"] is False and off["unadjusted"] == [] and on["dividends"] is True and on["unadjusted"] == ["A1"]
    assert off["weights_risky"] == on["weights_risky"] and on["perf"]["total"] > off["perf"]["total"]


def test_structure_api(client):
    c, _ = client
    body = c.get("/api/risque/structure?source=real").json()
    assert body["available"] and {"currency", "groups", "recovery"} <= set(body) and body["groups"]["n_lines"] == 4
    assert c.get("/api/risque/structure?source=inconnu").json() == {"available": False}
