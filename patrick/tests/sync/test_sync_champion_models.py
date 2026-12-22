"""Un champion reçu sans son fichier de modèle (22/12/2026 : 394 champions des lots 1 à 14, partis de l'autre PC sans aucun modèle, avaient
pris le titre ici ; 148 d'entre eux à la place d'un champion qui, lui, avait le sien). Deux PC simulés sous `tmp_path`."""
from __future__ import annotations

from pathlib import Path

import pytest
from test_sync_merge import _q
from test_sync_merge_packet import _champion, _in_title
from test_sync_packets import (  # noqa: F401 -- `pc1`, `pc2`, `share` : fixtures
    PC,
    _exec,
    _rows,
    _said,
    pc1,
    pc2,
    share,
)

from patrick.sync import core as sync
from patrick.sync import merge as sync_merge
from patrick.sync import reception

OLD, NEW = "2026-12-01 00:00:00", "2026-12-05 00:00:00"


@pytest.fixture(autouse=True)
def _no_pause(monkeypatch):
    monkeypatch.setattr(sync_merge, "PAUSE_S", 0)


def _kw(pc: PC) -> dict:
    return {"store_root": str(pc.dir / "store"), "models_dir": str(pc.dir / "models"), "backup_dir": str(pc.dir / "backups")}


def _model(pc: PC, run_id: str, content: bytes = b"modele") -> Path:
    """Donne au run son fichier de modèle sur ce PC."""
    path = pc.dir / "entrainements" / f"{run_id}.joblib"
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(content)
    path.with_name(f"{run_id}_meta.json").write_text("{}", encoding="utf-8")
    _exec(pc.db, "UPDATE trial SET artifact_path = CASE is_best WHEN 1 THEN ? END WHERE run_id = ?", str(path), run_id)
    return path


def _path(pc: PC, run_id: str) -> Path:
    return Path(_q(pc.db, "SELECT artifact_path FROM trial WHERE run_id = ? AND is_best = 1", run_id)[0][0])


def _send(pc: PC, share: Path) -> dict:  # noqa: F811
    pc.use()
    return sync.auto(str(share), only="push", db_path=str(pc.db), models_roots=[str(pc.dir)], **_kw(pc))


def _receive(pc: PC, share: Path) -> dict:  # noqa: F811
    pc.use()
    out: dict = {"actions": [], "skipped": []}
    reception.receive(str(share), str(pc.db), out, **_kw(pc))
    return out


def _duel(pc1: PC, pc2: PC, *, model_there: bool) -> None:  # noqa: F811
    """« b » est champion ici avec son modèle ; « a » l'est là-bas depuis moins longtemps, avec ou sans le sien."""
    pc1.seed(["a"])
    if model_there:
        _model(pc1, "a")
    else:
        _exec(pc1.db, "UPDATE trial SET artifact_path = 'runs/ailleurs/a.joblib' WHERE is_best = 1")
    _champion(pc1.db, "a", NEW)
    pc2.seed(["b"])
    _model(pc2, "b", b"modele de b")
    _champion(pc2.db, "b", OLD)


# --------------------------------------------------------------------------
# Par un lot
# --------------------------------------------------------------------------

def test_a_champion_received_with_its_model_takes_the_title(pc1, pc2, share):  # noqa: F811
    _duel(pc1, pc2, model_there=True)
    _send(pc1.train(), share)
    _receive(pc2, share)
    assert _in_title(pc2.db) == [("a", NEW, 1)] and _path(pc2, "a").read_bytes() == b"modele"


def test_a_champion_received_without_its_model_waits_for_it(pc1, pc2, share):  # noqa: F811
    _duel(pc1, pc2, model_there=False)
    _send(pc1.train(), share)
    _receive(pc2, share)
    assert _in_title(pc2.db) == [("b", OLD, 1)]                         # le champion d'ici, qui sait prédire, garde son titre
    assert [r[:3] for r in _rows(pc2.db, "sync_champion_pending")] == [("CELLULE", 5, "a")]

    _receive(pc2, share)                                                # toujours rien : il attend encore, sans se perdre
    assert _in_title(pc2.db) == [("b", OLD, 1)] and len(_rows(pc2.db, "sync_champion_pending")) == 1

    model = _path(pc2, "a")                                             # `patrick champions restore-models` l'a rapporté
    model.parent.mkdir(parents=True)
    model.write_bytes(b"modele")
    _receive(pc2, share)
    assert _in_title(pc2.db) == [("a", NEW, 1)] and _rows(pc2.db, "sync_champion_pending") == []


def test_a_champion_without_model_still_opens_a_cell_nobody_holds(pc1, pc2, share):  # noqa: F811
    """Personne n'y perd de modèle ; la page Santé dit que le sien manque."""
    _duel(pc1, pc2, model_there=False)
    _exec(pc2.db, "DELETE FROM champion")
    _send(pc1.train(), share)
    _receive(pc2, share)
    assert _in_title(pc2.db) == [("a", NEW, 1)]


