"""Page `/volatilite` et API `/api/volatilite/*` : courbe des futures VIX, implicite contre réalisée, sourire archivé, prix et grecques.
Lecture seule ; aucune donnée d'options n'est demandée à Yahoo ici, la page lit l'archive de la nuit (`data/option_chains.py`)."""
from __future__ import annotations

import math
from typing import Annotated, Literal

import numpy as np
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from patrick.analysis import volatility
from patrick.analysis.stats_core import jsonable
from patrick.core.clock import utc_today
from patrick.core.lazy import lazy_module
from patrick.data import option_chains
from patrick.data.sources import vix_futures
from patrick.fund.vol_forecast import IMPLIED_INDEX
from patrick.wealth import prices as wealth_prices

option_pricing = lazy_module("patrick.econometrics.option_pricing")          # scipy : chargé au premier calcul, pas au démarrage
option_smile = lazy_module("patrick.econometrics.option_smile")
variance_premium = lazy_module("patrick.econometrics.variance_premium")

CURVE_MONTHS = 36
CHART_DAYS = 1260
SMILE_POINTS = 81
FIT_SD = 5.0          # au-delà de 5 écarts-types, un prix ne vaut que quelques centimes : il déformerait la courbe là où elle compte
LEAP_YEARS = 10.0


def _curve() -> dict:
    vix = wealth_prices.fetch_latest("^VIX")
    view = None if vix is None else volatility.futures_view(vix_futures.panel(utc_today(), CURVE_MONTHS), vix)
    return jsonable({"available": view is not None, **(view or {})})


def _premium(symbol: str) -> dict:
    """Implicite contre réalisée ensuite, et bilan d'un vendeur de variance (contrats d'un mois sans chevauchement)."""
    closes, implied = wealth_prices.fetch_latest(symbol), wealth_prices.fetch_latest(IMPLIED_INDEX[symbol])
    seen = None if closes is None or implied is None else volatility.implied_vs_realized(closes, implied)
    if seen is None:
        return {"available": False}
    try:
        seller = variance_premium.premium_summary(variance_premium.variance_swap_returns(closes, implied))
        seller["worst_date"] = seller["worst_date"].date().isoformat()
    except ValueError:
        seller = None
    chart = {k: seen.pop(k)[-CHART_DAYS:] for k in ("dates", "implied", "realized")}                 # les bilans portent sur tout l'historique
    return jsonable({"available": True, "index": IMPLIED_INDEX[symbol], **seen, "chart": chart, "seller": seller})


def _known(symbol: str, session: str) -> None:
    if session not in option_chains.available().get(symbol, ()):
        raise HTTPException(status_code=404, detail="Séance non archivée")


def _term(symbol: str, session: str) -> dict:
    """Volatilité à la monnaie et écart de part et d'autre, par échéance ; sans ajuster de courbe (rapide)."""
    chain = option_chains.load(symbol, session)
    spot, rows = float(chain["spot"].iloc[0]), []
    for expiry, part in chain.groupby("expiry"):
        quotes = option_chains.quoted(part, session)
        try:
            sm = option_smile.smile(quotes)
        except ValueError as exc:
            rows.append({"expiry": expiry, "error": str(exc)})
            continue
        iv = np.sqrt(sm["w"] / sm["maturity"])
        order = np.argsort(sm["k"], kind="stable")
        k, iv = sm["k"][order], iv[order]
        atm = float(np.interp(0.0, k, iv))
        move = atm * math.sqrt(sm["maturity"])                       # un écart-type : l'écart se lit à la même distance à toute échéance
        rows.append({"expiry": expiry, "error": None, "days": round(sm["maturity"] * 365), "forward": sm["forward"], "atm": atm, "move": move,
                     "skew": float(np.interp(-move, k, iv) - np.interp(move, k, iv)) if k[0] <= -move and k[-1] >= move else None, "n": len(k)})
    return jsonable({"symbol": symbol, "session": session, "spot": spot, "expiries": rows})


