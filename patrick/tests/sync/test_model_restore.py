"""Restauration depuis le partage des modèles qui manquent ici (`sync.model_restore`, `patrick champions restore-models`). Deux PC simulés
sous `tmp_path` : pc2 a reçu un lot parti sans aucun modèle, la publication complète de pc1 les contient."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from test_sync_merge import _q
from test_sync_merge_packet import _champion, _in_title
from test_sync_packets import (  # noqa: F401 -- `pc1`, `pc2`, `share` : fixtures
    PC,
    _exec,
    _rows,
    pc1,
    pc2,
    share,
)
from typer.testing import CliRunner

from patrick.sync import core as sync
from patrick.sync import merge as sync_merge
from patrick.sync import model_restore, reception
from patrick.tracking import db as trackdb

META = {"algo": "lgbm", "N": 10, "sampler": "tpe", "regime": "all", "horizon": 5}        # l'essai gagnant de `test_sync_merge._seed`


@pytest.fixture(autouse=True)
def _no_pause(monkeypatch):
    monkeypatch.setattr(sync_merge, "PAUSE_S", 0)


def _kw(pc: PC) -> dict:
    return {"store_root": str(pc.dir / "store"), "models_dir": str(pc.dir / "models"), "backup_dir": str(pc.dir / "backups")}


def _model(pc: PC, run_id: str, **meta) -> None:
    path = pc.dir / "entrainements" / f"{run_id}.joblib"
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(f"modele de {run_id}".encode())
    path.with_name(f"{run_id}_meta.json").write_text(json.dumps({**META, **meta}), encoding="utf-8")
    _exec(pc.db, "UPDATE trial SET artifact_path = CASE is_best WHEN 1 THEN ? END WHERE run_id = ?", str(path), run_id)


@pytest.fixture
def lost(pc1, pc2, share):  # noqa: F811
    """« a » et « b » sont champions ici et leurs modèles ne sont jamais arrivés ; le partage les a."""
    pc1.seed(["a", "b"])
    for run_id, cell in (("a", "CELLULE"), ("b", "AUTRE")):
        _exec(pc1.db, "UPDATE trial SET artifact_path = CASE is_best WHEN 1 THEN ? END WHERE run_id = ?", f"runs/{run_id}.joblib", run_id)
        _champion(pc1.db, run_id, "2026-12-05 00:00:00", target=cell)
    pc1.train().auto(share)                                  # un lot parti d'une copie de PATRICK qui ne voit pas les entraînements
    pc2.seed(["c"]).use()
    reception.receive(str(share), str(pc2.db), {"actions": [], "skipped": []}, **_kw(pc2))
    for run_id in ("a", "b"):
        _model(pc1, run_id)
    _exec(pc1.db, "UPDATE job SET status = 'done'")
    pc1.auto(share)                                          # la publication complète, faite depuis la bonne copie
    pc2.use()
    return pc2


def _path(pc: PC, run_id: str) -> Path:
    return Path(_q(pc.db, "SELECT artifact_path FROM trial WHERE run_id = ? AND is_best = 1", run_id)[0][0])


def _run(pc: PC, share: Path, **kw) -> dict:  # noqa: F811
    conn = trackdb.connect(str(pc.db))
    try:
        return model_restore.run(conn, str(share), models_dir=str(pc.dir / "models"), **kw)
    finally:
        conn.close()


def _names(items: list[dict]) -> list[str]:
    return sorted(i["run_id"] for i in items)


def _shared(share: Path, run_id: str, suffix: str) -> Path:  # noqa: F811
    (path,) = (share / "models").glob(f"*/{run_id}{suffix}")
    return path


def test_the_simulation_counts_what_can_come_back_and_writes_nothing(lost, share):  # noqa: F811
    before = _rows(lost.db, "trial")
    result = _run(lost, share)
    assert (_names(result["found"]), result["absent"], result["refused"], result["examined"]) == (["a", "b"], [], [], 2)
    assert not _path(lost, "a").parent.exists() and _rows(lost.db, "trial") == before


def test_the_models_go_where_the_database_expects_them(lost, share):  # noqa: F811
    before, seen = _rows(lost.db, "trial"), []
    result = _run(lost, share, write=True, progress=lambda done, total: seen.append((done, total)))
    assert _names(result["found"]) == ["a", "b"] and seen == [(1, 2), (2, 2)]
    path = _path(lost, "a")
    assert path.read_bytes() == b"modele de a" and sorted(p.name for p in path.parent.iterdir()) == ["a.joblib", "a_meta.json"]
    assert _rows(lost.db, "trial") == before                                     # aucune écriture dans la base
    again = _run(lost, share, write=True)
    assert again["found"] == again["absent"] == again["refused"] == [] and again["examined"] == 2


DOUBTFUL = [(".joblib", b"modele de x", "contenu différent de son empreinte"),
            ("_meta.json", json.dumps({**META, "algo": "xgb"}).encode(), "n'est pas celui de ce run (algo)"),
            ("_meta.json", json.dumps({**META, "N": 7}).encode(), "n'est pas celui de ce run (N)"),
            ("_meta.json", b"{}", "fiche sans algorithme"),
            ("_meta.json", b"{", "fiche illisible")]


@pytest.mark.parametrize("write", [False, True])
def test_a_doubtful_model_is_refused_and_the_others_continue(lost, share, write):  # noqa: F811
    for suffix, content, problem in DOUBTFUL:
        file = _shared(share, "a", suffix)
        good = file.read_bytes()
        file.write_bytes(content)
        _path(lost, "b").unlink(missing_ok=True)
        result = _run(lost, share, write=write)
        assert _names(result["found"]) == ["b"] and [i["run_id"] for i in result["refused"]] == ["a"], problem
        assert problem in result["refused"][0]["problem"]
        assert not _path(lost, "a").exists() and _path(lost, "b").exists() is write
        assert not list((lost.dir / "models").rglob("*.partial"))
        file.write_bytes(good)


def test_a_model_the_share_does_not_have_is_told(lost, share):  # noqa: F811
    _exec(lost.db, "UPDATE trial SET artifact_path = 'runs/perdu/c.joblib' WHERE run_id = 'c' AND is_best = 1")
    _champion(lost.db, "c", "2026-12-01 00:00:00", target="ICI")
    result = _run(lost, share)
    assert _names(result["absent"]) == ["c"] and _names(result["found"]) == ["a", "b"] and result["examined"] == 3


def test_a_relative_path_gets_its_own_folder(lost, share):  # noqa: F811
    """`runs/...` est partagé par plusieurs runs : le modèle n'y est jamais remis."""
    _exec(lost.db, "UPDATE trial SET artifact_path = 'runs/mon_run/a.joblib' WHERE run_id = 'a' AND is_best = 1")
    _run(lost, share, write=True)
    trial = _q(lost.db, "SELECT trial_id FROM trial WHERE run_id = 'a' AND is_best = 1")[0][0]
    assert _path(lost, "a") == lost.dir / "models" / str(trial) / "a.joblib" and _path(lost, "a").read_bytes() == b"modele de a"