def test_the_sender_says_which_runs_left_without_their_model(pc1, share):  # noqa: F811
    pc1.seed(["a", "b"])
    _model(pc1, "a")
    _exec(pc1.db, "UPDATE trial SET artifact_path = CASE is_best WHEN 1 THEN 'runs/ailleurs/b.joblib' END WHERE run_id = 'b'")
    out = _send(pc1.train(), share)
    assert _said(out, "envoi des runs : 1 modèle(s) introuvable(s) depuis"), out


def test_the_sender_says_nothing_when_every_model_left(pc1, share):  # noqa: F811
    pc1.seed(["a"])
    _model(pc1, "a")
    assert not _said(_send(pc1.train(), share), "introuvable")


# --------------------------------------------------------------------------
# Par la publication complète
# --------------------------------------------------------------------------

def _full(pc1: PC, pc2: PC, share: Path) -> dict:  # noqa: F811
    pc1.use()
    sync.auto(str(share), db_path=str(pc1.db), models_roots=[str(pc1.dir)], **_kw(pc1))
    pc2.use()
    return sync.auto(str(share), only="pull", db_path=str(pc2.db), models_roots=[str(pc2.dir)], **_kw(pc2))


def test_the_full_merge_crowns_a_champion_whose_model_came_with_it(pc1, pc2, share):  # noqa: F811
    _duel(pc1, pc2, model_there=True)
    out = _full(pc1, pc2, share)
    assert _said(out, "fusion : 1 run(s)"), out
    assert _in_title(pc2.db) == [("a", NEW, 1)] and _path(pc2, "a").read_bytes() == b"modele"
    assert _rows(pc2.db, "sync_champion_pending") == [] and out["merge"]["added"]["champion"] == 1


def test_the_full_merge_keeps_our_champion_when_the_other_has_no_model(pc1, pc2, share):  # noqa: F811
    _duel(pc1, pc2, model_there=False)
    out = _full(pc1, pc2, share)
    assert _said(out, "fusion : 1 run(s)"), out
    assert _in_title(pc2.db) == [("b", OLD, 1)]
    assert [r[:3] for r in _rows(pc2.db, "sync_champion_pending")] == [("CELLULE", 5, "a")]


def test_a_run_merged_without_its_model_never_takes_the_file_of_another_run(pc1, pc2, share, monkeypatch):  # noqa: F811
    """Les deux PC rangent leurs modèles sous les mêmes noms (`runs/mon_run/X/X_best_model_h5.joblib`) : gardé tel quel, le chemin de
    l'autre PC désignait ici le modèle d'un autre run."""
    _duel(pc1, pc2, model_there=False)
    local = pc2.dir / "runs" / "ailleurs" / "a.joblib"
    local.parent.mkdir(parents=True)
    local.write_bytes(b"le modele d'un autre run")
    monkeypatch.setenv("PATRICK_ARTIFACT_BASE", str(pc2.dir))
    _full(pc1, pc2, share)
    path = _path(pc2, "a")
    assert path.is_absolute() and path.is_relative_to(pc2.dir / "models") and not path.exists()
    assert _in_title(pc2.db) == [("b", OLD, 1)]


def test_a_restoration_cut_short_leaves_our_champion_in_title(pc1, pc2, share, monkeypatch):  # noqa: F811
    """La base est fusionnée avant que les fichiers soient copiés : une coupure en pleine copie ne doit pas laisser un champion muet, ni un
    modèle à moitié écrit qui passerait pour présent au passage suivant."""
    _duel(pc1, pc2, model_there=True)
    real = sync.sync_tree.copy_file

    def cut(src, dest, **kw):
        if src.suffix != ".joblib" or not dest.is_relative_to(pc2.dir):
            return real(src, dest, **kw)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"mod")
        raise OSError("Drive arrêté")

    monkeypatch.setattr(sync.sync_tree, "copy_file", cut)
    with pytest.raises(OSError, match="Drive arrêté"):
        _full(pc1, pc2, share)
    monkeypatch.setattr(sync.sync_tree, "copy_file", real)
    assert not _path(pc2, "a").exists() and sync_merge.apply_pending_champions(str(pc2.db)) == ([], 0)
    assert _in_title(pc2.db) == [("b", OLD, 1)]
    assert [r[:3] for r in _rows(pc2.db, "sync_champion_pending")] == [("CELLULE", 5, "a")]


@pytest.mark.parametrize(("path", "published"), [
    ("runs\\mon_run\\X_best_model_h5.joblib", "runs/mon_run/X_best_model_h5.joblib"),
    ("D:\\Donnees de jeanne\\models\\12\\x.joblib", "absent/x.joblib"),
    ("/srv/jeanne/models/12/x.joblib", "absent/x.joblib"),
])
def test_the_folder_of_a_lost_model_never_leaves_the_pc(pc1, path, published):  # noqa: F811
    """Le chemin complet d'un modèle perdu peut porter le nom d'utilisateur hors du dossier personnel : la publication était refusée."""
    pc1.seed(["a"])
    _exec(pc1.db, "UPDATE trial SET artifact_path = CASE is_best WHEN 1 THEN ? END", path)
    conn = sync.sqlite3.connect(pc1.db)
    try:
        assert sync._collect_models_by_content(conn, []) == ([], {}, [published])
    finally:
        conn.close()
    assert _q(pc1.db, "SELECT artifact_path FROM trial WHERE artifact_path IS NOT NULL") == [(published,)]
