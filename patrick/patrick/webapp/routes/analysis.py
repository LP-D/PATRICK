"""Pages d'analyse des entraînements : `/runs/{id}/analyse` (un run ML, DL ou RL en détail), `/analyses` (tous les entraînements) et leurs
API JSON. Le cadre des pages s'affiche tout de suite ; chaque section arrive après, par `/api/runs/{id}/analysis/{section}` (voir
`patrick/analysis/`). Tout est en lecture seule."""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from patrick.analysis import compare as compare_mod
from patrick.analysis import (
    diagnostics,
    drift_monitor,
    exports,
    features_explorer,
    guardrails,
    hub,
    journal_view,
    model_registry,
    registry,
    rl_sections,
)
from patrick.config import defaults as D
from patrick.core.clock import local_now, utc_now
from patrick.tracking import db as trackdb
from patrick.tracking import (
    health,
    health_history,
    live_pause,
    research_notes,
    weekly_report,
)
from patrick.tracking import journal as journal_mod
from patrick.validation import feasibility
from patrick.webapp import cached_views, home_board, instant
from patrick.webapp.i18n import core as i18n

STATIC = Path(__file__).resolve().parents[1] / "static"
_ML_SCRIPTS = ("analysis_kit.js", "analysis_loader.js", "run_analysis.js", "run_analysis_more.js")
_RL_SCRIPTS = ("analysis_kit.js", "analysis_loader.js", "rl_analysis.js")

ML_SECTIONS = ("overview", "guide", "protocol", "timeline", "rolling", "scatter", "confusion", "calibration", "folds", "equity", "errors", "regimes",
               "features", "trials", "robustness", "extra_tests", "second_look", "holdout_live", "paths", "notes")
RL_SECTIONS = rl_sections.SECTIONS


# Les vues d'ensemble parcourent toute la base (1 à 5 s sur 26 Go) : un résultat est gardé 60 s par base, pour qu'un rafraîchissement ou un
# retour sur la page ne refasse pas le calcul. Une promotion de modèle vide la vue concernée ; un run qui se termine apparaît au plus 60 s plus tard.
_CACHE_TTL_S = 60.0
_cache: dict[tuple[str, str], tuple[float, object]] = {}
_cache_lock = threading.Lock()


def _cached(name: str, fn):
    key = (name, trackdb.default_db_path())
    now = time.monotonic()
    with _cache_lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < _CACHE_TTL_S:
            return hit[1]
    value = fn()
    with _cache_lock:
        if len(_cache) > 32:
            _cache.clear()
        _cache[key] = (time.monotonic(), value)
    return value


def _forget(name: str) -> None:
    if name == "live_board":                                  # « Résultat réel » est une vue persistante : on la supprime, la page suivante la recalcule
        cached_views.LIVE_BOARD.forget()
    with _cache_lock:
        for key in [k for k in _cache if k[0] == name]:
            del _cache[key]


class AskBody(BaseModel):
    question: str


class NoteBody(BaseModel):
    kind: str
    title: str
    body: str = ""
    tags: str | None = None
    target: str | None = None
    horizon: int | None = None
    run_id: str | None = None


class NoteUpdate(BaseModel):
    title: str | None = None
    body: str | None = None
    tags: str | None = None
    status: str | None = None


class PromoteBody(BaseModel):
    target: str
    horizon: int
    run_id: str


def _safe_name(value: str) -> str:
    return "".join(c if c.isalnum() or c in "-_." else "_" for c in value)[:80]


def ml_sections_for(is_cpcv: bool) -> list[str]:
    return [s for s in ML_SECTIONS if s != "paths" or is_cpcv]


