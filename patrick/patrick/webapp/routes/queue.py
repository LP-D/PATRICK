"""File d'attente des runs : état agrégé, pause, reprise, arrêt, retrait, ordre, retenue, tri par urgence, état de la nuit.

A20 (200 idées, 2026-12-11) : sorti de `webapp/app.py` tel quel ; enregistré à la même place que les routes d'origine (même ordre)."""
from __future__ import annotations

from datetime import datetime

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool

from patrick.tracking import db as trackdb
from patrick.tracking import jobs as jobs_db
from patrick.webapp import run_manager


def register(app: FastAPI, templates, context) -> None:
    @app.get("/api/night-status")
    def night_status_api():
        """État de la dernière tâche de nuit (D21) : la barre du haut ne montre une puce que si elle a échoué, été partielle ou manquée."""
        from patrick.system import night_status
        return night_status.night_status()


    @app.get("/api/run-state")
    def run_state():
        """Lightweight aggregated state (active run + queue) — periodic JS-side
        polling to track queue progress, distinct from the detailed polling of
        `/runs/{run_id}/status` (progress/logs of a specific run)."""
        from patrick.system import user_activity
        run_manager.recover_interrupted_runs()               # un worker disparu (PC éteint) : job remis en file, worker relancé
        active = run_manager.active_run()
        queue = run_manager.queued_runs()
        return {
            "active_run": active,
            "queue": queue,
            "waits_for_user": user_activity.quiet_minutes() if user_activity.active() else None,      # OP16 : entraînement suspendu
            "queue_eta": run_manager.queue_eta(active, queue),   # temps pour vider toute la file (hors veille et pause)
        }


    @app.post("/api/jobs/{job_id}/pause")
    def pause_job(job_id: str):
        job = run_manager.set_active_run_paused(job_id, True)
        if job is None:
            raise HTTPException(status_code=409, detail="Ce run n'est plus actif.")
        return job


    @app.post("/api/jobs/{job_id}/resume")
    def resume_job(job_id: str):
        job = run_manager.set_active_run_paused(job_id, False)
        if job is None:
            raise HTTPException(status_code=409, detail="Ce run n'est plus actif.")
        return job


    @app.post("/api/jobs/{job_id}/stop")
    def stop_job(job_id: str):
        try:
            stopped = run_manager.stop_active_run(job_id)
        except RuntimeError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        if not stopped:
            raise HTTPException(status_code=409, detail="Ce run n'est plus actif.")
        return {"stopped": True}


    @app.post("/api/jobs/recover")
    def recover_jobs():
        """Reprise explicite des jobs interrompus (le bouton « Reprendre » de l'interface, ou un test à la main)."""
        out = run_manager.recover_interrupted_runs(force=True)
        return {"requeued": len(out["requeued"]), "failed": len(out["failed"])}


    @app.delete("/api/queue/{job_id}")
    def remove_queued_job(job_id: str):
        if not run_manager.remove_queued_run(job_id):
            raise HTTPException(status_code=409, detail="Cet élément n'est plus dans la file.")
        return {"removed": 1}


    @app.post("/api/queue/reorder")
    async def reorder_queued_jobs(request: Request):
        """Body `{"order": [job_id, ...]}` = the full desired execution order of
        the queue. Returns the queue as it actually stands afterwards."""
        try:
            order = (await request.json())["order"]
            if not isinstance(order, list) or not all(isinstance(i, str) for i in order):
                raise TypeError
        except (ValueError, KeyError, TypeError):
            return JSONResponse({"error": "order doit être une liste d'identifiants."}, status_code=400)
        return {"queue": run_manager.reorder_queued_runs(order)}


    @app.post("/api/queue/{job_id}/after")
    async def run_after(job_id: str, request: Request):
        """IM26 : `{"parent": id}` = ce run ne part que si l'autre réussit ; `{"parent": null}` = il n'attend plus rien. Renvoie la file."""
        try:
            parent = (await request.json())["parent"]
            if parent is not None and not isinstance(parent, str):
                raise TypeError
        except (ValueError, KeyError, TypeError):
            return JSONResponse({"error": "parent doit être un identifiant de run ou null."}, status_code=400)
        try:
            return {"queue": await run_in_threadpool(run_manager.run_after, job_id, parent)}
        except jobs_db.DependencyError as refused:
            raise HTTPException(status_code=409, detail=context(request)["t"](f"qd_refused_{refused.reason}")) from refused


    @app.post("/api/queue/budgets")
    async def set_class_budgets(request: Request):
        """IM25 : heures de calcul par semaine et par classe d'actifs (formulaire de /sante) ; un champ vide retire la limite."""
        from patrick.system import class_budget
        form = await request.form()
        class_budget.set_budgets({name: str(form.get(name) or "").strip().replace(",", ".") for name in class_budget.CLASSES})
        return RedirectResponse("/sante#nuit", status_code=303)


    @app.post("/api/queue/quiet")
    async def set_quiet(request: Request):
        """OP16 : minutes sans clavier ni souris avant que l'entraînement tourne (formulaire de /sante) ; vide = désactivé."""
        from patrick.live import second_pass
        from patrick.system import user_activity
        form = await request.form()
        user_activity.set_quiet_minutes(str(form.get("minutes") or "").strip())
        if "night_passes" in form:                                     # OP15
            second_pass.set_passes(form.get("night_passes"))
        return RedirectResponse("/sante#nuit", status_code=303)


    @app.post("/api/queue/hold")
    async def hold_queue(request: Request):
        """FO26 (25/11) : `{"until": "AAAA-MM-JJTHH:MM"}` retient la file jusqu'à cette heure locale ; `{"until": null}` la relâche."""
        from patrick.system import queue_hold
        body = await request.json()
        raw = body.get("until") if isinstance(body, dict) else None
        if raw:
            try:
                until = datetime.fromisoformat(str(raw))
            except ValueError:
                return JSONResponse({"error": "heure attendue au format AAAA-MM-JJTHH:MM"}, status_code=400)
            queue_hold.set_hold(until)
        else:
            queue_hold.set_hold(None)
        until = queue_hold.hold_until()
        return {"until": until.isoformat(timespec="minutes") if until and queue_hold.held() else None}


    @app.post("/api/queue/sort-urgency")
    def sort_queue_by_urgency():
        """AM9 (25/11) : range la file par urgence (paires sans champion, puis champions les plus anciens) ; renvoie la file rangée."""
        from patrick.tracking import queue_urgency
        conn = trackdb.connect()
        try:
            order = queue_urgency.sorted_queue(conn)
        finally:
            conn.close()
        return {"queue": run_manager.reorder_queued_runs(order)}


    @app.delete("/api/queue")
    def clear_queued_jobs():
        return {"removed": run_manager.clear_queued_runs()}
