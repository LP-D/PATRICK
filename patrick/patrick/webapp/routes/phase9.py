"""API du journal de la phase 9 (`/api/phase9/journal`, `/api/phase9/snapshot`) : plomberie gardée volontairement (KNOWN_ISSUES,
décision du 2026-08-11), jamais retirée sans l'accord de Léon.

A20 (200 idées, 2026-12-11) : sorti de `webapp/app.py` tel quel ; enregistré à la même place que les routes d'origine (même ordre)."""
from __future__ import annotations

from fastapi import FastAPI, Request

from patrick.tracking import db as trackdb


def register(app: FastAPI, templates, context) -> None:
    @app.get("/api/phase9/journal")
    def api_phase9_journal(limit: int = 20):
        conn = trackdb.connect()
        try:
            return {"entries": trackdb.list_phase9_journal_entries(conn, limit=limit)}
        finally:
            conn.close()


    @app.post("/api/phase9/journal")
    async def api_phase9_record_journal(request: Request):
        body = await request.json()
        action = str(body.get("action") or "manual_review")
        actor = str(body.get("actor") or "operator")
        reason = str(body.get("reason") or "phase9 review")
        before = body.get("before")
        after = body.get("after")
        conn = trackdb.connect()
        try:
            entry = trackdb.save_phase9_journal_entry(conn, action, actor, before, after, reason)
        finally:
            conn.close()
        return {"entry": entry}


    @app.post("/api/phase9/snapshot")
    async def api_phase9_snapshot(request: Request):
        body = await request.json()
        name = str(body.get("name") or "snapshot")
        state = body.get("state") or {}
        conn = trackdb.connect()
        try:
            snapshot_id = trackdb.save_phase9_snapshot(conn, name, state)
        finally:
            conn.close()
        return {"snapshot_id": snapshot_id, "snapshot_name": name}
