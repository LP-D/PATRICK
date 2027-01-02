"""Page `/risque` (risque du portefeuille, simulation marche avant, écarts à une cible) et API `/api/risque/*`. Lecture seule : les cours
viennent du fournisseur de prix du patrimoine (`wealth.prices`), les positions du registre (`wealth.ledger`). Calculs dans
`patrick/analysis/portfolio_risk.py`."""
from __future__ import annotations

import datetime as dt
import threading
import time
from concurrent.futures import Future
from typing import Annotated

import pandas as pd
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from patrick.analysis import portfolio_risk as pr
from patrick.analysis import (
    risk_compare,
    risk_factors,
    risk_models,
    risk_structure,
)
from patrick.analysis.stats_core import jsonable
from patrick.tracking import db as trackdb
from patrick.wealth import prices as wealth_prices

CACHE_TTL_S = 90.0
CACHE_MAX = 64
_cache: dict[tuple, tuple[float, dict, str]] = {}     # (instant, résultat, heure affichable), du plus ancien au plus récent (ordre d'insertion)
_inflight: dict[tuple, Future] = {}                   # calculs en cours : une clé demandée deux fois en même temps n'est calculée qu'une fois
_lock = threading.Lock()


def _cached(key: tuple, fn) -> dict:
    """Résultat de `fn()`, gardé `CACHE_TTL_S` secondes. Les appels simultanés de même clé attendent le premier et partagent son résultat
    ou son erreur ; une erreur n'est pas gardée, l'appel suivant recalcule. `fn` tourne hors du verrou : il le prend lui-même pour les cours."""
    with _lock:
        hit = _cache.get(key)
        if hit and time.monotonic() - hit[0] < CACHE_TTL_S:
            return hit[1]
        running = _inflight.get(key)
        if running is None:
            mine = _inflight[key] = Future()
    if running is not None:
        return running.result()
    try:
        value = fn()
    except BaseException as exc:
        with _lock:
            del _inflight[key]
        mine.set_exception(exc)
        raise
    with _lock:
        _cache.pop(key, None)                         # recalculée : elle redevient la plus récente
        _cache[key] = (time.monotonic(), value, dt.datetime.now().astimezone().isoformat(timespec="minutes"))
        while len(_cache) > CACHE_MAX:
            del _cache[next(iter(_cache))]
        del _inflight[key]
    mine.set_result(value)
    return value


def _last(key: tuple) -> dict:
    """RA6 : dernier résultat gardé, même périmé, et son heure, sans rien calculer. En mémoire seulement : aucun montant n'est écrit sur disque."""
    with _lock:
        hit = _cache.get(key)
        return {"result": hit[1] if hit else None, "computed_at": hit[2] if hit else None, "fresh": bool(hit) and time.monotonic() - hit[0] < CACHE_TTL_S}


PROVIDER_TTL_S = 300.0
_provider: dict[bool, tuple[float, object]] = {}         # par nature de rendement : cours seuls (False), dividendes compris (True)


def _shared_provider(dividends: bool = False):
    """Un seul fournisseur de cours (donc une seule mémoire de séries) pour les appels que la page lance en parallèle, renouvelé toutes les 5 minutes :
    sans cela chaque appel téléchargerait les mêmes séries."""
    now = time.monotonic()
    with _lock:
        if dividends not in _provider or now - _provider[dividends][0] > PROVIDER_TTL_S:
            _provider[dividends] = (now, wealth_prices.make_provider(**({"total_return": True} if dividends else {})))
        return _provider[dividends][1]


def _with_holdings(source: str, fn, dividends: bool = False) -> dict:
    """RP9 : avec `dividends`, les rendements lisent des cours ajustés ; la valeur des lignes, donc les poids, reste celle des cours de marché."""
    conn = trackdb.connect()
    try:
        holdings = pr.resolve_holdings(conn, _shared_provider(), source)
        return fn(holdings, _shared_provider(dividends))
    finally:
        conn.close()


def _report(holdings: dict, prices, lookback: int, dividends: bool) -> dict:
    out = pr.risk_report(holdings, prices, lookback or 100_000)
    plain = set(getattr(prices, "state", {}).get("unadjusted", ())) if dividends else set()
    return {**out, "dividends": dividends, "unadjusted": [s for s in out["weights_risky"] if s in plain]}


def _models(holdings: dict, prices) -> dict:
    """IM9, QT3, QT4, QT6 : modèles de VaR et de covariance jugés hors échantillon. Quelques secondes (GARCH) : demandé après le rapport."""
    df, w, _ = pr.common_returns(holdings, prices)
    if not len(df):
        return {"var": {"available": False, "n": 0, "needed": 0}, "cov": {"available": False, "n": 0, "needed": 0, "n_assets": 0}}
    return jsonable({"var": risk_models.var_models(df @ pd.Series(w)), "cov": risk_models.covariance_models(df, w)})


def _factors(holdings: dict, prices) -> dict:
    _, w, series = pr.common_returns(holdings, prices)
    return jsonable(risk_factors.factor_shocks(series, w, {symbol: prices(symbol) for symbol in risk_factors.SYMBOLS} if series else {}))


def _recent_bars(symbol: str):
    """Séances récentes avec volume, sans rien écrire en base. Une panne du fournisseur rend None : « non mesurable »."""
    from patrick.fund.prices import download_bars
    return download_bars(symbol, (dt.datetime.now().astimezone().date() - dt.timedelta(days=60)).isoformat())[0]


