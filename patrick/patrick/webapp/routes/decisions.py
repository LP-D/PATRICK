"""Page `/decisions` (onglet du Journal) et API `/api/decisions` : décisions humaines figées et jugées (`tracking/decisions.py`)."""
from __future__ import annotations

import datetime as dt

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from patrick.analysis.stats_core import jsonable
from patrick.tracking import db as trackdb
from patrick.tracking import decisions
from patrick.wealth import prices as wealth_prices


class DecisionBody(BaseModel):
    target: str
    horizon: int
    side: str
    confidence: float | None = None
    reason: str


def _with_db(fn):
    conn = trackdb.connect()
    try:
        return fn(conn)
    finally:
        conn.close()


def _board(conn) -> dict:
    missing: list[str] = []

    def closes(symbol: str):
        series = wealth_prices.fetch_latest(symbol)
        if series is None:
            missing.append(symbol)
        return series
    rows = decisions.judged(conn, closes)
    return jsonable({"rows": rows[::-1], "summary": decisions.summary(rows), "chain": decisions.verify(conn), "no_price": sorted(missing),
                     "cells": [{"target": t, "horizon": h} for t, h in
                               conn.execute("SELECT target, horizon FROM champion ORDER BY target, horizon")]})


def register(app: FastAPI, templates, context) -> None:
    @app.get("/decisions")
    def decisions_page(request: Request):
        return templates.TemplateResponse(request, "decisions.html", context(request))

    @app.get("/api/decisions")
    async def decisions_board():
        return JSONResponse(await run_in_threadpool(_with_db, _board))

    @app.get("/api/decisions/signal")
    async def decisions_signal(target: str, horizon: int):
        now = dt.datetime.now(dt.UTC)
        return JSONResponse({"signal": await run_in_threadpool(_with_db, lambda c: decisions.signal_now(c, target.strip(), horizon, now))})

    @app.post("/api/decisions")
    async def decisions_record(body: DecisionBody):
        try:
            return JSONResponse(await run_in_threadpool(_with_db, lambda c: decisions.record(c, **body.model_dump())))
        except decisions.DecisionError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
