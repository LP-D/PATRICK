"""Page `/reglages` et API `/api/app/*` : tout ce qu'un utilisateur règle sans toucher à un fichier —
dossier partagé entre PC, mises à jour, fenêtre, sauvegardes.

SÉCURITÉ : ces routes modifient des réglages locaux et peuvent lancer des processus. Elles sont protégées, comme
toutes les routes de l'application, par `webapp/security.LocalGuardMiddleware` (hôte local, pas de requête
venue d'un autre site : CSRF et « DNS rebinding »).
"""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import uuid
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from starlette.concurrency import run_in_threadpool

from patrick.core import paths as data_paths
from patrick.desktop import launcher, prefs, runtime, share, shortcuts, training, update
from patrick.sync import core as sync
from patrick.webapp import nav_registry
from patrick.webapp.i18n import core as i18n

BOOT_ID = uuid.uuid4().hex                      # change à chaque démarrage du serveur : la page sait qu'il a redémarré
LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]", "::1"}
OPEN_TARGETS = ("data", "logs", "backups", "shared", "install")


async def _json(request: Request) -> dict:
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Corps JSON attendu.")
    return body


def _backups_dir() -> Path:
    """Dossier des sauvegardes de la racine de données ; si son disque manque, le dossier attendu (listé comme vide)."""
    try:
        return data_paths.backups_dir()
    except data_paths.DataRootUnavailable:
        return data_paths.configured_data_root() / "backups"


def backups_info() -> dict:
    folder = _backups_dir()
    files = sorted(folder.glob("patrick_backup_*.db"), key=lambda p: p.stat().st_mtime) if folder.is_dir() else []
    latest = datetime.fromtimestamp(files[-1].stat().st_mtime).strftime("%Y-%m-%d %H:%M") if files else None  # noqa: DTZ006
    return {"count": len(files), "latest": latest}


def paths() -> dict:
    return {"data": str(runtime.data_dir()), "logs": str(runtime.log_dir()), "backups": str(_backups_dir()),
            "install": str(runtime.repo_root()), "shared": sync.configured_folder()}


def spawn_relaunch(*, do_sync: bool = False, do_update: bool = False, stop_worker: bool = False) -> None:
    """Lance l'assistant détaché qui arrête ce serveur, met à jour / synchronise, puis le relance."""
    args = [runtime.console_python(), "-m", "patrick.desktop", "relaunch", "--server-pid", str(os.getpid())]
    if do_sync:
        args.append("--sync")
    if do_update:
        args.append("--update")
    if stop_worker:
        args.append("--stop-worker")
    runtime.spawn_detached(args, cwd=runtime.project_dir(), log=runtime.log_dir() / "relaunch.log")


def spawn_backup() -> None:
    runtime.spawn_detached(
        [runtime.console_python(), str(runtime.project_dir() / "scripts" / "backup_db.py"), "--log-file",
         str(runtime.log_dir() / "backup.log")], cwd=runtime.project_dir())


def open_in_explorer(target: Path) -> None:
    if os.name == "nt":
        os.startfile(target)
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(target)])