def test_a_copy_cut_short_leaves_no_half_model_and_resumes(lost, share, monkeypatch):  # noqa: F811
    real, calls = model_restore.os.replace, []

    def cut(src, dst):
        calls.append(dst)
        if len(calls) == 2:                                                      # la fiche est en place, pas encore le modèle
            raise OSError("disque débranché")
        real(src, dst)

    monkeypatch.setattr(model_restore.os, "replace", cut)
    with pytest.raises(OSError, match="débranché"):
        _run(lost, share, write=True)
    assert not list((lost.dir / "models").rglob("*.joblib")) and not list((lost.dir / "models").rglob("*.joblib.partial"))
    monkeypatch.setattr(model_restore.os, "replace", real)
    assert _names(_run(lost, share, write=True)["found"]) == ["a", "b"]


def test_a_champion_waiting_for_its_model_is_restored_then_crowned(lost, share):  # noqa: F811
    _champion(lost.db, "c", "2026-12-01 00:00:00")                               # ici, « c » tient la cellule de « a »
    _exec(lost.db, "INSERT INTO sync_champion_pending (target, horizon, run_id, promoted_at, reason) "
                   "VALUES ('CELLULE', 5, 'a', '2026-12-05 00:00:00', 'duel')")
    assert sync_merge.apply_pending_champions(str(lost.db)) == ([], 0)
    assert "a" in _names(_run(lost, share, write=True)["found"])
    assert sync_merge.apply_pending_champions(str(lost.db))[1] == 1
    assert ("a", "2026-12-05 00:00:00", 1) in _in_title(lost.db)


