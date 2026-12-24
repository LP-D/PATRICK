"""RA21 et RA22 : temps de base, de rendu et de calcul d'une requête, requêtes SQL lentes au journal avec leur route."""
from __future__ import annotations

import logging
import re
import sqlite3

import pytest
from fastapi.testclient import TestClient

from patrick.core import request_timing
from patrick.tracking import db
from patrick.webapp.app import app


@pytest.fixture
def client():
    return TestClient(app, base_url="http://localhost")


def test_every_page_says_where_its_time_went(client):
    timing = dict(re.findall(r"(\w+);dur=([\d.]+)", client.get("/runs").headers["server-timing"]))
    parts = {k: float(v) for k, v in timing.items()}
    assert set(parts) == {"db", "render", "calc", "total"} and parts["db"] > 0 and parts["render"] > 0
    assert parts["db"] + parts["render"] + parts["calc"] == pytest.approx(parts["total"], abs=1)
    assert "server-timing" not in client.get("/static/app.js").headers


def test_reading_the_rows_counts_as_database_time():
    query = "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 300000) SELECT i FROM n"
    with request_timing.measured("essai") as timing:
        conn = db.connect()
        cursor = conn.execute(query)
        after_execute = timing.statements[query][1]
        assert sum(1 for _ in cursor) == 300_000                       # le parcours, pas `execute`, fait le travail
        assert timing.statements[query][1] > 3 * after_execute
        assert [r[0] for r in conn.execute(query + " LIMIT 3")] == [1, 2, 3] and next(conn.execute(query)) == (1,)
        conn.close()


def test_outside_a_measure_the_connection_is_the_plain_one():
    conn = db.connect()
    assert type(conn) is sqlite3.Connection and type(conn.execute("SELECT 1")) is sqlite3.Cursor
    conn.close()


def test_a_slow_query_is_logged_with_its_route_but_never_its_values(client, monkeypatch, caplog):
    monkeypatch.setattr(request_timing, "SLOW_SQL_S", 0.0)
    with caplog.at_level(logging.WARNING, logger="patrick.slow_sql"):
        client.get("/runs/SECRET_42/panel")
    lines = [r.getMessage() for r in caplog.records if r.name == "patrick.slow_sql"]
    assert lines and all("GET /runs/{run_id}/panel" in line for line in lines) and "SECRET" not in "".join(lines)
    assert request_timing.public_sql("SELECT a FROM t WHERE n = 'Léon''s' AND v > 1250.5 AND i IN (?,?, ?)") == \
        "SELECT a FROM t WHERE n = '…' AND v > 0 AND i IN (?, …)"
