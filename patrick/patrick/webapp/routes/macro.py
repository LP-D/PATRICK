"""Page Macro (/macro) : panneaux des séries FRED par domaine, corrélations dynamiques (DCC), courbes du jour, FRED contre ALFRED.

A20 (200 idées, 2026-12-11) : sorti de `webapp/app.py` tel quel ; enregistré à la même place que les routes d'origine (même ordre)."""
from __future__ import annotations

from fastapi import FastAPI, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from patrick.config import defaults as D
from patrick.webapp import forms
from patrick.webapp.i18n import core as i18n


def _macro_sections_view(t) -> list[dict]:
    """/macro: every FRED series of the universe, one panel skeleton each,
    grouped by domain with the headline indicators first
    (`D.MACRO_PAGE_SECTIONS`). `training_only` flags the series that feed
    the models. Since 2026-10-31 NONE is offered as a target any more (`D.NON_TARGET_GROUPS`)."""
    return [
        {"key": key, "title": t(f"macro_section_{key}"),
         "assets": [{"symbol": sid, "label": label, "slug": forms.slug_target(sid),
                     "training_only": True} for sid, label in series]}
        for key, series in D.macro_page_sections()
    ]


def register(app: FastAPI, templates, context) -> None:
    @app.get("/macro")
    def macro_page(request: Request):
        """feature/ticker-stats-panel: same panel, for every FRED series of the
        universe, sectioned by domain (key indicators first)."""
        t = i18n.translator(i18n.get_lang(request))
        return templates.TemplateResponse(
            request, "macro.html",
            {"macro_sections": _macro_sections_view(t), **context(request)},
        )


    @app.get("/fragments/dcc-map")
    async def dcc_map_fragment(request: Request, symbols: str | None = None):
        """D35 (200 idées, 2026-12-08) : corrélations dynamiques (DCC) entre cibles, avec un curseur de date ; calculé à l'ouverture du bloc."""
        import json as _json

        from patrick.webapp import dcc_map

        syms = dcc_map.parse_symbols(symbols)
        data = await run_in_threadpool(dcc_map.build, syms)
        payload = _json.dumps({"dates": data["dates"], "classes": data["classes"], "matrices": data["matrices"]}, separators=(",", ":"))
        return templates.TemplateResponse(request, "_dcc_map.html", {"dm": data, "payload": payload, "symbols_raw": ",".join(syms),
                                                                     **context(request)})


    @app.get("/fragments/macro-curves")
    async def macro_curves_fragment(request: Request):
        """D33 (200 idées, 2026-12-08) : structure par terme du VIX et courbe des taux du jour (lac local, ~0,7 s), sous le titre de /macro."""
        from patrick.webapp import macro_curves

        data = await run_in_threadpool(macro_curves.build)
        return templates.TemplateResponse(request, "_macro_curves.html", {"mc": data, **context(request)})


    @app.get("/fragments/macro-alfred")
    def macro_alfred_fragment(request: Request):
        """Tableau FRED contre ALFRED de la page Macro, lu dans le cache local (jamais d'appel réseau ici)."""
        from patrick.tracking import alfred_report

        return templates.TemplateResponse(
            request, "_macro_alfred.html",
            {"report": alfred_report.load_report(), "state": alfred_report.status(), "key_ok": alfred_report.api_key_available(),
             **context(request)},
        )


    @app.post("/api/macro/alfred-refresh")
    def macro_alfred_refresh():
        """Lance (en arrière-plan) le calcul du rapport FRED contre ALFRED ; une seule exécution à la fois."""
        from patrick.tracking import alfred_report

        if not alfred_report.api_key_available():
            raise HTTPException(status_code=409, detail="FRED_API_KEY absente : ALFRED est inaccessible.")
        started = alfred_report.start_background(refresh=True)
        return {"started": started, **alfred_report.status()}


    @app.get("/api/macro/alfred-status")
    def macro_alfred_status():
        from patrick.tracking import alfred_report

        return alfred_report.status()
