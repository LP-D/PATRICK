"""Réparation des champions revenus par la synchronisation (`tracking/champion_repair.py`, `patrick champions repair-sync`) : l'héritier
reprend le titre, les runs élagués revenus repartent, les registres restent. Bases légères sous `tmp_path`, jamais la vraie."""
from __future__ import annotations

import json
import os
import sqlite3
from itertools import pairwise
from pathlib import Path

from typer.testing import CliRunner

from patrick.cli import app
from patrick.tracking import champion_repair, champions, journal
from patrick.tracking import db as trackdb
from patrick.tracking import jobs as jobs_db

CELL = ("CELL", 5)


def _run(conn: sqlite3.Connection, run_id: str, folder: Path, *, model: bool = True) -> int:
    """Un run terminé de la cellule, son meilleur essai, son modèle et une prédiction."""
    trackdb.upsert_snapshot(conn, "snap1", "hash1", None, None, None)
    trackdb.create_run(conn, run_id, target=CELL[0], horizon=CELL[1], snapshot_id="snap1",
                       config_json=json.dumps({"objective": {"target_symbol": CELL[0]}}), config_hash="h", git_sha="sha", seed=42)
    with conn:
        conn.execute("UPDATE run SET status = 'done' WHERE run_id = ?", (run_id,))
    trial = trackdb.create_trial(conn, run_id, "GLOBAL", "XGBoost", "SMOTE", 3, "shap")
    path = folder / f"{run_id}.joblib"
    if model:
        path.write_bytes(b"modele")
    trackdb.mark_best_trial(conn, trial, artifact_path=str(path))
    with conn:
        conn.execute("INSERT INTO prediction (trial_id, ts, split, y_pred) VALUES (?, '2026-12-01', 'live', 1.0)", (trial,))
    return trial


def _crown(conn: sqlite3.Connection, run_id: str) -> None:
    champions.promote(conn, *CELL, run_id, champions.best_trial(conn, run_id)["trial_id"], reason="won_duel")


def _duel(conn: sqlite3.Connection, loser: str, winner: str) -> None:
    """`winner` détrône `loser` ici, comme `champion_duel` : promu, `loser` archivé puis élagué."""
    _crown(conn, winner)
    champions.archive(conn, loser, role="replaced_champion", duel={"challenger": {"run_id": winner, "f1_dir": 0.61}, "winner": "challenger"})
    champions.prune_run(conn, loser)


def _comes_back(conn: sqlite3.Connection, run_id: str, folder: Path, *, in_title: bool = True) -> None:
    """La fusion d'avant la PR 167 : le run élagué semble nouveau, il revient, et avec lui son titre daté de là-bas."""
    trial = _run(conn, run_id, folder)
    if in_title:
        with conn:
            conn.execute("UPDATE champion SET run_id = ?, trial_id = ?, promoted_at = '2026-12-14 10:00:00', reason = 'won_duel' "
                         "WHERE target = ? AND horizon = ?", (run_id, trial, *CELL))


def _db(tmp_path: Path, chain: list[str], *, heir_model: bool = True) -> str:
    """`chain[0]` détrôné par `chain[1]`, lui-même par `chain[2]`... ; le dernier, encore là, a été écrasé par le retour de `chain[0]`."""
    db_path = str(tmp_path / "patrick.db")
    conn = trackdb.connect(db_path)
    for run_id in chain:
        _run(conn, run_id, tmp_path, model=heir_model or run_id != chain[-1])
    _crown(conn, chain[0])
    for loser, winner in pairwise(chain):
        _duel(conn, loser, winner)
    _comes_back(conn, chain[0], tmp_path)
    conn.close()
    return db_path


def _q(db_path: str, sql: str, *args) -> list[tuple]:
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute(sql, args).fetchall()
    finally:
        conn.close()


def _plan(db_path: str) -> dict:
    conn = sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True)       # la simulation se fait en lecture seule
    try:
        return champion_repair.plan(conn)
    finally:
        conn.close()


def _apply(db_path: str) -> dict:
    conn = trackdb.connect(db_path)
    try:
        return champion_repair.apply(conn)
    finally:
        conn.close()


def _state(db_path: str) -> dict:
    return {table: sorted(_q(db_path, f"SELECT * FROM {table}"), key=repr) for table in ("champion", "run", "trial", "prediction", "model_archive")}


def test_the_plan_finds_the_heir_and_writes_nothing(tmp_path):
    db_path = _db(tmp_path, ["zombie", "heritier"])
    before = _state(db_path)
    plan = _plan(db_path)
    assert [(c["zombie"], c["heir"], c["depth"]) for c in plan["cells"]] == [("zombie", "heritier", 0)]
    assert plan["kept"] == [] and plan["returned"] == []
    assert _state(db_path) == before


def test_the_heir_takes_the_title_back_and_the_zombie_leaves_again(tmp_path):
    db_path = _db(tmp_path, ["zombie", "heritier"])
    out = _apply(db_path)
    assert [c["heir"] for c in out["restored"]] == ["heritier"] and out["failed"] == []
    ((run_id, trial_id, reason, promoted_at, f1),) = _q(db_path, "SELECT run_id, trial_id, reason, promoted_at, holdout_f1_dir FROM champion")
    assert (run_id, reason, f1) == ("heritier", champion_repair.REASON, 0.61)
    assert promoted_at > "2026-12-14 10:00:00"                     # plus récent que le titre revenu : l'autre PC l'adoptera
    assert _q(db_path, "SELECT run_id FROM trial WHERE trial_id = ? AND is_best = 1", trial_id) == [("heritier",)]
    assert _q(db_path, "SELECT run_id FROM run WHERE run_id = 'zombie'") == []
    # Sa fiche d'archive est celle de sa vraie défaite : pas une seconde, qui compterait un remplacement de plus.
    assert _q(db_path, "SELECT role, pruned FROM model_archive WHERE run_id = 'zombie'") == [("replaced_champion", 1)]


