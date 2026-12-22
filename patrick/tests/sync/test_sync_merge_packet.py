"""Rangement d'un lot d'un autre PC dans la base d'ici (`sync_merge.merge_packet`) : mêmes chiffres run par run, rien en double, reprise
après une coupure, champions. Bases légères sous `tmp_path`, jamais la vraie."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from test_sync_merge import _dethrone, _q
from test_sync_packets import _base, _exec, _finish, _rows

from patrick.sync import merge as sync_merge
from patrick.sync import packets
from patrick.tracking import db as trackdb
from patrick.tracking import journal

RECEIPT = {"pc": "pc1", "number": 1, "sha256": "x", "created_at": "2026-12-13T00:00:00+00:00"}
# Tout ce qui dépend d'un run, sans les numéros propres à chaque base.
DETAIL = {
    "essais": "SELECT t.run_id, t.algo, t.is_best, t.n_features FROM trial t",
    "predictions": "SELECT t.run_id, t.algo, p.ts, p.split, p.y_pred FROM trial t JOIN prediction p USING (trial_id)",
    "folds": "SELECT t.run_id, t.algo, f.metric, f.value FROM trial t JOIN fold_metric f USING (trial_id)",
    "holdout": "SELECT t.run_id, t.algo, d.metric, d.value FROM trial t JOIN holdout_diagnostic d USING (trial_id)",
    "baseline": "SELECT run_id, baseline, metric, value FROM baseline_metric",
    "duree": "SELECT run_id, phase, started_at, finished_at FROM run_phase_timing",
    "registre": "SELECT recorded_at, target, horizon, source, run_id, n_trials, detail FROM trial_registry",
    "holdout_vu": "SELECT accessed_at, target, horizon, purpose, run_id FROM holdout_access",
    "jobs": "SELECT job_id, status, result_json FROM job",
    "runs": "SELECT run_id, status, error, job_id, snapshot_id, config_json FROM run",
    "defauts": "SELECT snapshot_id, series, reason FROM data_quality_issue",
    "champions": "SELECT target, horizon, run_id, promoted_at, reason FROM champion",
}


def _detail(path: Path) -> dict[str, list]:
    return {name: sorted(_q(path, sql), key=repr) for name, sql in DETAIL.items()}


def _champion(path: Path, run_id: str, at: str, *, target: str = "CELLULE", horizon: int = 5) -> None:
    trial = _q(path, "SELECT trial_id FROM trial WHERE run_id = ? AND is_best = 1", run_id)[0][0]
    _exec(path, "INSERT OR REPLACE INTO champion (target, horizon, run_id, trial_id, promoted_at, reason, holdout_f1_dir) "
                "VALUES (?, ?, ?, ?, ?, 'duel', 0.4)", target, horizon, run_id, trial, at)


def _lot(path: Path, shared: packets.Shared | None = None) -> tuple[Path, dict]:
    """Le lot que `path` enverrait : sa base et son `.json`."""
    work = path.with_name(f"lot_{path.stem}.db")
    work.unlink(missing_ok=True)
    packet = packets.build(str(path), work, shared or packets.Shared(), models_roots=[], store_root=str(path.with_name("store")))
    return work, packet.meta


def _receive(dst: Path, work: Path, meta: dict, number: int = 1, **kw) -> dict:
    return sync_merge.merge_packet(str(dst), str(work), **{"receipt": {**RECEIPT, "number": number}, "champions": meta["champions"],
                                                           "artifacts": {}, **kw})


@pytest.fixture(autouse=True)
def _no_pause(monkeypatch):
    monkeypatch.setattr(sync_merge, "PAUSE_S", 0)


@pytest.fixture
def sender(tmp_path):
    path = _base(tmp_path, [f"r{i}" for i in range(7)], name="pc1.db", snapshot="snap_pc1")
    _exec(path, "INSERT INTO run_phase_timing (run_id, phase, started_at, finished_at) VALUES ('r3', 'scan', '2026-12-01', '2026-12-02')")
    _exec(path, "INSERT INTO holdout_access (target, horizon, purpose, run_id) VALUES ('T_r3', 5, 'final_eval', 'r3')")
    _exec(path, "INSERT INTO data_quality_issue (snapshot_id, series, reason, detail) VALUES ('snap_pc1', 'X', 'trou', 'd')")
    _predict(path, "r3")
    return path


def _predict(path: Path, run_id: str) -> None:
    """Deux signaux de plus dans le journal de prédictions (la chaîne d'empreintes du PC)."""
    conn = trackdb.connect(str(path))
    trial = conn.execute("SELECT trial_id FROM trial WHERE run_id = ? AND is_best = 1", (run_id,)).fetchone()[0]
    journal.record_signals(conn, trial, ["2026-12-10", "2026-12-11"], [1.0, -1.0], [0.6, 0.4])
    conn.close()


def test_a_packet_gives_the_same_numbers_run_by_run(sender, tmp_path):
    """Les numéros d'essai des deux PC se chevauchent : 7 runs en deux transactions, puis rien ne manque ni ne se mélange."""
    here = _base(tmp_path, ["ici"], name="pc2.db", snapshot="snap_pc2")
    mine = _detail(here)
    out = _receive(here, *_lot(sender))
    assert out["new_run_ids"] == [f"r{i}" for i in range(7)]
    theirs, got = _detail(sender), _detail(here)
    for name in DETAIL:
        assert got[name] == sorted(mine[name] + theirs[name], key=repr), name
    assert out["added"]["prediction"] == 42 and _q(here, "PRAGMA foreign_key_check") == []
    assert _q(here, "SELECT pc, number, sha256, runs, champions FROM sync_received") == [("pc1", 1, "x", 7, 0)]


def test_the_prediction_journals_of_both_pcs_stay_verifiable(sender, tmp_path):
    """Chaque PC garde sa chaîne d'empreintes ; celle de l'autre arrive marquée, sinon la prochaine prédiction d'ici s'y accrocherait."""
    here = _base(tmp_path, ["ici"], name="pc2.db", snapshot="snap_pc2")
    _predict(here, "ici")
    _receive(here, *_lot(sender))
    conn = trackdb.connect(str(here))
    trial = conn.execute("SELECT trial_id FROM trial WHERE run_id = 'ici' AND is_best = 1").fetchone()[0]
    journal.record_signals(conn, trial, ["2026-12-12"], [1.0], [0.7])
    state = journal.verify(conn)
    conn.close()
    assert (state["ok"], state["n"], state["n_imported"]) == (True, 3, 2), state


def test_the_same_content_twice_changes_nothing(sender, tmp_path):
    here = _base(tmp_path, ["ici"], name="pc2.db", snapshot="snap_pc2")
    work, meta = _lot(sender)
    _receive(here, work, meta)
    before = _detail(here)
    again = _receive(here, work, meta, number=2)
    assert again["new_run_ids"] == [] and {k: n for k, n in again["added"].items() if n} == {}
    assert _detail(here) == before


def test_a_packet_cut_anywhere_resumes_without_loss_or_duplicate(sender, tmp_path, monkeypatch):
    """Coupure juste avant chaque écriture, l'une après l'autre : la reprise donne la même base qu'un passage sans coupure."""
    monkeypatch.setattr(sync_merge, "REGISTER_ROWS_PER_TRANSACTION", 3)
    _champion(sender, "r1", "2026-12-01 00:00:00")
    work, meta = _lot(sender)
    whole = _base(tmp_path, ["ici"], name="entier.db", snapshot="snap_pc2")
    steps = []
    real = sync_merge._write
    monkeypatch.setattr(sync_merge, "_write", lambda conn: steps.append(1) or real(conn))
    _receive(whole, work, meta)
    assert len(steps) >= 7                                   # contexte, 2 paquets de runs, registres, champions et reçu
    expected = _detail(whole)
    for cut in range(len(steps)):
        here = _base(tmp_path, ["ici"], name=f"coupe{cut}.db", snapshot="snap_pc2")
        left = iter(range(cut))

        def write(conn, left=left):
            if next(left, None) is None:
                raise KeyboardInterrupt("coupure")
            return real(conn)

        monkeypatch.setattr(sync_merge, "_write", write)
        with pytest.raises(KeyboardInterrupt):
            _receive(here, work, meta)
        assert _q(here, "SELECT COUNT(*) FROM sync_received") == [(0,)]
        halves = _q(here, "SELECT run_id FROM run r WHERE (SELECT COUNT(*) FROM trial t WHERE t.run_id = r.run_id) <> 2")
        assert halves == [], cut                             # un run est entier ou absent
        monkeypatch.setattr(sync_merge, "_write", real)
        _receive(here, work, meta)
        got = _detail(here)
        assert {k: v for k, v in got.items() if k != "runs"} == {k: v for k, v in expected.items() if k != "runs"}, cut
        assert len(got["runs"]) == len(expected["runs"])


@pytest.mark.parametrize("table", ["trial", "prediction", "run_phase_timing"])
def test_a_run_cut_in_the_middle_leaves_nothing(sender, tmp_path, monkeypatch, table):
    """Coupure au milieu du second paquet de runs : le premier reste, rien du second."""
    here = _base(tmp_path, ["ici"], name="pc2.db", snapshot="snap_pc2")
    work, meta = _lot(sender)
    real, seen = sync_merge._insert, []

    def insert(conn, name, **kw):
        seen.append(name)
        if seen.count(table) == 2:
            raise KeyboardInterrupt("coupure")
        return real(conn, name, **kw)

    monkeypatch.setattr(sync_merge, "_insert", insert)
    with pytest.raises(KeyboardInterrupt):
        _receive(here, work, meta)
    assert _q(here, "SELECT COUNT(*) FROM run") == [(1 + sync_merge.RUNS_PER_TRANSACTION,)]
    assert _q(here, "SELECT COUNT(*) FROM trial") == [(2 * (1 + sync_merge.RUNS_PER_TRANSACTION),)]
    monkeypatch.setattr(sync_merge, "_insert", real)
    assert len(_receive(here, work, meta)["new_run_ids"]) == 2
    assert _q(here, "SELECT COUNT(*) FROM prediction") == [(48,)]


def test_a_big_run_is_written_alone(sender, tmp_path, monkeypatch):
    """Chaque run d'ici a 6 prédictions, r3 en a 60 : il ne retient pas la base avec d'autres."""
    trial = _q(sender, "SELECT trial_id FROM trial WHERE run_id = 'r3' AND is_best = 1")[0][0]
    conn = trackdb.connect(str(sender))
    with conn:
        conn.executemany("INSERT INTO prediction (trial_id, ts, split, y_pred) VALUES (?, ?, 'test', 0)", [(trial, f"2025-{i:03d}") for i in range(54)])
    conn.close()
    monkeypatch.setattr(sync_merge, "PREDICTIONS_PER_TRANSACTION", 12)
    here = _base(tmp_path, ["ici"], name="pc2.db", snapshot="snap_pc2")
    real, batches = sync_merge._insert_runs, []

    def insert(conn, added, **kw):
        batches.append([r for (r,) in conn.execute("SELECT run_id FROM temp._new_runs ORDER BY 1")])
        return real(conn, added, **kw)

    monkeypatch.setattr(sync_merge, "_insert_runs", insert)
    _receive(here, *_lot(sender))
    assert batches == [["r0", "r1"], ["r2"], ["r3"], ["r4", "r5"], ["r6"]]
    assert _detail(here)["predictions"] == sorted(_detail(sender)["predictions"] + [p for p in _detail(here)["predictions"] if p[0] == "ici"], key=repr)


def test_trials_created_here_between_two_writes_keep_their_numbers(sender, tmp_path, monkeypatch):
    """Un entraînement tourne pendant la réception : il crée des essais entre deux transactions du lot."""
    here = _base(tmp_path, ["ici"], name="pc2.db", snapshot="snap_pc2")
    real = sync_merge._write
    made: list[int] = []

    def write(conn):
        other = trackdb.connect(str(here))
        with other:
            made.append(other.execute("INSERT INTO trial (run_id, regime, algo, sampler, n_features, selector, params_json, is_best) "
                                      "VALUES ('ici', 'all', 'direct', 'tpe', 1, 'shap', '{}', 0)").lastrowid)
        other.close()
        return real(conn)

    monkeypatch.setattr(sync_merge, "_write", write)
    _receive(here, *_lot(sender))
    assert len(made) > 3
    assert [t for (t,) in _q(here, "SELECT trial_id FROM trial WHERE algo = 'direct' ORDER BY 1")] == made
    theirs = "SELECT t.run_id, t.algo, p.ts, p.y_pred FROM trial t JOIN prediction p USING (trial_id) WHERE t.run_id LIKE 'r%' ORDER BY 1, 2, 3"
    assert _q(here, theirs) == _q(sender, theirs)


def test_a_run_never_shows_the_path_of_the_other_pc(sender, tmp_path):
    here = _base(tmp_path, ["ici"], name="pc2.db", snapshot="snap_pc2")
    work, meta = _lot(sender)
    best = _q(work, "SELECT trial_id FROM trial WHERE run_id = 'r0' AND is_best = 1")[0][0]
    _receive(here, work, meta, artifacts={best: "D:/ici/modele.joblib"})
    paths = _q(here, "SELECT run_id, artifact_path FROM trial WHERE run_id LIKE 'r%' AND artifact_path IS NOT NULL")
    assert paths == [("r0", "D:/ici/modele.joblib")]


# --------------------------------------------------------------------------
# Champions
# --------------------------------------------------------------------------

def _in_title(path: Path) -> list[tuple]:
    """Le champion de la cellule, et si son essai est bien le meilleur essai de son run."""
    return _q(path, "SELECT c.run_id, c.promoted_at, t.run_id = c.run_id AND t.is_best FROM champion c LEFT JOIN trial t USING (trial_id)")


@pytest.mark.parametrize(("ours", "winner"), [("2026-11-30 00:00:00", "r1"), ("2026-12-02 00:00:00", "ici"), ("2026-12-01 00:00:00", "ici")])
def test_the_most_recent_champion_wins(sender, tmp_path, ours, winner):
    here = _base(tmp_path, ["ici"], name="pc2.db", snapshot="snap_pc2")
    _champion(here, "ici", ours)
    _champion(sender, "r1", "2026-12-01 00:00:00")
    out = _receive(here, *_lot(sender))
    assert _in_title(here) == [(winner, "2026-12-01 00:00:00" if winner == "r1" else ours, 1)]
    assert [c["run_id"] for c in out["replaced"]] == (["ici"] if winner == "r1" else [])
    assert _rows(here, "sync_champion_pending") == []


def test_the_champion_of_a_run_already_here_is_applied(sender, tmp_path):
    here = _base(tmp_path, ["ici"], name="pc2.db", snapshot="snap_pc2")
    work, meta = _lot(sender)
    _receive(here, work, meta)
    shared = packets.Shared()
    shared.add(meta)
    _champion(sender, "r4", "2026-12-05 00:00:00")
    work, meta = _lot(sender, shared)
    assert meta["runs"] == [] and _receive(here, work, meta, number=2)["champions"] == 1
    assert _in_title(here) == [("r4", "2026-12-05 00:00:00", 1)]


def test_a_champion_without_its_run_waits_for_it(sender, tmp_path):
    """Le run n'est que dans la publication complète, pas encore fusionnée ici : le champion n'est annoncé qu'une fois, il ne doit pas se perdre."""
    here = _base(tmp_path, ["ici"], name="pc2.db", snapshot="snap_pc2")
    _champion(here, "ici", "2026-11-01 00:00:00")
    shared = packets.Shared(runs={f"r{i}" for i in range(7)}, jobs={f"job_r{i}" for i in range(7)})
    _champion(sender, "r2", "2026-12-05 00:00:00")
    work, meta = _lot(sender, shared)
    out = _receive(here, work, meta)
    assert (out["champions"], _in_title(here)) == (0, [("ici", "2026-11-01 00:00:00", 1)])
    assert sync_merge.apply_pending_champions(str(here)) == ([], 0)

    _champion(sender, "r1", "2026-12-01 00:00:00")           # la publication complète montre un état plus ancien de la cellule
    sync_merge.merge_databases(str(here), str(sender))
    assert _in_title(here)[0][0] == "ici"                    # leurs modèles ne sont pas encore copiés : ils attendent tous les deux
    _exec(here, "UPDATE trial SET artifact_path = NULL")     # plus rien à attendre
    replaced, applied = sync_merge.apply_pending_champions(str(here))
    assert (applied, [c["run_id"] for c in replaced]) == (2, ["ici", "r1"])
    assert _in_title(here) == [("r2", "2026-12-05 00:00:00", 1)] and _rows(here, "sync_champion_pending") == []


def test_a_waiting_champion_is_dropped_once_ours_is_newer(sender, tmp_path):
    here = _base(tmp_path, ["ici"], name="pc2.db", snapshot="snap_pc2")
    _exec(here, "INSERT INTO sync_champion_pending (target, horizon, run_id, promoted_at, reason) VALUES ('CELLULE', 5, 'loin', '2026-12-01', 'duel')")
    assert sync_merge.apply_pending_champions(str(here)) == ([], 0) and len(_rows(here, "sync_champion_pending")) == 1
    _champion(here, "ici", "2026-12-03 00:00:00")
    assert sync_merge.apply_pending_champions(str(here)) == ([], 0) and _rows(here, "sync_champion_pending") == []


def _dethroned_here(tmp_path: Path) -> Path:
    """Ce PC avait reçu r1, l'avait mis en titre, puis « ici » le lui a pris le 06/12 (r1 archivé et élagué)."""
    here = _base(tmp_path, ["ici", "r1", "r2"], name="pc2.db", snapshot="snap_pc2")
    _champion(here, "r1", "2026-11-01 00:00:00")
    _dethrone(here, "r1", "ici", "2026-12-06 00:00:00", target="CELLULE")
    return here


def test_a_champion_dethroned_here_does_not_come_back_with_a_packet(sender, tmp_path):
    """Là-bas, r1 a regagné un duel le 10/12 : `champions.promote` a rafraîchi sa date de promotion. Ici, il a perdu son titre et ses lignes."""
    here = _dethroned_here(tmp_path)
    _champion(sender, "r1", "2026-12-10 00:00:00")
    out = _receive(here, *_lot(sender))
    assert _in_title(here) == [("ici", "2026-12-06 00:00:00", 1)] and out["champions"] == 0
    assert "r1" not in out["new_run_ids"] and _q(here, "SELECT COUNT(*) FROM run WHERE run_id = 'r1'") == [(0,)]
    assert _rows(here, "sync_champion_pending") == []


def test_a_waiting_champion_dethroned_here_is_dropped(sender, tmp_path):
    """Annoncé avant que son run n'arrive, il attendait la publication complète : elle ne le rapporte plus, et l'attente s'arrête."""
    here = _dethroned_here(tmp_path)
    _exec(here, "INSERT INTO sync_champion_pending (target, horizon, run_id, promoted_at, reason) "
                "VALUES ('CELLULE', 5, 'r1', '2026-12-10 00:00:00', 'duel')")
    _champion(sender, "r1", "2026-12-10 00:00:00")
    sync_merge.merge_databases(str(here), str(sender))
    assert sync_merge.apply_pending_champions(str(here)) == ([], 0)
    assert _in_title(here) == [("ici", "2026-12-06 00:00:00", 1)] and _rows(here, "sync_champion_pending") == []
    assert _q(here, "SELECT COUNT(*) FROM run WHERE run_id = 'r1'") == [(0,)]


def test_an_unreadable_packet_naming_a_run_pruned_here_is_closed(tmp_path):
    """Le run élagué ici ne reviendra plus : un lot illisible qui le cite n'attend pas son retour pour toujours."""
    here = _dethroned_here(tmp_path)
    champion = {"target": "CELLULE", "horizon": 5, "run_id": "r1", "promoted_at": "2026-12-10 00:00:00", "reason": "duel",
                "holdout_f1_dir": 0.4}
    out = sync_merge.close_known_packet(str(here), receipt=RECEIPT, champions=[champion], runs=["r1", "r2"], jobs=["job_r2"], marks={})
    assert out is not None and out["champions"] == 0
    assert _in_title(here) == [("ici", "2026-12-06 00:00:00", 1)] and _rows(here, "sync_champion_pending") == []


def test_a_shadow_promoted_there_becomes_a_normal_run_here(sender, tmp_path):
    _finish(sender, ["r1"], status="failed", error=trackdb.SHADOW_ERROR)
    here = _base(tmp_path, ["ici"], name="pc2.db", snapshot="snap_pc2")
    work, meta = _lot(sender)
    _receive(here, work, meta)
    assert _q(here, "SELECT status, error FROM run WHERE run_id = 'r1'") == [("failed", trackdb.SHADOW_ERROR)]
    shared = packets.Shared()
    shared.add(meta)
    _finish(sender, ["r1"])
    _champion(sender, "r1", "2026-12-05 00:00:00")
    _receive(here, *_lot(sender, shared), number=2)
    assert _q(here, "SELECT status, error FROM run WHERE run_id = 'r1'") == [("done", None)]


def test_the_drift_reference_of_the_replaced_champion_is_removed(sender, tmp_path):
    """Elle décrit l'ancien modèle. Une nouvelle date pour le même run la garde."""
    here = _base(tmp_path, ["ici"], name="pc2.db", snapshot="snap_pc2")
    config = json.dumps({"objective": {"target_symbol": "CELLULE"}})
    _exec(sender, "UPDATE run SET config_json = ? WHERE run_id = 'r1'", config)
    for symbol in ("CELLULE", "AUTRE"):
        _exec(here, "INSERT INTO drift_feature_reference (symbol, horizon, feature, reference_json) VALUES (?, 5, 'f', '{}')", symbol)
    _champion(here, "ici", "2026-11-01 00:00:00")
    _champion(sender, "r1", "2026-12-01 00:00:00")
    work, meta = _lot(sender)
    _receive(here, work, meta)
    assert [r[0] for r in _rows(here, "drift_feature_reference")] == ["AUTRE"]

    _exec(here, "INSERT INTO drift_feature_reference (symbol, horizon, feature, reference_json) VALUES ('CELLULE', 5, 'f', '{}')")
    _receive(here, work, {"champions": [{**meta["champions"][0], "promoted_at": "2026-12-09 00:00:00"}]}, number=2)
    assert [r[0] for r in _rows(here, "drift_feature_reference")] == ["AUTRE", "CELLULE"]
    assert _in_title(here) == [("r1", "2026-12-09 00:00:00", 1)]


def test_an_orphan_row_is_refused_and_leaves_no_receipt(sender, tmp_path):
    here = _base(tmp_path, ["ici"], name="pc2.db", snapshot="snap_pc2")
    work, meta = _lot(sender)
    conn = sqlite3.connect(work)
    conn.execute("DELETE FROM snapshot")
    conn.commit()
    conn.close()
    with pytest.raises(sqlite3.IntegrityError):
        _receive(here, work, meta)
    assert _q(here, "SELECT COUNT(*) FROM run") == [(1,)] and _rows(here, "sync_received") == []