def _describe_run(conn, run_id: str) -> dict | None:
    """Ce que le cadre de la page doit savoir d'un run, ML/DL (table `run`) ou RL (table `job`) ; `None` si l'identifiant est inconnu."""
    run = trackdb.get_run(conn, run_id)
    if run is not None:
        try:
            cfg = json.loads(run.get("config_json") or "{}")
        except ValueError:
            cfg = {}
        scheme = (cfg.get("validation") or {}).get("scheme", "walkforward")
        return {"kind": trackdb.run_family(cfg), "mode": "ml", "run_id": run_id, "name": cfg.get("name") or run_id, "target": run["target"],
                "horizon": run["horizon"], "status": run["status"], "started_at": run["started_at"], "finished_at": run.get("finished_at"),
                "scheme": scheme, "snapshot_id": run.get("snapshot_id"), "config_hash": run.get("config_hash"), "git_sha": run.get("git_sha"),
                "seed": run.get("seed"), "sections": ml_sections_for(scheme == "cpcv")}
    rl = rl_sections.load_run(conn, run_id)
    if rl is not None:
        res = rl.result or {}
        obj = rl.config.get("objective") or {}
        return {"kind": "rl", "mode": "rl", "run_id": run_id, "name": res.get("name") or rl.config.get("name") or run_id,
                "target": res.get("target") or obj.get("target_symbol"), "horizon": (obj.get("horizons") or [1])[0], "status": rl.row["status"],
                "started_at": rl.row["started_at"] or rl.row["created_at"], "finished_at": rl.row["finished_at"], "scheme": "walkforward",
                "algo": res.get("algo") or (rl.config.get("rl") or {}).get("algo"), "sections": list(RL_SECTIONS)}
    return None


def _journal(fn):
    def work():
        conn = trackdb.connect()
        try:
            return fn(conn)
        finally:
            conn.close()
    return run_in_threadpool(work)