def ago_text(moment: dict | None, t) -> str:
    """« il y a 3 h » d'une date de `exchange_view.when`. Une chaîne simple, pas une macro : glissée dans une autre traduction, une macro
    serait échappée deux fois (« l&#39;instant »)."""
    if not moment:
        return t("app_status_never")
    minutes = int(moment["age_min"])
    if minutes < 1:
        return t("app_xchg_now")
    if minutes < 60:
        return t("app_xchg_ago_min", n=minutes)
    if minutes < 48 * 60:
        return t("app_xchg_ago_h", n=minutes // 60)
    return t("app_xchg_ago_d", n=minutes // (24 * 60))


def _db_path() -> str:
    from patrick.tracking import db as trackdb

    return trackdb.default_db_path()


def register(app: FastAPI, templates, context) -> None:
    """`context(request)` = constructeur de contexte i18n de l'application."""

    @app.get("/reglages")
    def settings_page(request: Request):
        return templates.TemplateResponse(request, "reglages.html", {
            **context(request), "windows": os.name == "nt", "all_pages": nav_registry.labelled_pages(i18n.translator(i18n.get_lang(request)))})

    @app.get("/api/app/boot")
    def boot(request: Request):
        return {"boot_id": BOOT_ID}

    @app.get("/healthz")
    def healthz():
        """État du serveur en quelques millisecondes (AM27 du 25/11) : version du code, schéma de la base, worker vivant.

        `server_too_old` : la base a reçu des migrations plus récentes que le code qui tourne (serveur lancé avant une mise à jour,
        cause des blocs « Chargement… » puis 404) ; `migrations_pending` : l'inverse. Lu par le lanceur et par la barre du haut."""
        from patrick.tracking import db as trackdb
        out: dict = {"ok": True, "boot_id": BOOT_ID, "code_schema": trackdb._latest_migration_version()}
        try:
            conn = trackdb.connect()
            try:
                out["db_schema"] = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0]
                hb = conn.execute("SELECT pid, updated_at FROM worker_heartbeat WHERE id = 1").fetchone()
            finally:
                conn.close()
        except sqlite3.Error as exc:
            return JSONResponse({**out, "ok": False, "error": f"base illisible : {exc}"}, status_code=503)
        out["server_too_old"] = bool(out["db_schema"] and out["db_schema"] > out["code_schema"])
        out["migrations_pending"] = bool(out["db_schema"] is not None and out["db_schema"] < out["code_schema"])
        alive = False
        if hb:
            try:
                import psutil
                alive = bool(psutil.pid_exists(int(hb[0])))
            except (ImportError, ValueError, TypeError):
                alive = False
        out["worker"] = {"pid": hb[0] if hb else None, "heartbeat": hb[1] if hb else None, "alive": alive}
        return out

    @app.get("/api/app/health")
    def health_state():
        """L'état de santé complet en JSON (IM7), pour une tâche planifiée ou un script. Le même état est écrit chaque nuit dans
        `<base>.health.json` (clé `last`) : il se lit aussi quand PATRICK est fermé."""
        from patrick.tracking import db as trackdb
        from patrick.tracking import health, health_history
        conn = trackdb.connect()
        try:
            items = health.checks(conn)
        finally:
            conn.close()
        health_history.record(items, complete=True)
        return health_history.export(items)

    @app.post("/api/app/health-limits")
    async def set_health_limits(request: Request):
        from patrick.tracking import health_history
        try:
            return health_history.set_thresholds(await _json(request))
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    @app.get("/api/app/overview")
    def overview(request: Request):
        return {
            "boot_id": BOOT_ID,
            "prefs": prefs.all_prefs(),
            "share": share.current(),
            "version": update.describe(),
            "update": update.load_state(),
            "paths": paths(),
            "backups": backups_info(),
            "last_launch": launcher.read_json(launcher.LAST_LAUNCH),
            "windows": os.name == "nt",
        }

    @app.post("/api/app/prefs")
    async def set_prefs(request: Request):
        try:
            return prefs.update(await _json(request))
        except prefs.PrefError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    @app.post("/api/app/notify-test")
    def notify_test():
        from patrick.system import notify
        return {"sent": notify.phone("Essai", "La notification sur téléphone fonctionne.")}

    # --- dossier partagé -------------------------------------------------------------------------------------------
    @app.get("/api/app/share/suggestions")
    async def share_suggestions(request: Request):
        return {"suggestions": await run_in_threadpool(share.suggest_folders)}

    @app.post("/api/app/share/inspect")
    async def share_inspect(request: Request):
        body = await _json(request)
        info = await run_in_threadpool(share.inspect_folder, str(body.get("folder") or ""))
        return {**info, "default_wealth_reference": share.default_wealth_reference(info)}

    @app.post("/api/app/share/browse")
    async def share_browse(request: Request):
        body = await _json(request)

        def pick() -> str | None:
            args = [runtime.console_python(), "-m", "patrick.desktop", "pick-folder"]
            if body.get("initial"):
                args += ["--initial", str(body["initial"])]
            proc = runtime.run_hidden(args, cwd=runtime.project_dir(), timeout=600)
            try:
                return json.loads(proc.stdout.strip().splitlines()[-1]).get("folder")
            except (ValueError, IndexError, AttributeError):
                return None

        return {"folder": await run_in_threadpool(pick)}

    @app.post("/api/app/share/apply")
    async def share_apply(request: Request):
        body = await _json(request)
        folder = body.get("folder") or None
        try:
            return await run_in_threadpool(
                lambda: share.apply(folder, wealth_reference=body.get("wealth_reference"),
                                    schedule=body.get("schedule")))
        except share.ShareError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    @app.get("/api/app/share/status")
    async def share_status(request: Request):
        folder = sync.configured_folder()
        if not folder:
            return {"folder": None}
        try:
            return await run_in_threadpool(sync.status, folder)
        except (sync.SyncError, OSError, ValueError, KeyError) as exc:
            return JSONResponse({"error": f"Dossier partagé illisible : {exc}"}, status_code=200)

    @app.get("/fragments/reglages/echange", response_class=HTMLResponse)
    async def share_exchange_fragment(request: Request):
        """Échange par lots et publication complète (ADR 0047) : dernier envoi, runs en attente, derniers lots reçus, motif d'un report.
        Fichiers d'état de ce PC et deux petites tables en lecture seule : jamais le dossier partagé, jamais l'empreinte de la base."""
        from patrick.sync import exchange_view

        view = await run_in_threadpool(exchange_view.overview, sync.configured_folder(), _db_path())
        ctx = context(request)
        return templates.TemplateResponse(request, "_share_exchange.html", {**ctx, "x": view, "ago": lambda w: ago_text(w, ctx["t"])})

    # --- relance / mise à jour -------------------------------------------------------------------------------------
    @app.get("/fragments/reglages/prochain-lot", response_class=HTMLResponse)
    def next_lot(request: Request):
        """AM44 : ce que contiendra le prochain lot, lu sur ce PC seulement."""
        from patrick.sync import exchange_view
        return templates.TemplateResponse(request, "_share_next_lot.html", {**context(request), "lot": exchange_view.next_lot(sync.configured_folder(), _db_path())})

    @app.post("/api/app/sync-now")
    async def sync_now(request: Request):
        if not sync.configured_folder():
            return JSONResponse({"error": "Aucun dossier partagé."}, status_code=400)
        if await run_in_threadpool(lambda: runtime.worker_running()):
            return JSONResponse({"error": "busy"}, status_code=409)
        spawn_relaunch(do_sync=True)
        return {"ok": True}

    @app.post("/api/app/update/check")
    async def update_check(request: Request):
        return await run_in_threadpool(update.check)

    @app.post("/api/app/update/apply")
    async def update_apply(request: Request):
        """Sans entraînement : mise à jour tout de suite. Pendant un entraînement (demande du 25/11) : 409 sans `mode` ;
        `{"mode": "after_run"}` = à la fin du run en cours ; `{"mode": "now"}` = le worker est arrêté, le run reprend après la relance.
        Un worker en pause ou sans travail n'est pas un entraînement : rien à demander, il repart tel quel après la mise à jour."""
        try:
            body = await request.json()
        except ValueError:
            body = None
        mode = body.get("mode") if isinstance(body, dict) else None
        busy = await run_in_threadpool(lambda: runtime.worker_running() and training.state() not in (training.PAUSED, training.WAITING))
        if busy and mode not in ("now", "after_run"):
            return JSONResponse({"error": "busy"}, status_code=409)
        if busy and mode == "after_run":
            await run_in_threadpool(update.request_after_run)
            return {"ok": True, "scheduled": True}
        spawn_relaunch(do_update=True, stop_worker=busy and mode == "now")
        return {"ok": True}

    @app.get("/api/app/relaunch")
    def relaunch_state(request: Request):
        return {"boot_id": BOOT_ID, **launcher.read_json(launcher.RELAUNCH_STATE)}

    # --- divers ----------------------------------------------------------------------------------------------------
    @app.post("/api/app/open")
    async def open_folder(request: Request):
        what = (await _json(request)).get("what")
        if what not in OPEN_TARGETS:
            raise HTTPException(status_code=400, detail="Dossier inconnu.")
        target = paths().get(what)
        # CO13 : accès disque hors de la boucle asynchrone (un dossier synchronisé lent gelait tout le serveur)
        if not target or not await run_in_threadpool(Path(target).is_dir):
            raise HTTPException(status_code=404, detail="Dossier introuvable.")
        await run_in_threadpool(open_in_explorer, Path(target))
        return {"ok": True}

    @app.post("/api/app/shortcuts")
    async def make_shortcuts(request: Request):
        code = await run_in_threadpool(shortcuts.create)
        return JSONResponse({"ok": code == 0}, status_code=200 if code == 0 else 500)

    @app.post("/api/app/backup-now")
    async def backup_now(request: Request):
        if not await run_in_threadpool(os.path.exists, _db_path()):
            return JSONResponse({"error": "Pas de base à sauvegarder."}, status_code=400)
        if await run_in_threadpool(runtime.backup_running):      # deux copies de 71 Go en même temps : double durée, double disque
            return JSONResponse({"error": "Une sauvegarde est déjà en cours."}, status_code=409)
        spawn_backup()
        return {"ok": True}
