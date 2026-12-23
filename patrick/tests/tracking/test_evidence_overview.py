"""Lot J (QT20, QT21, QT23) : lectures d'ensemble des preuves."""
from __future__ import annotations

import json

import pytest
from analysis_support import seed_run

from patrick.tracking import evidence_overview as E


@pytest.fixture
def world(tmp_path, monkeypatch):
    conn, info = seed_run(tmp_path, monkeypatch)
    target, trial = conn.execute("SELECT r.target, t.trial_id FROM run r JOIN trial t USING (run_id) WHERE r.run_id = ? AND EXISTS "
                                 "(SELECT 1 FROM prediction p WHERE p.trial_id = t.trial_id AND p.split = 'live')", (info["run_id"],)).fetchone()
    conn.execute("INSERT OR REPLACE INTO champion (target, horizon, run_id, trial_id, promoted_at, reason) VALUES (?, 1, ?, ?, '2024-01-01', 'x')",
                 (target, info["run_id"], trial))
    conn.commit()
    yield conn, target, trial
    conn.close()


def _duel(conn, day, p, winner="champion", delong=True):
    test = {"p_value": p, "auc_challenger": 0.6, "auc_champion": 0.5, "n": 300, "z": 1.0} if delong else None
    cols = {c[1]: c for c in conn.execute("PRAGMA table_info(model_archive)")}
    row = {"role": "rejected_challenger", "target": "^A", "horizon": 1, "decided_at": day, "duel_json": json.dumps({"winner": winner, "delong": test})}
    for name, c in cols.items():
        if c[3] and c[4] is None and not c[5] and name not in row:
            row[name] = 1 if "INT" in c[2].upper() else "x"
    conn.execute(f"INSERT INTO model_archive ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))


def test_backfilled_bars_never_count_as_live(world):
    conn, *_ = world
    conn.execute("UPDATE prediction SET y_true = 1 WHERE split = 'live'")
    conn.execute("UPDATE run SET config_json = json_set(config_json, '$.validation.method_version', 1)")
    assert E.live_shift(conn) == []                              # méthode 1 : le contrôle final écartait les jours plats, pas le réel
    conn.execute("UPDATE run SET config_json = json_set(config_json, '$.validation.method_version', 2)")
    row = E.live_shift(conn)[0]
    assert row["n"] == 3 and row["measurable"] is False and row["shift"] is None and row["live"] is not None
    conn.execute("UPDATE prediction SET live_backfill = 1 WHERE split = 'live'")
    assert E.live_shift(conn) == []


def test_duels_are_read_in_order_and_the_untested_ones_are_counted_apart(world):
    conn, *_ = world
    _duel(conn, "2026-12-02", 1e-9, "challenger")
    _duel(conn, "2026-12-01", 0.9)
    _duel(conn, "2026-12-03", None, delong=False)
    out = E.duel_stream(conn)
    assert (out["n_tested"], out["n_untested"], out["n_discoveries"], out["n_won_and_discovered"]) == (2, 1, 1, 1)
    assert out["duels"][0]["decided_at"] == "2026-12-02" and out["duels"][0]["p_value"] == pytest.approx(5e-10)


def test_the_fragment_renders(world):
    from fastapi.testclient import TestClient

    from patrick.webapp.app import app
    r = TestClient(app).get("/fragments/stat-evidence")
    assert r.status_code == 200 and "ev-duels" in r.text and "ev_" not in r.text
