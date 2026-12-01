"""Cycle du pilote des fonds sur une grosse base : aucune requête d'UN essai ne parcourt tout un échantillon de `prediction`.

Nuit du 30/11/2026 : plus de 2 h de cycle (56 stratégies, dont 24 fonds réels neufs). Chaque règle créée appelait
`sim_engine.available_segments`, que SQLite servait par `idx_pred_split` : toutes les lignes test/holdout/live de tous les essais
(58 millions, 50 Go lus, plus de 10 min par règle) au lieu des quelques milliers de lignes de l'essai par la clé primaire."""
from __future__ import annotations

import datetime as dt

import fund_support as fs
import pytest
from test_fund_selection import World

from patrick.fund import autopilot, store, systematic
from patrick.simulate import engine as sim_engine

UP, DOWN = 3, 0
SIGNALS = [("2026-01-12", UP, 0.6), ("2026-01-13", UP, 0.6), ("2026-01-15", DOWN, 0.6)]
# Statistiques du planificateur de la vraie base le 30/11/2026 (`ANALYZE` échantillonné : `tracking.db.ensure_planner_stats`,
# `system.worker.refresh_planner_stats`) : avec elles, SQLite croit qu'un échantillon et un essai pèsent autant (1001 lignes).
REAL_STATS = [("prediction", "idx_pred_path", "24695424 1001"), ("prediction", "idx_pred_split", "33119060 1001 30"),
              ("prediction", "sqlite_autoindex_prediction_1", "58124700 1001 1 1")]


@pytest.fixture(autouse=True)
def _quotes(monkeypatch):
    fs.install(monkeypatch)


@pytest.fixture
def world(conn, monkeypatch):
    return World(conn, monkeypatch)


def _real_planner_stats(conn) -> None:
    conn.execute("ANALYZE sqlite_schema")                       # crée sqlite_stat1
    conn.execute("DELETE FROM sqlite_stat1 WHERE tbl = 'prediction'")
    conn.executemany("INSERT INTO sqlite_stat1 (tbl, idx, stat) VALUES (?, ?, ?)", REAL_STATS)
    conn.commit()
    conn.execute("ANALYZE sqlite_schema")                       # recharge les statistiques dans la connexion


def _per_trial_plans(conn, statements: list[str]) -> list[tuple[str, str]]:
    """`(requête, plan)` de chaque requête sur `prediction` filtrée sur un essai (`trial_id = …`)."""
    out = []
    for sql in statements:
        if "FROM prediction" in sql and "trial_id = " in sql and not sql.lstrip().upper().startswith("EXPLAIN"):
            plan = " | ".join(str(row[3]) for row in conn.execute("EXPLAIN QUERY PLAN " + sql))
            out.append((sql, plan))
    return out


def test_the_segment_counts_of_one_trial_read_its_rows_by_the_primary_key(conn, world):
    world.cell("AAPL", 3, live=SIGNALS)
    (trial_id,) = conn.execute("SELECT trial_id FROM trial").fetchone()
    _real_planner_stats(conn)
    statements: list[str] = []
    conn.set_trace_callback(statements.append)

    assert sim_engine.available_segments(conn, trial_id)["live"] == len(SIGNALS)
    systematic.p_up_segments(conn, trial_id)

    conn.set_trace_callback(None)
    plans = _per_trial_plans(conn, statements)
    assert len(plans) == 2
    for sql, plan in plans:
        assert "sqlite_autoindex_prediction_1" in plan and "idx_pred_split" not in plan, (sql, plan)


def test_a_cycle_that_creates_rules_never_walks_a_whole_sample(conn, world):
    world.cell("AAPL", 3, live=SIGNALS)
    world.cell("^GSPC", 3, live=SIGNALS)
    sid = store.create_strategy(conn, "Pilote", "CTO", 100_000, "2026-01-05")
    autopilot.configure(conn, sid, {})
    _real_planner_stats(conn)
    statements: list[str] = []
    conn.set_trace_callback(statements.append)

    report = autopilot.run(conn, sid, dt.date(2026, 1, 16))

    conn.set_trace_callback(None)
    assert len(report["created"]) == 2
    plans = _per_trial_plans(conn, statements)
    assert any("COUNT(*)" in sql for sql, _ in plans)                 # le décompte des segments à la création de chaque règle
    for sql, plan in plans:
        assert "idx_pred_split" not in plan and "SCAN prediction" not in plan, (sql, plan)
