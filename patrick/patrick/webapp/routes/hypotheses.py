"""Page « Hypothèses » (D42 des 200 idées, 2026-12-11) : les hypothèses pré-enregistrées au lancement (I44) et leur verdict au holdout.

`/hypotheses` (tableau) et `/api/hypotheses` (JSON, relu par le client Python des notebooks). Lecture seule.

Avec, pour le client Python (`patrick/client.py`, I43), la liste des runs en JSON : `/api/runs?target=&horizon=&status=&limit=`."""
from __future__ import annotations

from typing import Annotated

from fastapi import FastAPI, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from patrick.analysis import hypotheses as H
from patrick.tracking import db as trackdb
from patrick.webapp import instant


def _rows() -> list[dict]:
    conn = trackdb.connect()
    try:
        return H.list_hypotheses(conn)
    finally:
        conn.close()


def register(app: FastAPI, templates, context) -> None:
    @app.get("/hypotheses")
    async def hypotheses_page(request: Request):
        if (frame := instant.frame(request, templates, context, "hyp_title", "hyp_subtitle")) is not None:
            return frame
        rows = await run_in_threadpool(_rows)
        counts = {k: sum(r["verdict"] == k for r in rows) for k in ("confirmed", "refuted", "pending")}
        return templates.TemplateResponse(request, "hypotheses.html", {**context(request), "rows": rows, "counts": counts})

    @app.get("/api/hypotheses")
    async def hypotheses_api():
        return JSONResponse(await run_in_threadpool(_rows))

    @app.get("/api/runs")
    async def runs_api(target: str | None = None, horizon: int | None = None, status: str | None = None,
                       limit: Annotated[int, Query(ge=1, le=5000)] = 200):
        return JSONResponse(await run_in_threadpool(_runs, target, horizon, status, limit))


def _runs(target: str | None, horizon: int | None, status: str | None, limit: int) -> list[dict]:
    where, args = [], []
    for col, val in (("r.target", target), ("r.horizon", horizon), ("r.status", status)):
        if val is not None:
            where.append(f"{col} = ?")
            args.append(val)
    sql = ("SELECT r.run_id, r.target, r.horizon, r.status, r.started_at, r.finished_at, r.seed, r.git_sha, "
           "t.trial_id, t.algo, t.sampler, t.n_features, t.selector FROM run r "
           "LEFT JOIN trial t ON t.run_id = r.run_id AND t.is_best = 1"
           + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY r.started_at DESC LIMIT ?")
    conn = trackdb.connect()
    try:
        cur = conn.execute(sql, (*args, limit))
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row, strict=True)) for row in cur.fetchall()]
    finally:
        conn.close()
