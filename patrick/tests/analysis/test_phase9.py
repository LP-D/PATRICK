from __future__ import annotations

import numpy as np

from patrick.research.phase9 import classify_regime_daily


def test_regime_classification_gives_a_known_label_and_a_bounded_confidence():
    vix = np.array([10.0, 18.0, 30.0, 60.0])
    vix_pct = np.array([15.0, 45.0, 80.0, 98.0])
    ret = np.array([0.015, -0.01, -0.03, -0.12])
    vol = np.array([0.08, 0.16, 0.25, 0.42])

    labels, confidence = classify_regime_daily(vix, vix_pct, ret, vol)
    assert set(labels) <= {"CALM", "NORMAL", "STRESS", "CRASH"}
    assert confidence.shape == labels.shape
    assert confidence.min() >= 0.0 and confidence.max() <= 1.0


def test_phase9_tracking_api_remains_available_without_the_page(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "phase9.db"))
    from fastapi.testclient import TestClient

    from patrick.tracking import db as trackdb
    from patrick.webapp.app import app

    conn = trackdb.connect()
    trackdb.save_phase9_journal_entry(conn, "override", "operator", {"signal": "A"}, {"signal": "B"}, "manual override")
    trackdb.save_phase9_snapshot(conn, "baseline", {"state": "ready"})
    conn.close()

    client = TestClient(app)
    response = client.get("/phase9")
    assert response.status_code == 404

    journal = client.get("/api/phase9/journal").json()
    assert journal["entries"]

    created = client.post(
        "/api/phase9/journal",
        json={"action": "manual_review", "actor": "operator", "before": {"signal": "A"}, "after": {"signal": "C"}, "reason": "watchlist"},
    )
    assert created.status_code == 200
    assert created.json()["entry"]["action"] == "manual_review"
