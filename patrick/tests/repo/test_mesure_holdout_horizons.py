"""`scripts/mesure_holdout_horizons.py` (ADR 0045) : blocs du holdout, holdouts à une seule direction, fenêtres et accord à l'horizon long,
sur une base de test construite par `tracking/db.py` (migrations comprises)."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from patrick.tracking import db

SCRIPT_PATH = Path(__file__).resolve().parents[2] / "scripts" / "mesure_holdout_horizons.py"
UP, DOWN = 3, 0


@pytest.fixture
def script():
    spec = importlib.util.spec_from_file_location("mesure_holdout_horizons", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _dates(start: int, n: int) -> list[str]:
    return [f"d{start + i:06d}" for i in range(n)]


def _run(conn, run_id: str, horizon: int, folds: list[list[int]], holdout: list[int]) -> None:
    db.create_run(conn, run_id, "^GSPC", horizon, "snap_1", json.dumps({"name": run_id}), "cfghash", "sha123", 42)
    db.finish_run(conn, run_id, status="done", n_trials=1)
    trial_id = db.create_trial(conn, run_id, "GLOBAL", "lgbm", "none", 5, "mi")
    db.mark_best_trial(conn, trial_id)
    start = 0
    for k, labels in enumerate(folds):
        db.add_predictions(conn, trial_id, k, "test", _dates(start, len(labels)), labels, labels)
        start += len(labels)
    db.add_predictions(conn, trial_id, 0, "holdout", _dates(start, len(holdout)), holdout, holdout)


@pytest.fixture
def db_path(tmp_path) -> str:
    path = str(tmp_path / "patrick.db")
    conn = db.connect(path)
    db.upsert_snapshot(conn, "snap_1", "hash_1", 10, 5, "api")
    _run(conn, "run_h10", 10, [[UP, DOWN] * 200, [DOWN, UP] * 200], [UP, DOWN] * 150)
    # h252 : premier pli 300 hausses puis 300 baisses, second pli 600 hausses, holdout de 70 hausses.
    _run(conn, "run_h252", 252, [[UP] * 300 + [DOWN] * 300, [UP] * 600], [UP] * 70)
    conn.close()
    return path


def test_report_counts_blocks_one_direction_windows_and_agreement(script, db_path, capsys):
    assert script.main(db_path, 252) == 0
    out = capsys.readouterr().out
    # h10 : 300 lignes / 10 = 30 blocs, deux directions, au-dessus du seuil.
    assert "   10 | 1 | 1 | 300/300/300 | 30.00 | 0 % | 0 % | 80.0 | 0 %" in out
    # h252 : 70 lignes = 0,28 bloc, une seule direction, sous le seuil ; 1 200 lignes de plis = 4,8 blocs, un pli sur deux à une direction.
    assert "   252 | 1 | 1 | 70/70/70 | 0.28 | 100 % | 100 % | 4.8 | 50 %" in out
    # Fenêtres de 63 lignes, un départ sur 5 : 96 sur 108 à une direction dans le premier pli, 108 sur 108 dans le second.
    assert "fenêtre de 63 lignes (0.25 bloc) : 94 % à une seule direction (1 cibles)" in out
    assert "fenêtre de 756 lignes" not in out           # aucun pli assez long
    assert "dernière étiquette du dernier pli = étiquette du holdout : 100 % des lignes en moyenne (1 cibles)" in out
    assert "règles de fonds sur un modèle h252 : 0 sur 0 (actives : 0)" in out
    assert "dm_result : 0 lignes, 0 avec une p-value" in out


def test_report_reads_the_database_without_writing(script, db_path):
    before = Path(db_path).read_bytes()
    script.main(db_path, 252)
    assert Path(db_path).read_bytes() == before