def test_every_run_can_be_asked_for(lost, share):  # noqa: F811
    _exec(lost.db, "DELETE FROM champion")
    assert _run(lost, share)["found"] == []
    assert _names(_run(lost, share, every_run=True)["found"]) == ["a", "b"]


def test_a_share_being_copied_is_not_read(lost, share):  # noqa: F811
    with open(share / "db" / "patrick.db", "ab") as f:
        f.write(b"x")
    with pytest.raises(sync.SyncError, match="pas encore entièrement recopiée"):
        _run(lost, share)


# --------------------------------------------------------------------------
# La commande
# --------------------------------------------------------------------------

def _command(pc: PC, share: Path, monkeypatch, *args):  # noqa: F811
    from patrick import cli

    monkeypatch.setenv("PATRICK_DB_PATH", str(pc.db))
    monkeypatch.setattr(cli.paths, "models_dir", lambda: pc.dir / "models")
    return CliRunner().invoke(cli.app, ["champions", "restore-models", "--from", str(share), *args])


def test_the_command_simulates_by_default(lost, share, monkeypatch):  # noqa: F811
    out = _command(lost, share, monkeypatch)
    assert out.exit_code == 0, out.output
    assert "2 modèle(s) récupérable(s)" in out.output and "rien n'a été écrit" in out.output and "chemin(s)" not in out.output
    assert not _path(lost, "a").exists()


def test_the_command_copies_with_apply(lost, share, monkeypatch):  # noqa: F811
    out = _command(lost, share, monkeypatch, "--apply")
    assert out.exit_code == 0 and "2 modèle(s) rapporté(s)" in out.output, out.output
    assert _path(lost, "a").exists() and _path(lost, "b").exists()


def test_the_command_waits_for_the_end_of_an_exchange(lost, share, monkeypatch):  # noqa: F811
    with sync.exchange_lock():
        out = _command(lost, share, monkeypatch, "--apply")
    assert out.exit_code == 1 and "une autre synchronisation est en cours" in out.output
    assert not _path(lost, "a").exists()


def test_champions_lost_everywhere_come_with_the_launch_that_replaces_them(lost, share, monkeypatch):  # noqa: F811
    """DN23 : liste seulement. « a » et « b » sont sur le partage ; perdus seulement si l'on ne regarde que ce PC."""
    from patrick import cli

    monkeypatch.setenv("PATRICK_DB_PATH", str(lost.db))
    monkeypatch.setattr(cli.paths, "models_dir", lambda: lost.dir / "models")
    before = _rows(lost.db, "trial"), _q(lost.db, "SELECT COUNT(*) FROM job")
    everywhere = CliRunner().invoke(cli.app, ["champions", "without-model", "--from", str(share)])
    assert everywhere.exit_code == 0 and "0 champion(s) sans fichier de modèle ni ici, ni sur le partage" in everywhere.output
    here = CliRunner().invoke(cli.app, ["champions", "without-model"])
    assert "2 champion(s)" in here.output and "il n'a pas été regardé" in here.output and "Rien n'a été lancé" in here.output
    _exec(lost.db, "UPDATE run SET config_json = '{}' WHERE run_id = 'a'")
    _exec(lost.db, "UPDATE run SET config_json = '' WHERE run_id = 'b'")
    conn = trackdb.connect(str(lost.db))
    try:
        assert {t["run_id"]: t["launch"] for t in model_restore.lost_for_good(conn)} == {"a": "relaunch", "b": "new"}
    finally:
        conn.close()
    assert (_rows(lost.db, "trial"), _q(lost.db, "SELECT COUNT(*) FROM job")) == before
