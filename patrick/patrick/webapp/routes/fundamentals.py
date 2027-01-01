"""Page `/fondamentaux` : comptes des sociétés américaines de l'univers à une date (SEC), filtre et ce qu'il a donné ensuite ; bloc « Comptes publiés »
de la fiche d'une action. Les pages lisent le disque ; le téléchargement est une tâche de fond lancée par un bouton."""
from __future__ import annotations

import datetime as dt
import math
from concurrent.futures import ThreadPoolExecutor
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from patrick.analysis import fundamentals_asof as asof
from patrick.analysis.stats_core import jsonable
from patrick.config.equity_universe import files_in_the_us
from patrick.core import background
from patrick.core.clock import utc_today
from patrick.data.sources import sec_source
from patrick.wealth import prices as wealth_prices
from patrick.webapp import forms, kept_prices

WORKERS = 5
_board = background.JobBoard("comptes", background.Job, user_errors=())


def universe() -> list[str]:
    return [s for s in forms.TARGET_SOURCE_BY_SYMBOL if files_in_the_us(s)]


def _on_disk() -> dict:
    with ThreadPoolExecutor(WORKERS) as pool:
        names = universe()
        return {s: f for s, f in zip(names, pool.map(lambda s: sec_source.company_facts(s, refresh=False), names), strict=True) if f is not None}


def _download(job: background.Job) -> None:
    names = universe()

    def one(symbol: str) -> None:
        sec_source.company_facts(symbol)
        wealth_prices.fetch_latest(symbol)

    with ThreadPoolExecutor(WORKERS) as pool:
        for i, _ in enumerate(pool.map(one, names)):
            job.progress((i + 1) / len(names), f"{i + 1}/{len(names)}")


def _table(day: str) -> dict:
    facts = _on_disk()
    rows = {s: asof.snapshot(f, day) for s, f in facts.items() if len(f)}
    return jsonable({"day": day, "n_universe": len(universe()), "n_loaded": len(rows),
                     "unread": [{"symbol": s, "currencies": f.attrs["unread"]} for s, f in facts.items() if f.attrs.get("unread")],
                     "rows": [{"symbol": s, **r} for s, r in rows.items() if r is not None]})


def _rules(raw: list[str]) -> list[tuple[str, str, float]]:
    out = []
    for text in raw:
        name, _, rest = text.partition(":")
        side, _, bound = rest.partition(":")
        try:
            value = float(bound)
        except ValueError:
            value = math.nan
        if name not in asof.RATIOS or side not in ("min", "max") or not math.isfinite(value):
            raise HTTPException(status_code=400, detail="Règle attendue : ratio:min|max:seuil")
        out.append((name, side, value))
    if not out:
        raise HTTPException(status_code=400, detail="Au moins une règle")
    return out


def _replay(rules: list[tuple[str, str, float]]) -> dict:
    facts = _on_disk()
    return jsonable(asof.replay(facts, {s: kept_prices.closes(s)[0] for s in facts}, rules, utc_today()))


def register(app: FastAPI, templates, context) -> None:
    @app.get("/fondamentaux")
    def fundamentals_page(request: Request):
        return templates.TemplateResponse(request, "fondamentaux.html", {**context(request), "today": utc_today().isoformat(), "ratios": list(asof.RATIOS)})

    @app.get("/api/fondamentaux/table")
    async def fundamentals_table(day: Annotated[dt.date | None, Query()] = None):
        return JSONResponse(await run_in_threadpool(_table, (day or utc_today()).isoformat()))

    @app.get("/api/fondamentaux/replay")
    async def fundamentals_replay(rule: Annotated[list[str], Query()] = []):      # noqa: B006 -- forme attendue par FastAPI, jamais modifiée
        return JSONResponse(await run_in_threadpool(_replay, _rules(rule)))

    @app.post("/api/fondamentaux/refresh")
    def fundamentals_refresh():
        return background.snapshot(_board.start(_download))

    @app.get("/api/fondamentaux/refresh/{job_id}")
    def fundamentals_refresh_state(job_id: str):
        job = _board.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Tâche inconnue")
        return background.snapshot(job)

    @app.get("/fragments/company-accounts/{symbol}")
    def company_accounts_fragment(request: Request, symbol: str):
        if symbol not in universe():
            raise HTTPException(status_code=404, detail="Comptes disponibles pour les actions américaines de l'univers seulement")
        facts = sec_source.company_facts(symbol, refresh=False)                     # le disque seul : une page ne télécharge pas
        now = None if facts is None or facts.empty else asof.snapshot(facts, utc_today().isoformat())
        unread = [] if facts is None else facts.attrs.get("unread", [])
        return templates.TemplateResponse(request, "_company_accounts.html", {
            **context(request), "now": now, "unread": unread, "missing": facts is None and not sec_source.known_absent(symbol), "fixes": asof.corrections(facts)[:5] if now else []})
