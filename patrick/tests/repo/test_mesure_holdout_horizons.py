"""`scripts/mesure_holdout_horizons.py` (ADR 0045, 0046) : blocs du holdout, holdouts à une seule direction, fenêtres et accord à l'horizon
long, duels classés par taille du holdout, sur une base de test construite par `tracking/db.py` (migrations comprises)."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from patrick.tracking import db, relaunch_stats

SCRIPT_PATH = Path(__file__).resolve().parents[2] / "scripts" / "mesure_holdout_horizons.py"
UP, DOWN = 3, 0


@pytest.fixture
def script(monkeypatch):
    spec = importlib.util.spec_from_file_location("mesure_holdout_horizons", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    # Les runs de ce fichier n'ont ni vraie configuration ni table : le filtre garde tout, sauf « run_suspect ».
    monkeypatch.setattr(module.study_filter, "select_runs", lambda conn, ids: module.study_filter.StudyRuns(
        kept=set(ids) - {"run_suspect"}, suspect={r: "motif test" for r in ids if r == "run_suspect"}))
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
    # Le duel de fin de run : lecture du holdout par le challenger (registre, migration 0038), puis son issue.
    db.record_holdout_access(conn, "^GSPC", horizon, "champion_duel_challenger", run_id=run_id, n_rows=len(holdout))
    relaunch_stats.record_duel(conn, job_id=None, run_id=run_id, target="^GSPC", horizon=horizon,
                               decision={"decision": "challenger_wins", "criterion": "AUC_dir+Brier_up",
                                         "challenger_score": 0.6, "champion_score": 0.5})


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
    assert script.main(db_path, 252, n_sims=50) == 0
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
    # Duels : 300 lignes à h10 = 30 blocs (au-dessus du seuil), 70 lignes à h252 = 0,28 bloc (sous le seuil).
    assert "   10 | 0/1/0 | 0/0/0 | 0" in out
    assert "   252 | 1/0/0 | 0/0/0 | 0" in out
    assert "5. Écart d'AUC à talent égal" in out and "   10 lignes : challenger devant" in out


def test_equal_talent_gap_shrinks_with_the_number_of_independent_rows(script, capsys):
    script.equal_talent_gaps(rows=(10, 300), n_sims=300)
    lines = {int(line.split()[0]): line for line in capsys.readouterr().out.splitlines() if " lignes : " in line}
    median = {n: float(line.split("écart gagnant médian ")[1].split(",")[0]) for n, line in lines.items()}
    assert median[10] > 0.1 and median[300] < 0.05


def test_report_reads_the_database_without_writing(script, db_path):
    before = Path(db_path).read_bytes()
    script.main(db_path, 252, n_sims=50)
    assert Path(db_path).read_bytes() == before


def test_a_run_excluded_by_the_alignment_filter_is_counted_but_not_measured(script, db_path, capsys):
    conn = db.connect(db_path)
    _run(conn, "run_suspect", 10, [[UP] * 400], [UP] * 40)
    conn.close()
    script.main(db_path, 252, n_sims=50)
    out = capsys.readouterr().out
    assert "2 run(s) gardé(s) sur 3, 1 suspect(s)" in out and "suspect, 1 run(s) : motif test" in out
    assert "   10 | 1 | 1 | 300/300/300 | 30.00 | 0 % | 0 % | 80.0 | 0 %" in out