def _ordered(sm: dict) -> tuple[np.ndarray, np.ndarray]:
    order = np.argsort(sm["k"], kind="stable")
    return sm["k"][order], sm["w"][order]


def _smile(symbol: str, session: str, expiry: str) -> dict:
    chain = option_chains.load(symbol, session)
    part = chain[chain["expiry"] == expiry]
    if part.empty:
        raise HTTPException(status_code=404, detail="Échéance non archivée")
    try:
        sm = option_smile.smile(option_chains.quoted(part, session))
        near = np.abs(sm["k"]) <= FIT_SD * math.sqrt(float(np.interp(0.0, *_ordered(sm))))
        dens = option_smile.risk_neutral_density(sm["k"][near], sm["w"][near], sm["forward"])
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    t, grid = sm["maturity"], np.linspace(sm["k"][near].min(), sm["k"][near].max(), SMILE_POINTS)
    order = np.argsort(sm["k"], kind="stable")
    return jsonable({"forward": sm["forward"], "strikes": (sm["forward"] * np.exp(sm["k"][order])).tolist(), "iv": np.sqrt(sm["w"][order] / t).tolist(),
                     "fit_strikes": (sm["forward"] * np.exp(grid)).tolist(),
                     "fit_iv": np.sqrt(np.maximum(option_smile.svi(grid, dens["svi"]["params"]), 0) / t).tolist(),
                     "arbitrage_free": dens["svi"]["arbitrage_free"], "quoted_mass": dens["quoted_mass"], "n_dropped": sm["n_dropped"],
                     "quantiles": [{"q": q, "strike": v} for q, v in dens["quantiles"].items()]})


def register(app: FastAPI, templates, context) -> None:
    @app.get("/volatilite")
    def volatility_page(request: Request):
        return templates.TemplateResponse(request, "volatilite.html", {**context(request), "vol_symbols": list(IMPLIED_INDEX)})

    @app.get("/api/volatilite/curve")
    async def volatility_curve():
        return JSONResponse(await run_in_threadpool(_curve))

    @app.get("/api/volatilite/premium")
    async def volatility_premium(symbol: str = "^GSPC"):
        if symbol not in IMPLIED_INDEX:
            raise HTTPException(status_code=404, detail="Pas d'indice de volatilité implicite pour cet actif")
        return JSONResponse(await run_in_threadpool(_premium, symbol))

    @app.get("/api/volatilite/archive")
    async def volatility_archive():
        return JSONResponse({"symbols": await run_in_threadpool(option_chains.available)})

    @app.get("/api/volatilite/term")
    async def volatility_term(symbol: str, session: str):
        await run_in_threadpool(_known, symbol, session)
        return JSONResponse(await run_in_threadpool(_term, symbol, session))

    @app.get("/api/volatilite/smile")
    async def volatility_smile(symbol: str, session: str, expiry: str):
        await run_in_threadpool(_known, symbol, session)
        return JSONResponse(await run_in_threadpool(_smile, symbol, session, expiry))

    @app.get("/api/volatilite/option")
    def option_value(kind: Literal["C", "P"], spot: Annotated[float, Query(gt=0)], strike: Annotated[float, Query(gt=0)],
                     days: Annotated[float, Query(gt=0, le=365 * LEAP_YEARS)], sigma: Annotated[float, Query(gt=0, le=5)],
                     rate: Annotated[float, Query(ge=-0.1, le=0.5)] = 0.0, dividend: Annotated[float, Query(ge=0, le=0.5)] = 0.0,
                     premium: Annotated[float | None, Query(gt=0)] = None):
        """Prix et grecques ; avec `premium`, la volatilité implicite de ce prix remplace `sigma`."""
        years = days / option_pricing.DAYS
        implied = option_pricing.implied_volatility(kind, premium, spot, strike, years, rate, dividend) if premium else None
        if premium and not implied:
            raise HTTPException(status_code=422, detail="Ce prix sort des bornes possibles pour cette option.")
        return JSONResponse(jsonable({"implied": implied, **option_pricing.price(kind, spot, strike, years, implied or sigma, rate, dividend)}))