def _register_runs(app: FastAPI, templates, context) -> None:
    """Analyse d'un run, exports et comparaison d'analyses."""

    @app.get("/api/horizon-power")
    def horizon_power(holdout_months: Annotated[int, Query(ge=1, le=60)] = D.DEFAULT_HOLDOUT_MONTHS):
        """QT22 (lot J, 2026-12-23) : ce que le contrôle final pourra distinguer du hasard, horizon par horizon, AVANT de lancer. `auc` : la plus
        petite AUC vue 4 fois sur 5, None quand le contrôle final n'a pas assez de blocs indépendants (« non mesurable »)."""
        out = {}
        for h in D.SELECTABLE_HORIZONS:
            rows = feasibility.expected_holdout_rows(holdout_months, h)
            auc = feasibility.detectable_auc(rows, h)
            out[str(h)] = {"rows": rows, "blocks": round(feasibility.independent_blocks(rows, h), 1), "auc": None if auc is None else round(auc, 3)}
        return {"horizons": out, "holdout_months": holdout_months, "min_blocks": feasibility.MIN_BLOCKS_PER_HORIZON}

    @app.get("/runs/{run_id}/analyse")
    def analyse_page(request: Request, run_id: str):
        conn = trackdb.connect()
        try:
            info = _describe_run(conn, run_id)
        finally:
            conn.close()
        if info is None:
            raise HTTPException(status_code=404, detail="Run introuvable")
        return templates.TemplateResponse(request, "run_analysis.html", {"info": info, **context(request)})

    @app.get("/api/runs/{run_id}/analysis/{section}")
    async def analysis_api(request: Request, run_id: str, section: str):
        params = dict(request.query_params)

        def work():
            conn = trackdb.connect()
            try:
                if trackdb.get_run(conn, run_id) is not None:
                    if section not in registry.SECTIONS:
                        return "unknown"
                    return registry.build(conn, run_id, section, params, db_key=trackdb.default_db_path())
                if rl_sections.is_rl_job(conn, run_id):
                    if section not in RL_SECTIONS:
                        return "unknown"
                    return rl_sections.build(conn, run_id, section)
                return None
            finally:
                conn.close()

        result = await run_in_threadpool(work)
        if result is None:
            raise HTTPException(status_code=404, detail="Run introuvable")
        if result == "unknown":
            raise HTTPException(status_code=404, detail="Section inconnue")
        return JSONResponse(result)

    @app.get("/api/runs/{run_id}/export/predictions.csv")
    async def export_predictions(run_id: str, trial: int | None = None):
        def work():
            conn = trackdb.connect()
            try:
                return exports.predictions_csv(conn, run_id, trial)
            finally:
                conn.close()
        body = await run_in_threadpool(work)
        if body is None:
            raise HTTPException(status_code=404, detail="Run introuvable")
        suffix = f"_essai{trial}" if trial is not None else ""
        return Response(body, media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="predictions_{_safe_name(run_id)}{suffix}.csv"'})

    @app.get("/api/runs/{run_id}/export/predictions.parquet")
    async def export_predictions_parquet(run_id: str, trial: int | None = None):
        """D43 (200 idées, 2026-12-08) : les prédictions d'un essai en Parquet (format machine, types conservés)."""
        def work():
            conn = trackdb.connect()
            try:
                return exports.predictions_parquet(conn, run_id, trial)
            finally:
                conn.close()
        body = await run_in_threadpool(work)
        if body is None:
            raise HTTPException(status_code=404, detail="Run introuvable")
        suffix = f"_essai{trial}" if trial is not None else ""
        return Response(body, media_type="application/vnd.apache.parquet",
                        headers={"Content-Disposition": f'attachment; filename="predictions_{_safe_name(run_id)}{suffix}.parquet"'})

    @app.get("/api/runs/{run_id}/export/equity.csv")
    async def export_equity(run_id: str, cost_bps: float = 5.0):
        def work():
            conn = trackdb.connect()
            try:
                return exports.equity_csv(conn, run_id, max(0.0, min(500.0, cost_bps)))
            finally:
                conn.close()
        body = await run_in_threadpool(work)
        if body is None:
            raise HTTPException(status_code=404, detail="Courbes indisponibles pour ce run")
        return Response(body, media_type="text/csv; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="equite_{_safe_name(run_id)}.csv"'})

    @app.get("/runs/{run_id}/analyse/export")
    async def analyse_export(request: Request, run_id: str, print_pdf: int = Query(0, alias="print")):
        """Rapport autonome : un seul fichier HTML (styles, scripts et données de toutes les sections), lisible hors ligne et imprimable en PDF.
        D21 (200 idées, 2026-12-08) : `?print=1` sert le même rapport dans l'onglet (pas en téléchargement) et ouvre la boîte d'impression du
        navigateur une fois les graphiques tracés -- « Enregistrer au format PDF » y donne le PDF, graphiques compris (`@media print`)."""
        def work():
            conn = trackdb.connect()
            try:
                info = _describe_run(conn, run_id)
                if info is None:
                    return None, None
                if info["mode"] == "ml":
                    return info, exports.all_sections(conn, run_id, trackdb.default_db_path())
                data = {}
                for name in RL_SECTIONS:
                    data[name] = rl_sections.build(conn, run_id, name)
                return info, data
            finally:
                conn.close()
        info, data = await run_in_threadpool(work)
        if info is None:
            raise HTTPException(status_code=404, detail="Run introuvable")
        ctx = context(request)
        scripts = _ML_SCRIPTS if info["mode"] == "ml" else _RL_SCRIPTS
        js = "\n".join((STATIC / name).read_text(encoding="utf-8") for name in scripts)
        css = "\n".join((STATIC / name).read_text(encoding="utf-8") for name in ("patrick.css", "patrick-pages.css", "analysis.css"))
        embed = json.dumps(data or {}, ensure_ascii=False).replace("<", "\\u003c")        # jamais de « </script » ni de « <!-- » dans la page
        i18n_js = i18n.js_strings(ctx["lang"], f"/runs/{run_id}/analyse")
        page = templates.get_template("run_analysis_export.html").render(
            {"info": info, "t": ctx["t"], "lang": ctx["lang"], "css": css, "js": js.replace("</script", "<\\/script"), "embed_json": embed, "i18n_js": i18n_js,
             "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),  # noqa: DTZ005 -- horodatage local voulu, comme les sauvegardes
             "print_pdf": bool(print_pdf)})
        if print_pdf:
            return HTMLResponse(page)
        return HTMLResponse(page, headers={"Content-Disposition": f'attachment; filename="analyse_{_safe_name(run_id)}.html"'})

    @app.get("/analyses/comparer")
    def analyses_compare_page(request: Request, run_ids: Annotated[list[str] | None, Query()] = None):
        ids = list(dict.fromkeys(run_ids or []))
        if not 2 <= len(ids) <= compare_mod.MAX_RUNS:
            raise HTTPException(status_code=400, detail="Sélectionne entre 2 et 4 runs à comparer.")
        conn = trackdb.connect()
        try:
            known = [trackdb.get_run(conn, i) is not None for i in ids]
        finally:
            conn.close()
        if not all(known):
            raise HTTPException(status_code=404, detail="Un run sélectionné est introuvable (ou est un run RL : se comparent depuis l'Historique).")
        return templates.TemplateResponse(request, "analyses_compare.html", {"run_ids": ids, **context(request)})

    @app.get("/api/analyses/compare")
    async def analyses_compare_api(run_ids: Annotated[list[str] | None, Query()] = None, cost_bps: float = 5.0, window: int = 120):
        ids = list(dict.fromkeys(run_ids or []))
        if not 2 <= len(ids) <= compare_mod.MAX_RUNS:
            raise HTTPException(status_code=400, detail="Sélectionne entre 2 et 4 runs à comparer.")

        def work():
            conn = trackdb.connect()
            try:
                return compare_mod.compare(conn, ids, max(0.0, min(500.0, cost_bps)), max(10, min(2000, window)), trackdb.default_db_path())
            finally:
                conn.close()
        result = await run_in_threadpool(work)
        if result is None:
            raise HTTPException(status_code=404, detail="Run introuvable")
        return JSONResponse(result)


def _register_health(app: FastAPI, templates, context) -> None:
    """Garde-fous, santé statistique, audit des fuites et santé de la plateforme."""

    @app.get("/garde-fous")
    def guardrails_page(request: Request):
        return templates.TemplateResponse(request, "garde_fous.html", context(request))

    @app.get("/sante-statistique")
    def stat_health_page(request: Request, alpha: float = 0.10):
        """D18 (200 idées, 2026-12-08) : santé statistique de toute la station (famille BH, attendus sous H0), chargée après la page."""
        alpha = min(0.5, max(0.001, float(alpha)))
        return templates.TemplateResponse(request, "stat_health.html", {**context(request), "alpha": alpha})

    @app.get("/audit-fuite")
    async def leak_audit_page(request: Request, target: str | None = None):
        """D34 (200 idées, 2026-12-08) : séries retardées ou retirées par la garde anti-fuite, et pourquoi (~0,15 s sur la vraie base)."""
        from patrick.tracking import leak_audit

        if (frame := instant.frame(request, templates, context, "la_title", "la_subtitle")) is not None:
            return frame

        def work():
            conn = trackdb.connect()
            try:
                return leak_audit.overview(conn), (leak_audit.for_target(conn, target) if target else None)
            finally:
                conn.close()
        overview, rows = await run_in_threadpool(work)
        return templates.TemplateResponse(request, "leak_audit.html", {**context(request), "la": overview, "target": target,
                                                                        "target_rows": rows})

    @app.get("/fragments/stat-health", response_class=HTMLResponse)
    async def stat_health_fragment(request: Request, alpha: float = 0.10):
        from patrick.tracking import stat_health
        alpha = min(0.5, max(0.001, float(alpha)))

        def work():
            conn = trackdb.connect()
            try:
                return stat_health.overview(conn, alpha)
            finally:
                conn.close()
        data = await run_in_threadpool(_cached, f"stat_health:{alpha}", work)
        return templates.TemplateResponse(request, "_stat_health.html", {**context(request), "sh": data})

    @app.get("/fragments/stat-evidence", response_class=HTMLResponse)
    async def stat_evidence_fragment(request: Request):
        """QT20, QT21, QT23 (lot J) : lectures d'ensemble des preuves, sans effet sur aucune décision."""
        snap = await run_in_threadpool(cached_views.STAT_EVIDENCE.get, None, None, False, cached_views.FIRST_BUILD_WAIT_S)
        if snap is None:
            return templates.TemplateResponse(request, "_view_preparing.html", context(request), status_code=202)
        return templates.TemplateResponse(request, "_stat_evidence.html", {**context(request), "ev": snap.value})

    @app.get("/api/garde-fous/summary")
    async def guardrails_summary():
        def work():
            conn = trackdb.connect()
            try:
                return guardrails.summary(conn)
            finally:
                conn.close()
        return JSONResponse(await run_in_threadpool(_cached, "guardrails_summary", work))

    def _health_page(request: Request, name: str | None = None):
        """Le cadre de /sante s'affiche tout de suite ; les contrôles (planificateur Windows ~3 s, base) arrivent par `/fragments/health-checks`.
        Avant, la page attendait tous les contrôles : 6 à 26 s quand le worker et les prédictions du jour tournaient (mesuré le 01/12/2026)."""
        text = weekly_report.read(name) if name else None
        if name and text is None:
            raise HTTPException(status_code=404, detail="Rapport introuvable")
        from patrick.system import night_status
        return templates.TemplateResponse(request, "sante.html", {
            **context(request), "reports": weekly_report.list_reports(),
            "report_name": name, "report_text": text, "night": night_status.night_status(),
            "health_keys": health.KEYS, "limits": health_history.thresholds(), "limits_range": health_history.LIMITS})

    @app.get("/fragments/health-checks")
    async def health_checks_fragment(request: Request):
        def work():
            conn = trackdb.connect()
            try:
                items = health.checks(conn)
            finally:
                conn.close()
            health_history.record(items, complete=True)
            return items, health_history.strips()
        items, strips = await run_in_threadpool(work)
        return templates.TemplateResponse(request, "_health_checks.html", {**context(request), "checks": items, "overall": health.overall(items),
                                                                           "strips": strips, "remedies": health.REMEDIES})

    @app.get("/fragments/health-checks/{key}")
    def health_check_fragment(request: Request, key: str):
        """Un seul contrôle (RA4) : sa ligne de tableau, ou rien quand il n'a pas lieu d'être (données sur le disque de la base)."""
        if key not in health.KEYS:
            raise HTTPException(status_code=404, detail="Contrôle inconnu")
        conn = trackdb.connect()
        try:
            items = health.checks(conn, only=(key,))
        finally:
            conn.close()
        health_history.record(items)
        return templates.TemplateResponse(request, "_health_check.html", {**context(request), "checks": items, "strips": health_history.strips(),
                                                                          "remedies": health.REMEDIES})

    @app.get("/fragments/night-queue")
    async def night_queue_fragment(request: Request):
        """D27 (200 idées, 2026-12-08) : la file d'attente sur une frise (durées attendues) et le budget du réentraînement automatique."""
        import datetime as dt

        from patrick.live import second_pass
        from patrick.system import class_budget, night_report, user_activity
        from patrick.tracking import auto_retrain
        from patrick.webapp import run_manager

        def work():
            active, queue = run_manager.active_run(), run_manager.queued_runs()
            conn = trackdb.connect()
            try:
                ids = [j["id"] for j in ([active] if active else []) + queue]
                marks = ",".join("?" for _ in ids)
                auto = {r[0] for r in conn.execute(f"SELECT job_id FROM relaunch_log WHERE source = ? AND job_id IN ({marks})",
                                                    (auto_retrain.SOURCE, *ids))} if ids else set()
                used = auto_retrain.used_this_week(conn)
                spent = class_budget.used(conn)
            finally:
                conn.close()
            left = night_report.countdown(night_report.build(now=now), now)
            return run_manager.night_queue(active, queue, auto), {"budget": auto_retrain.weekly_budget(), "used": used}, left, spent
        now = local_now()                                    # heures de la frise : celles de la machine
        plan, budget, left, spent = await run_in_threadpool(work)
        limits = class_budget.budgets()
        classes = [{"key": name, "limit": limits.get(name), "used": spent.get(name, 0.0)} for name in class_budget.CLASSES]
        hours = max(1.0, plan["total_s"] / 3600)
        step = 1 if hours <= 8 else (2 if hours <= 16 else 4)
        ticks = [{"h": h, "label": (now + dt.timedelta(hours=h)).strftime("%H:%M")} for h in range(0, int(hours) + 1, step)]
        return templates.TemplateResponse(request, "_night_queue.html", {**context(request), "plan": plan, "budget": budget, "left": left, "quiet": user_activity.quiet_minutes(), "night_passes": second_pass.passes(),
                                                                          "classes": classes, "limited": bool(limits),
                                                                          "scale_h": hours, "ticks": ticks,
                                                                          "end": (now + dt.timedelta(seconds=plan["total_s"])).strftime("%d/%m %H:%M")})

    @app.get("/fragments/night-history")
    def night_history_fragment(request: Request):
        """VI10 (26/11) : frise des dernières nuits (durée de chaque étape), chargée après l'affichage de /sante."""
        from patrick.system import night_history, night_report
        nights = night_history.history()
        names = sorted({s["name"] for n in nights for s in n["steps"]})
        scale = max([n["total_h"] for n in nights] + [1.0])
        conn = trackdb.connect()
        try:
            paused = live_pause.listing(conn, utc_now())
        finally:
            conn.close()
        return templates.TemplateResponse(request, "_night_history.html", {**context(request), "nights": nights,
                                                                            "names": names, "scale": scale,
                                                                            "phases": night_history.phase_medians(nights),
                                                                            "report": night_report.build(now=local_now()),
                                                                            "paused": paused, "pause_after": live_pause.PAUSE_AFTER})

    @app.get("/sante", response_class=HTMLResponse)
    def health_page(request: Request):
        return _health_page(request)

    @app.get("/sante/rapport/{name}.pdf")
    def health_report_pdf(name: str):
        """Le rapport hebdomadaire en PDF (A16), sans dépendance (`core/text_pdf.py`)."""
        from fastapi.responses import Response

        from patrick.core.text_pdf import text_to_pdf
        text = weekly_report.read(name)
        if text is None:
            raise HTTPException(status_code=404, detail="Rapport introuvable")
        pdf = text_to_pdf(f"PATRICK — {name}", text.splitlines())
        return Response(pdf, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{name.rsplit(".", 1)[0]}.pdf"'})

    @app.get("/sante/rapport/{name}", response_class=HTMLResponse)
    def health_report_page(request: Request, name: str):
        return _health_page(request, name)


def _register_diagnostics(app: FastAPI, templates, context) -> None:
    """Diagnostics : système, stockage et journaux techniques."""

    @app.get("/diagnostics")
    def diagnostics_page(request: Request):
        return templates.TemplateResponse(request, "diagnostics.html", context(request))

    @app.get("/api/diagnostics/system")
    async def diagnostics_system():
        def work():
            conn = trackdb.connect()
            try:
                return {"system": diagnostics.system(), "processes": diagnostics.processes(), "app": diagnostics.app_state(conn)}
            finally:
                conn.close()
        return JSONResponse(await run_in_threadpool(work))

    @app.get("/api/diagnostics/storage")
    async def diagnostics_storage():
        return JSONResponse(await run_in_threadpool(diagnostics.storage))

    @app.get("/api/diagnostics/logs")
    async def diagnostics_logs():
        return JSONResponse(await run_in_threadpool(diagnostics.list_logs))

    @app.get("/api/diagnostics/log")
    async def diagnostics_log(name: str, lines: int = 200):
        res = await run_in_threadpool(diagnostics.tail_log, name, lines)
        if res is None:
            raise HTTPException(status_code=404, detail="Journal introuvable")
        return JSONResponse(res)


def _register_notebook(app: FastAPI, templates, context) -> None:
    """Carnet de recherche et questions posées à un run."""

    @app.get("/carnet")
    def notebook_page(request: Request):
        return templates.TemplateResponse(request, "carnet.html", context(request))

    @app.get("/api/carnet/notes")
    async def notebook_list(q: str | None = None, kind: str | None = None, status: str | None = None, tag: str | None = None, archived: int = 0,
                            run_id: str | None = None, target: str | None = None, horizon: int | None = None):
        return JSONResponse({"notes": await _journal(lambda c: research_notes.list_notes(
            c, q=q, kind=kind, status=status, tag=tag, include_archived=bool(archived), run_id=run_id, target=target, horizon=horizon))})

    @app.get("/api/carnet/stats")
    async def notebook_stats():
        return JSONResponse(await _journal(research_notes.stats))

    @app.post("/api/runs/{run_id}/ask")
    def run_ask(run_id: str, body: AskBody):
        """A27 : question en langage naturel sur un run ; Claude répond depuis les seuls chiffres du run (`analysis/run_qa.py`)."""
        from patrick.analysis import run_qa

        if not run_qa.enabled():
            raise HTTPException(status_code=503, detail=run_qa.NO_CREDENTIALS)
        conn = trackdb.connect()
        try:
            ctx = run_qa.run_context(conn, run_id)
        finally:
            conn.close()
        if ctx is None:
            raise HTTPException(status_code=404, detail="run inconnu")
        try:
            return JSONResponse(run_qa.ask(body.question, ctx))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except run_qa.QAUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.post("/api/carnet/notes")
    async def notebook_create(body: NoteBody):
        try:
            nid = await _journal(lambda c: research_notes.create(c, body.kind, body.title, body.body, body.tags, body.target, body.horizon, body.run_id))
        except research_notes.NoteError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return JSONResponse({"note_id": nid})

    @app.post("/api/carnet/notes/{note_id}")
    async def notebook_update(note_id: int, body: NoteUpdate):
        try:
            await _journal(lambda c: research_notes.update(c, note_id, title=body.title, body=body.body, tags=body.tags, status=body.status))
        except research_notes.NoteError as exc:
            raise HTTPException(status_code=400 if str(exc) != "not_found" else 404, detail=str(exc)) from exc
        return JSONResponse({"ok": True})


def _register_live(app: FastAPI, templates, context) -> None:
    """Résultat réel et journal scellé des prédictions."""

    @app.get("/reel", response_class=HTMLResponse)
    async def live_board_page(request: Request):
        view = cached_views.LIVE_BOARD
        if (frame := instant.frame(request, templates, context, "lb_title", "lb_subtitle", views=(view.name,), live=True, marks="data-live-weeks")) is not None:
            return frame
        snap = await run_in_threadpool(view.get, None, None, False, cached_views.FIRST_BUILD_WAIT_S)     # lu dans le cache, jamais calculé ici
        info = {"snapshot_at": None if snap is None else snap.computed_at.astimezone().strftime("%Y-%m-%d %H:%M"),
                "snapshot_refreshing": view.status()["running"], "refresh_views": [view.name], "refresh_live": True}
        if snap is None:
            waiting = "_view_preparing.html" if instant.wants_body(request) else "_preparing_page.html"
            return templates.TemplateResponse(request, waiting, {**context(request), **info, "auto_reload": True}, status_code=202)
        return templates.TemplateResponse(request, "reel.html", {**context(request), **info, "board": snap.value,
                                                                  "series": home_board.weekly_series(snap.value)})

    @app.get("/journal")
    def journal_page(request: Request):
        return templates.TemplateResponse(request, "journal.html", context(request))

    @app.get("/api/journal/overview")
    async def journal_overview():
        return JSONResponse(await _journal(journal_view.overview))

    @app.get("/api/journal/entries")
    async def journal_entries(target: str | None = None, limit: int = 100, offset: int = 0):
        return JSONResponse(await _journal(lambda c: journal_view.entries(c, target, limit, offset)))

    @app.get("/api/journal/verify")
    async def journal_verify():
        return JSONResponse(await _journal(journal_view.verify))

    @app.get("/api/journal/export.csv")
    async def journal_export():
        body = await _journal(journal_view.export_csv)
        return Response(body, media_type="text/csv; charset=utf-8", headers={"Content-Disposition": 'attachment; filename="journal_predictions.csv"'})

    @app.post("/api/journal/seal")
    async def journal_seal():
        return JSONResponse(await _journal(journal_mod.seal_existing))


def _register_models(app: FastAPI, templates, context) -> None:
    """Champions, dérive, variables et cartes des analyses."""

    @app.get("/modeles")
    def models_page(request: Request):
        return templates.TemplateResponse(request, "modeles.html", {"card_mode": False, **context(request)})

    @app.get("/modeles/fiche")
    def model_card_page(request: Request, target: str, horizon: int):
        return templates.TemplateResponse(request, "modeles.html", {"card_mode": True, "target": target, "horizon": horizon, **context(request)})

    @app.get("/api/modeles/overview")
    async def models_overview():
        def work():
            conn = trackdb.connect()
            try:
                return model_registry.overview(conn)
            finally:
                conn.close()
        return JSONResponse(await run_in_threadpool(_cached, "models_overview", work))

    @app.get("/api/modeles/card")
    async def models_card(target: str, horizon: int):
        def work():
            conn = trackdb.connect()
            try:
                return model_registry.model_card(conn, target, horizon, trackdb.default_db_path())
            finally:
                conn.close()
        card = await run_in_threadpool(work)
        if card is None:
            raise HTTPException(status_code=404, detail="Aucun modèle exporté pour ce couple")
        return JSONResponse(card)

    @app.post("/api/modeles/promote")
    async def models_promote(body: PromoteBody):
        def work():
            conn = trackdb.connect()
            try:
                return model_registry.promote_version(conn, body.target, body.horizon, body.run_id, "manual")
            finally:
                conn.close()
        try:
            result = await run_in_threadpool(work)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        _forget("models_overview")
        _forget("live_board")                                   # le champion a changé : le résultat réel se relit tout de suite
        return JSONResponse(result)

    @app.get("/derive")
    def drift_page(request: Request):
        return templates.TemplateResponse(request, "derive.html", context(request))

    @app.get("/api/derive/overview")
    async def drift_overview():
        def work():
            conn = trackdb.connect()
            try:
                return drift_monitor.overview(conn)
            finally:
                conn.close()
        return JSONResponse(await run_in_threadpool(work))

    @app.get("/api/derive/detail")
    async def drift_detail(target: str, horizon: int):
        def work():
            conn = trackdb.connect()
            try:
                return drift_monitor.pair_detail(conn, target, horizon)
            finally:
                conn.close()
        return JSONResponse(await run_in_threadpool(work))

    @app.get("/variables")
    def variables_page(request: Request):
        return templates.TemplateResponse(request, "variables.html", context(request))

    @app.get("/api/variables/overview")
    async def variables_overview():
        def work():
            conn = trackdb.connect()
            try:
                return features_explorer.overview(conn)
            finally:
                conn.close()
        return JSONResponse(await run_in_threadpool(work))

    @app.get("/api/variables/detail")
    async def variables_detail(feature: str):
        if not feature or len(feature) > 300:
            raise HTTPException(status_code=400, detail="Variable invalide")

        def work():
            conn = trackdb.connect()
            try:
                return features_explorer.feature_detail(conn, feature)
            finally:
                conn.close()
        return JSONResponse(await run_in_threadpool(work))

    @app.get("/analyses")
    def analyses_page():
        """Ancienne page « Analyses » : fusionnée dans l'Historique (vue « Analyses ») ; liens et marque-pages conservés."""
        return RedirectResponse("/runs?vue=analyses", status_code=308)

    @app.get("/api/analyses/index")
    async def analyses_index():
        def work():
            conn = trackdb.connect()
            try:
                return hub.training_index(conn)
            finally:
                conn.close()
        return JSONResponse(await run_in_threadpool(_cached, "analyses_index", work))

    @app.get("/api/analyses/maps")
    async def analyses_maps():
        def work():
            conn = trackdb.connect()
            try:
                return hub.maps(conn)
            finally:
                conn.close()
        return JSONResponse(await run_in_threadpool(_cached, "analyses_maps", work))


def register(app: FastAPI, templates, context) -> None:
    """`context(request)` = constructeur de contexte i18n de l'application."""
    # l'ordre compte : une route fixe doit être déclarée avant la route à paramètre qui la recouvre
    for group in (_register_runs, _register_health, _register_diagnostics, _register_notebook, _register_live, _register_models):
        group(app, templates, context)
