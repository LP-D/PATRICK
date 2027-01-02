"""Page `/decisions` (onglet du Journal) et API `/api/decisions` : décisions humaines figées et jugées (`tracking/decisions.py`).

La page lit les cours déjà sur le disque ; s'ils ont plus de quelques heures, elle lance leur renouvellement en tâche de fond puis se relit."""
from __future__ import annotations

import datetime as dt
from concurrent.futures import ThreadPoolExecutor

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from patrick.analysis.stats_core import jsonable
from patrick.core import background
from patrick.tracking import db as trackdb
from patrick.tracking import decisions
from patrick.wealth import prices as wealth_prices
from patrick.webapp import kept_prices

WORKERS = 4
_jobs = background.JobBoard("cours-decisions", background.Job, user_errors=())


class ReviewBody(BaseModel):
    lesson: str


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


def _closes(symbol: str):
    """Clôtures déjà sur ce disque ; une copie prise en séance ne donne pas la clôture de ce jour-là."""
    series, taken_at = kept_prices.closes(symbol)
    return None if series is None or taken_at is None else decisions.known_closes(symbol, series, taken_at)


def _board(conn) -> dict:
    missing: list[str] = []
    old: list[str] = []

    def closes(symbol: str):
        if not kept_prices.is_recent(kept_prices.closes(symbol)[1]):
            old.append(symbol)
        series = _closes(symbol)
        if series is None:
            missing.append(symbol)
        return series
    rows = decisions.judged(conn, closes)
    return jsonable({"rows": rows[::-1], "summary": decisions.summary(rows), "chain": decisions.verify(conn), "no_price": sorted(missing),
                     "stale": sorted(old),
                     "cells": [{"target": t, "horizon": h} for t, h in
                               conn.execute("SELECT target, horizon FROM champion ORDER BY target, horizon")]})


def _refresh(job: background.Job) -> None:
    symbols = _with_db(lambda c: sorted({s for r in decisions.list_rows(c) if (s := decisions.price_symbol(r["target"]))}))
    with ThreadPoolExecutor(WORKERS) as pool:
        for i, _ in enumerate(pool.map(wealth_prices.fetch_latest, symbols)):
            job.progress((i + 1) / len(symbols), f"{i + 1}/{len(symbols)}")


def register(app: FastAPI, templates, context) -> None:
    @app.get("/decisions")
    def decisions_page(request: Request):
        return templates.TemplateResponse(request, "decisions.html", context(request))

    @app.get("/api/decisions")
    async def decisions_board():
        return JSONResponse(await run_in_threadpool(_with_db, _board))

    @app.post("/api/decisions/{decision_id}/review")
    async def decisions_review(decision_id: int, body: ReviewBody):
        try:
            return JSONResponse(await run_in_threadpool(_with_db, lambda c: decisions.review(c, decision_id, body.lesson, _closes)))
        except decisions.DecisionError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/api/decisions/prices")
    def decisions_refresh_prices():
        return background.snapshot(_jobs.start(_refresh))

    @app.get("/api/decisions/prices/{job_id}")
    def decisions_prices_state(job_id: str):
        job = _jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Tâche inconnue")
        return background.snapshot(job)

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
