"""Des modèles déjà calculés après la dernière clôture de leur marché (`live_computed`, ADR 0050), pour les tests des passes de prédictions."""
from __future__ import annotations

from patrick.tracking import db as trackdb
from patrick.tracking import live_computed


def mark_up_to_date(db_path: str, *run_ids: str) -> None:
    conn = trackdb.connect(db_path)
    trackdb.upsert_snapshot(conn, "s", "h", 0, 0, None)
    for run_id in run_ids:
        trackdb.create_run(conn, run_id, target="AAA", horizon=1, snapshot_id="s", config_json="{}", config_hash="h", git_sha="g", seed=1)
        live_computed.record(conn, run_id, "9999-12-31")
    conn.close()
