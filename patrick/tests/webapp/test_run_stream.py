"""A18 (200 idées, 2026-12-09) : progression d'un run poussée en Server-Sent Events."""
from __future__ import annotations

import asyncio
import json
import sqlite3

from fastapi.testclient import TestClient

from patrick.tracking import db as trackdb
from patrick.tracking import jobs as jobs_db
from patrick.webapp import run_stream
from patrick.webapp.app import app


def _collect(gen, limit=50):
    async def go():
        out = []
        async for chunk in gen:
            out.append(chunk)
            if len(out) >= limit:
                break
        return out
    return asyncio.run(go())


async def _never():
    return False


def test_the_job_is_reread_only_when_the_database_changed_and_sent_only_when_it_changed():
    versions = iter([1, 1, 1, 2, 2, 3, 4])
    states = iter([{"status": "running", "pct": 10}, {"status": "running", "pct": 10}, {"status": "running", "pct": 40},
                   {"status": "done", "pct": 100}])
    builds = []

    def build():
        builds.append(1)
        return next(states)

    chunks = _collect(run_stream.status_events(build, lambda: next(versions), _never, tick_s=0, refresh_s=1e9, ping_s=1e9))
    payloads = [json.loads(c[len("data: "):]) for c in chunks if c.startswith("data: ")]
    assert [p["pct"] for p in payloads] == [10, 40, 100]          # l'état inchangé (version 2) n'est pas renvoyé
    assert len(builds) == 4                                        # versions 1, 2, 3, 4 : le job n'est pas relu quand rien n'a été écrit
    assert all(c.endswith("\n\n") for c in chunks)


def test_the_stream_ends_when_the_run_disappears_or_the_client_leaves():
    assert _collect(run_stream.status_events(lambda: None, lambda: 1, _never, tick_s=0)) == []

    async def gone():
        return True
    assert _collect(run_stream.status_events(lambda: {"status": "running"}, lambda: 1, gone, tick_s=0)) == []


def test_a_quiet_connection_gets_a_keepalive_comment():
    chunks = _collect(run_stream.status_events(lambda: {"status": "running"}, lambda: 1, _never, tick_s=0, refresh_s=1e9,
                                               ping_s=0, max_s=0.05), limit=3)
    assert chunks[0].startswith("data: ") and ": ping\n\n" in chunks[1:]


def test_data_version_changes_only_after_another_connection_writes(tmp_path):
    db = tmp_path / "x.db"
    writer = sqlite3.connect(db)
    writer.execute("CREATE TABLE t (x)")
    writer.commit()
    reader = run_stream.DataVersion(str(db))
    v0 = reader.read()
    assert reader.read() == v0
    writer.execute("INSERT INTO t VALUES (1)")
    writer.commit()
    assert reader.read() != v0
    assert run_stream.DataVersion(str(tmp_path / "absent.db")).read() is None


def test_the_stream_endpoint_sends_the_status_of_a_finished_run_then_closes(tmp_path, monkeypatch):
    db = str(tmp_path / "patrick.db")
    monkeypatch.setenv("PATRICK_DB_PATH", db)
    conn = trackdb.connect(db)
    job_id = jobs_db.enqueue_job(conn, json.dumps({"name": "lot"}))
    jobs_db.claim_next_job(conn, 1)
    jobs_db.finish_job(conn, job_id, "error", error="boum")
    conn.close()
    client = TestClient(app, base_url="http://127.0.0.1")
    assert client.get("/api/runs/inconnu/status/stream").status_code == 404
    res = client.get(f"/api/runs/{job_id}/status/stream")
    assert res.status_code == 200 and res.headers["content-type"].startswith("text/event-stream")
    events = [json.loads(line[len("data: "):]) for line in res.text.splitlines() if line.startswith("data: ")]
    assert len(events) == 1 and events[0]["status"] == "error" and events[0]["error"] == "boum" and "steps" in events[0]