def _liquidity(holdings: dict, prices) -> dict:
    rows = [r for r in holdings["rows"] if not r["is_term_deposit"] and r["value"] > 0]
    return jsonable(risk_factors.liquidity(rows, prices, _recent_bars))


def _side(conn, prices, source: str) -> dict:
    """Un des deux portefeuilles comparés : `fund:<identifiant>` pour un fonds, sinon une source du patrimoine."""
    if source.startswith("fund:"):
        from patrick.fund import service, store
        strategy = next((s for s in store.list_strategies(conn) if s["strategy_id"] == source[5:]), None)
        if strategy is None:
            raise HTTPException(status_code=404, detail="Fonds inconnu")
        return {"label": source, "weights": risk_compare.fund_weights(service.strategy_snapshot(conn, strategy))}
    return {"label": source, "weights": pr.risky_weights(pr.resolve_holdings(conn, prices, source))}


def _compare(a: str, b: str, lookback: int) -> dict:
    conn = trackdb.connect()
    try:
        prices = _shared_provider()
        return risk_compare.compare(_side(conn, prices, a), _side(conn, prices, b), prices, lookback)
    finally:
        conn.close()


def register(app: FastAPI, templates, context) -> None:
    @app.get("/risque")
    def risk_page(request: Request):
        return templates.TemplateResponse(request, "risque.html", context(request))

    @app.get("/api/risque/sources")
    async def risk_sources():
        def work():
            conn = trackdb.connect()
            try:
                from patrick.wealth import ledger
                return [{"account_id": a["account_id"], "name": a["name"], "mode": a["mode"], "kind": a["kind"]} for a in ledger.list_accounts(conn)]
            finally:
                conn.close()
        return JSONResponse(await run_in_threadpool(work))

    @app.get("/api/risque/report")
    async def risk_report(source: str = "real", lookback: Annotated[int, Query(ge=0, le=5000)] = 504, dividends: bool = False):
        key = ("report", source, lookback, dividends)
        return JSONResponse(await run_in_threadpool(_cached, key, lambda: _with_holdings(source, lambda h, p: _report(h, p, lookback, dividends), dividends)))

    @app.get("/api/risque/report/last")
    async def risk_report_last(source: str = "real", lookback: Annotated[int, Query(ge=0, le=5000)] = 504, dividends: bool = False):
        return JSONResponse(_last(("report", source, lookback, dividends)))

    @app.get("/api/risque/models")
    async def risk_models_api(source: str = "real", dividends: bool = False):
        return JSONResponse(await run_in_threadpool(_cached, ("models", source, dividends), lambda: _with_holdings(source, _models, dividends)))

    @app.get("/api/risque/structure")
    async def risk_structure_api(source: str = "real", lookback: Annotated[int, Query(ge=0, le=5000)] = 504, dividends: bool = False):
        key = ("structure", source, lookback, dividends)
        return JSONResponse(await run_in_threadpool(_cached, key, lambda: _with_holdings(source, lambda h, p: risk_structure.structure(h, p, lookback or 100_000), dividends)))

    @app.get("/api/risque/factors")
    async def risk_factors_api(source: str = "real"):
        return JSONResponse(await run_in_threadpool(_cached, ("factors", source), lambda: _with_holdings(source, _factors)))

    @app.get("/api/risque/liquidity")
    async def risk_liquidity(source: str = "real"):
        return JSONResponse(await run_in_threadpool(_cached, ("liquidity", source), lambda: _with_holdings(source, _liquidity)))

    @app.get("/api/risque/funds")
    def risk_funds():
        from patrick.fund import store
        conn = trackdb.connect()
        try:
            return JSONResponse([{"value": f"fund:{s['strategy_id']}", "name": s["name"]} for s in store.list_strategies(conn)])
        finally:
            conn.close()

    @app.get("/api/risque/compare")
    async def risk_compare_api(a: str, b: str, lookback: Annotated[int, Query(ge=60, le=5000)] = 504):
        return JSONResponse(await run_in_threadpool(_cached, ("compare", a, b, lookback), lambda: _compare(a, b, lookback)))

    @app.get("/api/risque/backtest")
    async def risk_backtest(source: str = "real", lookback: Annotated[int, Query(ge=60, le=1000)] = 252, rebalance: Annotated[int, Query(ge=1, le=252)] = 21,
                            cost: Annotated[float, Query(ge=0, le=500)] = 10.0):
        key = ("bt", source, lookback, rebalance, cost)
        return JSONResponse(await run_in_threadpool(_cached, key, lambda: _with_holdings(source, lambda h, p: pr.backtest(h, p, lookback=lookback, rebalance_days=rebalance, cost_bps=cost))))

    @app.get("/api/risque/rebalance")
    async def risk_rebalance(source: str = "real", method: str = "hrp", tolerance: Annotated[float, Query(ge=0, le=0.5)] = 0.05,
                             cost: Annotated[float, Query(ge=0, le=500)] = 10.0):
        if method not in pr.METHODS:
            raise HTTPException(status_code=422, detail="Méthode inconnue")
        key = ("gaps", source, method, tolerance, cost)
        return JSONResponse(await run_in_threadpool(_cached, key, lambda: _with_holdings(source, lambda h, p: pr.rebalance_gaps(h, p, method, tolerance, cost))))