def test_the_heir_is_found_beyond_successors_pruned_since(tmp_path):
    db_path = _db(tmp_path, ["zombie", "s1", "s2", "s3"])
    assert [(c["heir"], c["depth"]) for c in _plan(db_path)["cells"]] == [("s3", 2)]
    _apply(db_path)
    assert _q(db_path, "SELECT run_id FROM champion") == [("s3",)]


def test_a_heir_without_its_model_here_leaves_the_cell_untouched(tmp_path):
    db_path = _db(tmp_path, ["zombie", "heritier"], heir_model=False)
    plan = _plan(db_path)
    assert plan["cells"] == [] and "introuvable" in plan["kept"][0]["problem"]
    _apply(db_path)
    assert _q(db_path, "SELECT run_id FROM champion") == [("zombie",)]


def test_returned_runs_leave_again_but_the_registers_stay(tmp_path):
    db_path = _db(tmp_path, ["zombie", "heritier"])
    conn = trackdb.connect(db_path)
    _run(conn, "battu", tmp_path)
    champions.archive(conn, "battu", role="rejected_challenger")
    champions.prune_run(conn, "battu")
    _comes_back(conn, "battu", tmp_path, in_title=False)
    trial = champions.best_trial(conn, "battu")["trial_id"]
    journal.record_signals(conn, trial, ["2026-12-10", "2026-12-11"], [1.0, -1.0], [0.6, 0.4])
    with conn:
        conn.execute("INSERT INTO trial_registry (recorded_at, target, horizon, source, run_id, n_trials, detail) "
                     "VALUES ('2026-12-01 00:00:00', 'CELL', 5, 'scan', 'battu', 4, 'x')")
        conn.execute("INSERT INTO holdout_access (target, horizon, purpose, run_id) VALUES ('CELL', 5, 'final_eval', 'battu')")
        conn.execute("INSERT INTO run_placebo (run_id, variant, metric, value) VALUES ('battu', 'lag_5', 'AUC', 0.5)")
    conn.close()
    registers = {t: _q(db_path, f"SELECT * FROM {t}") for t in ("prediction_journal", "trial_registry", "holdout_access")}

    assert _plan(db_path)["returned"] == ["battu"]
    out = _apply(db_path)

    assert out["pruned"] == ["battu"] and out["failed"] == []
    assert {r for (r,) in _q(db_path, "SELECT run_id FROM run")} == {"heritier"}
    assert {t: _q(db_path, f"SELECT * FROM {t}") for t in registers} == registers
    assert len(registers["prediction_journal"]) == 2
    # Ce que `prune_run` ne supprime pas lui-même part en cascade : une ligne orpheline ferait échouer toute fusion complète suivante.
    assert _q(db_path, "SELECT * FROM run_placebo") == [] and _q(db_path, "PRAGMA foreign_key_check") == []


def test_a_second_repair_changes_nothing(tmp_path):
    db_path = _db(tmp_path, ["zombie", "s1", "heritier"])
    _apply(db_path)
    after = _state(db_path)
    plan = _plan(db_path)
    assert plan == {"cells": [], "kept": [], "returned": []}
    assert _apply(db_path) == {"restored": [], "pruned": [], "failed": []} and _state(db_path) == after


def test_the_command_simulates_by_default(tmp_path, monkeypatch):
    db_path = _db(tmp_path, ["zombie", "heritier"])
    monkeypatch.setenv("PATRICK_DB_PATH", db_path)
    before = _state(db_path)
    result = CliRunner().invoke(app, ["champions", "repair-sync"])
    assert result.exit_code == 0, result.output
    assert "zombie -> heritier" in result.output and "Rien n'a été modifié" in result.output
    assert _state(db_path) == before


def test_the_command_applies_and_keeps_the_former_champions_aside(tmp_path, monkeypatch):
    db_path = _db(tmp_path, ["zombie", "heritier"])
    monkeypatch.setenv("PATRICK_DB_PATH", db_path)
    monkeypatch.setenv("PATRICK_SETTINGS_PATH", str(tmp_path / "settings.json"))
    result = CliRunner().invoke(app, ["champions", "repair-sync", "--apply"])
    assert result.exit_code == 0, result.output
    assert "1 titre(s) rendu(s)" in result.output
    assert _q(db_path, "SELECT run_id FROM champion") == [("heritier",)]
    (undo,) = (tmp_path / "sync_undo").glob("champion-avant-reparation-*.json")
    assert [c["run_id"] for c in json.loads(undo.read_text(encoding="utf-8"))] == ["zombie"]


def test_the_command_refuses_to_apply_while_a_worker_is_alive(tmp_path, monkeypatch):
    db_path = _db(tmp_path, ["zombie", "heritier"])
    monkeypatch.setenv("PATRICK_DB_PATH", db_path)
    conn = trackdb.connect(db_path)
    jobs_db.write_heartbeat(conn, pid=os.getpid())
    conn.close()
    before = _state(db_path)
    result = CliRunner().invoke(app, ["champions", "repair-sync", "--apply"])
    assert result.exit_code == 1 and "refusée" in result.output
    assert _state(db_path) == before
