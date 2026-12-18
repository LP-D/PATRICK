"""Cellules dont le champion en titre est un run écarté ici (élagué, ou champion détrôné), et runs élagués revenus par la fusion.

LECTURE SEULE (`mode=ro`) : sans risque pendant qu'un worker tourne. Voir `patrick.sync.merge.discarded_here` (18/12/2026).

    python scripts/champions_ecartes.py [chemin de patrick.db, par défaut celle de `paths.db_path()`]
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

from patrick.core import paths

DISCARDED = "SELECT run_id FROM model_archive WHERE pruned = 1 OR role = 'replaced_champion'"


def main(db_path: str) -> int:
    conn = sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True, timeout=30)
    try:
        cells = conn.execute(
            "SELECT c.target, c.horizon, c.run_id, c.trial_id, c.promoted_at, c.reason, "
            "(SELECT MAX(a.decided_at) FROM model_archive a WHERE a.run_id = c.run_id AND a.role = 'replaced_champion') "
            f"FROM champion c WHERE c.run_id IN ({DISCARDED}) ORDER BY c.target, c.horizon").fetchall()
        print(f"Cellules dont le champion est un run écarté ici : {len(cells)}")
        for target, horizon, run_id, trial_id, promoted_at, reason, dethroned in cells:
            print(f"  {target} h{horizon} : {run_id} (essai {trial_id}), en titre depuis {promoted_at} ({reason}), détrôné ici le {dethroned}")
        back = conn.execute(
            f"SELECT r.run_id, r.target, r.horizon, r.status FROM run r WHERE r.run_id IN ({DISCARDED}) "
            "AND r.run_id NOT IN (SELECT run_id FROM champion) ORDER BY r.target, r.horizon").fetchall()
        print(f"Runs élagués revenus par la fusion, hors titre : {len(back)}")
        for run_id, target, horizon, status in back:
            print(f"  {target} h{horizon} : {run_id} ({status})")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else paths.db_path()))
