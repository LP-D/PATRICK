"""Réception des lots des autres PC (`sync.reception`) : contrôles, fichiers, ordre, reprise. Deux PC simulés sous `tmp_path`, jamais la vraie
base ni le vrai partage."""
from __future__ import annotations

import gzip
import json
import shutil
from datetime import datetime
from pathlib import Path

import pytest
from test_sync_merge import _dethrone, _q
from test_sync_merge_packet import _champion, _detail, _in_title
from test_sync_packets import (  # noqa: F401 -- `pc1`, `pc2`, `share` : fixtures
    PC,
    _exec,
    _finish,
    _rows,
    _said,
    _sent,
    pc1,
    pc2,
    share,
)

from patrick.data.store import DataStore
from patrick.sync import core as sync
from patrick.sync import merge as sync_merge
from patrick.sync import packets, reception
from patrick.sync import tree as sync_tree
from patrick.tracking import champions
from patrick.tracking import db as trackdb


@pytest.fixture(autouse=True)
def _no_pause(monkeypatch):
    monkeypatch.setattr(sync_merge, "PAUSE_S", 0)


def _receive(pc: PC, share: Path, **kw) -> dict:  # noqa: F811
    """La réception seule : ni envoi, ni publication complète."""
    pc.use()
    out: dict = {"actions": [], "skipped": []}
    reception.receive(str(share), str(pc.db), out, **{"store_root": str(pc.dir / "store"), "models_dir": str(pc.dir / "models"),
                                                      "backup_dir": str(pc.dir / "backups"), **kw})
    return out


def _runs(pc: PC) -> list[str]:
    return [r for (r,) in _q(pc.db, "SELECT run_id FROM run ORDER BY 1")]


def _more(pc: PC, run_id: str) -> None:
    """Un run terminé de plus."""
    conn = trackdb.connect(str(pc.db))
    with conn:
        trackdb.create_run(conn, run_id, f"T_{run_id}", 5, f"snap_{pc.name}", "{}", "cfg", "sha", 42)
        conn.execute("INSERT INTO trial (run_id, regime, algo, sampler, n_features, selector, params_json, is_best) "
                     "VALUES (?, 'all', 'lgbm', 'tpe', 1, 'shap', '{}', 1)", (run_id,))
    conn.close()
    _finish(pc.db, [run_id])


def _json(share: Path, number: int, pc: str = "pc1") -> Path:  # noqa: F811
    return share / "runs" / pc / f"{number:06d}.json"


def _change(path: Path, **kw) -> None:
    meta = {**json.loads(path.read_text(encoding="utf-8")), **kw}
    path.write_text(json.dumps({k: v for k, v in meta.items() if v is not ...}), encoding="utf-8")


def _files(folder: Path) -> dict[str, bytes]:
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


# --------------------------------------------------------------------------
# D'un PC à l'autre
# --------------------------------------------------------------------------

def test_finished_runs_reach_the_other_pc_while_it_is_training(pc1, pc2, share):  # noqa: F811
    pc1.seed(["a", "b"]).train().auto(share)
    pc2.seed(["c"]).train()
    out = pc2.auto(share)
    assert _said(out, "réception au fil de l'eau : 2 run(s) et 0 champion(s) de pc1, en 1 lot(s)"), out
    assert _runs(pc2) == ["a", "b", "c"]
    mine, theirs = _detail(pc2.db), _detail(pc1.db)
    for name in ("predictions", "folds", "holdout", "baseline", "registre"):
        assert set(theirs[name]) <= set(mine[name]), name


def test_the_two_pcs_settle_down(pc1, pc2, share):  # noqa: F811
    """Ce qu'un PC reçoit ne repart pas en boucle : après quelques passages, plus aucun lot et les deux bases ont les mêmes runs."""
    pc1.seed(["a", "b"]).train()
    pc2.seed(["c"]).train()
    _champion(pc1.db, "a", "2026-12-01 00:00:00")
    for _ in range(3):
        pc1.auto(share)
        pc2.auto(share)
    before = _files(share / "runs")
    pc1.auto(share)
    pc2.auto(share)
    assert _files(share / "runs") == before
    assert _runs(pc1) == _runs(pc2) == ["a", "b", "c"]
    assert sum(len(m["runs"]) for pc in ("pc1", "pc2") for m in _sent(share, pc).values()) == 3
    assert _in_title(pc2.db) == [("a", "2026-12-01 00:00:00", 1)]
    for table in ("trial_registry", "holdout_access", "prediction_journal"):
        assert len(_rows(pc1.db, table)) == len(_rows(pc2.db, table)), table


def test_reception_writes_nothing_on_the_share(pc1, pc2, share):  # noqa: F811
    pc1.seed(["a"]).train().auto(share)
    pc2.seed(["c"])
    before = _files(share)
    assert _said(_receive(pc2, share), "1 run(s)")
    assert _files(share) == before


def test_a_pc_does_not_receive_its_own_lots(pc1, share):  # noqa: F811
    pc1.seed(["a"]).train().auto(share)
    assert _receive(pc1, share) == {"actions": [], "skipped": []} and _rows(pc1.db, "sync_received") == []


def test_launching_patrick_does_not_wait_for_reception(pc1, pc2, share):  # noqa: F811
    pc1.seed(["a"]).train().auto(share)
    pc2.seed(["c"]).train()
    assert not _said(pc2.auto(share, only="pull"), "réception") and _runs(pc2) == ["c"]


def test_nothing_is_received_when_the_setting_is_off(pc1, tmp_path, monkeypatch, share):  # noqa: F811
    pc1.seed(["a"]).train().auto(share)
    other = PC(tmp_path, "pc3", monkeypatch, packets_on=False).seed(["c"]).train()
    assert not _said(other.auto(share), "réception") and _runs(other) == ["c"]


def test_a_run_deleted_here_does_not_come_back(pc1, pc2, share):  # noqa: F811
    pc1.seed(["a", "b"]).train().auto(share)
    pc2.seed(["c"])
    _receive(pc2, share)
    conn = trackdb.connect(str(pc2.db))
    champions.prune_run(conn, "a")
    conn.close()
    _more(pc1, "d")
    pc1.auto(share)
    _receive(pc2, share)
    assert _runs(pc2) == ["b", "c", "d"]


def test_a_restored_database_receives_again_what_it_lost(pc1, pc2, share):  # noqa: F811
    pc1.seed(["a"]).train().auto(share)
    pc2.seed(["c"])
    _receive(pc2, share)
    _exec(pc2.db, "PRAGMA wal_checkpoint(TRUNCATE)")
    shutil.copy2(pc2.db, pc2.dir / "sauvegarde.db")
    _more(pc1, "b")
    pc1.auto(share)
    _receive(pc2, share)
    whole = _detail(pc2.db)
    for suffix in ("", "-wal", "-shm"):
        pc2.db.with_name(f"patrick.db{suffix}").unlink(missing_ok=True)
    shutil.copy2(pc2.dir / "sauvegarde.db", pc2.db)
    assert _runs(pc2) == ["a", "c"]
    _receive(pc2, share)
    assert _detail(pc2.db) == whole


def test_the_replaced_champions_are_kept_aside(pc1, pc2, share):  # noqa: F811
    _with_files(pc1)
    pc1.train()
    _champion(pc1.db, "a", "2026-12-01 00:00:00")
    pc1.auto(share)
    pc2.seed(["c"])
    _champion(pc2.db, "c", "2026-11-01 00:00:00")
    _receive(pc2, share)
    assert _in_title(pc2.db)[0][0] == "a"
    (kept,) = (pc2.dir / "sync_undo").glob("champion-*.json")
    assert [(c["target"], c["run_id"], c["promoted_at"]) for c in json.loads(kept.read_text(encoding="utf-8"))] == [
        ("CELLULE", "c", "2026-11-01 00:00:00")]


# --------------------------------------------------------------------------
# Modèles et cours
# --------------------------------------------------------------------------

def _with_files(pc: PC) -> tuple[Path, Path]:
    """Le run « a » avec son modèle et son cours."""
    pc.seed(["a"], snapshot="2026-12-11__raw_X__aaa")
    model = pc.dir / "models" / "a.joblib"
    model.parent.mkdir()
    model.write_bytes(b"modele")
    model.with_name("a_meta.json").write_text("{}", encoding="utf-8")
    _exec(pc.db, "UPDATE trial SET artifact_path = CASE is_best WHEN 1 THEN ? END", str(model))
    price = pc.dir / "store" / "snapshot=2026-12-11" / "raw_X__aaa.parquet"
    price.parent.mkdir(parents=True)
    price.write_bytes(b"cours")
    entry = {"snapshot_id": "2026-12-11__raw_X__aaa", "path": str(price), "rows": 3, "created_at": "2026-12-11T10:00:00+00:00"}
    (pc.dir / "store" / "_index.json").write_text(json.dumps({"raw_X": {"snapshots": [entry]}}), encoding="utf-8")
    return model, price


def _send_files(pc: PC, share: Path) -> dict:  # noqa: F811
    pc.use()
    sync.auto(str(share), only="push", db_path=str(pc.db), store_root=str(pc.dir / "store"), models_roots=[str(pc.dir / "models")],
              models_dir=str(pc.dir / "models"), backup_dir=str(pc.dir / "backups"))
    return _sent(share, pc.name)[1]


def test_a_received_run_has_its_model_and_its_prices(pc1, pc2, share):  # noqa: F811
    _with_files(pc1)
    _send_files(pc1.train(), share)
    pc2.seed(["c"])
    assert _said(_receive(pc2, share), "1 run(s)")
    (path,) = (Path(p) for (p,) in _q(pc2.db, "SELECT artifact_path FROM trial WHERE run_id = 'a' AND artifact_path IS NOT NULL"))
    assert path.is_relative_to(pc2.dir / "models" ) and path.read_bytes() == b"modele"
    assert sorted(p.name for p in path.parent.iterdir()) == ["a.joblib", "a_meta.json"]
    (entry,) = DataStore(str(pc2.dir / "store")).info()["raw_X"]["snapshots"]
    assert Path(entry["path"]).is_relative_to(pc2.dir / "store") and Path(entry["path"]).read_bytes() == b"cours"


def test_a_model_lost_by_the_other_pc_leads_nowhere_here(pc1, pc2, share):  # noqa: F811
    """Le run arrive quand même, et son chemin ne désigne pas, ici, le modèle d'un autre run."""
    _with_files(pc1)
    _exec(pc1.db, "UPDATE trial SET artifact_path = ? WHERE is_best = 1", str(Path.home() / "disparu" / "a.joblib"))
    meta = _send_files(pc1.train(), share)
    assert meta["runs"] == ["a"] and len(meta["models"]["missing"]) == 1 and Path.home().name not in json.dumps(meta["models"])
    pc2.seed(["c"])
    _receive(pc2, share)
    (path,) = (Path(p) for (p,) in _q(pc2.db, "SELECT artifact_path FROM trial WHERE run_id = 'a' AND artifact_path IS NOT NULL"))
    assert path.is_absolute() and path.is_relative_to(pc2.dir / "models") and not path.exists()


def test_a_run_pruned_here_comes_back_neither_in_title_nor_on_disk(pc1, pc2, share):  # noqa: F811
    """Arrivé ici par la publication complète, détrôné puis élagué : le premier lot de l'autre PC, où il a regagné un duel, le contient
    encore. Ni son titre, ni ses lignes, ni son modèle ne reviennent."""
    _with_files(pc1)
    _champion(pc1.db, "a", "2026-12-10 00:00:00")
    pc2.seed(["a", "c"])
    _champion(pc2.db, "a", "2026-11-01 00:00:00")
    _dethrone(pc2.db, "a", "c", "2026-12-06 00:00:00", target="CELLULE")
    meta = _send_files(pc1.train(), share)
    assert meta["runs"] == ["a"] and meta["models"]["included"] >= 1
    out = _receive(pc2, share)
    assert out["skipped"] == [] and _said(out, "0 run(s)")
    assert _runs(pc2) == ["c"] and _in_title(pc2.db) == [("c", "2026-12-06 00:00:00", 1)]
    assert not (pc2.dir / "models").exists()


def test_a_file_not_copied_yet_holds_the_lot_back(pc1, pc2, share):  # noqa: F811
    """Les fichiers d'un dossier partagé n'arrivent pas dans l'ordre : le `.json` peut précéder le modèle."""
    _with_files(pc1)
    meta = _send_files(pc1.train(), share)
    pc2.seed(["c"])
    late = share / next(rel for rel in meta["tree"] if rel.endswith(".joblib"))
    content = late.read_bytes()
    for partial in (None, content[:2]):
        late.unlink(missing_ok=True) if partial is None else late.write_bytes(partial)
        assert _said(_receive(pc2, share), "pas encore recopié(s)")
        assert _runs(pc2) == ["c"] and not (pc2.dir / "models").exists() and not (pc2.dir / "store" / "_index.json").exists()
    late.write_bytes(content)
    assert _said(_receive(pc2, share), "1 run(s)") and _runs(pc2) == ["a", "c"]


def test_the_disk_keeps_room_for_the_backup(pc1, pc2, share, monkeypatch):  # noqa: F811
    """Le disque des modèles est celui des sauvegardes : le remplir ferait refuser la sauvegarde, puis la mise à jour."""
    _with_files(pc1)
    _send_files(pc1.train(), share)
    pc2.seed(["c"])
    backup = pc2.db.stat().st_size + (1 << 30)
    monkeypatch.setattr(sync, "_free_bytes", lambda _path: backup + (1 << 30))
    assert _said(_receive(pc2, share), "pour la sauvegarde de la nuit")
    assert _runs(pc2) == ["c"] and not (pc2.dir / "models").exists()
    monkeypatch.setattr(sync, "_free_bytes", lambda _path: backup + (1 << 30) + 1_000)
    assert _said(_receive(pc2, share), "1 run(s)")


# --------------------------------------------------------------------------
# Ordre des lots et lots refusés
# --------------------------------------------------------------------------

@pytest.fixture
def three(pc1, pc2, share):  # noqa: F811
    """Trois lots sur le partage, un run chacun, et un second PC prêt à les recevoir."""
    pc1.seed(["a"]).train().auto(share)
    for run_id in ("b", "c"):
        _more(pc1, run_id)
        pc1.auto(share)
    assert [m["previous"] for m in _sent(share).values()] == [0, 1, 2]
    pc2.seed(["z"])
    return pc2


@pytest.mark.parametrize("told", [True, False], ids=["previous", "premiers lots, sans previous"])
def test_a_late_lot_is_waited_for(three, share, told):  # noqa: F811
    """La chaîne du journal des prédictions se contrôle dans l'ordre d'arrivée."""
    if not told:
        for number in (1, 2, 3):
            _change(_json(share, number), previous=...)
    late = _json(share, 2).read_text(encoding="utf-8")
    _json(share, 2).unlink()
    out = _receive(three, share)
    assert _runs(three) == ["a", "z"] and _said(out, "lot n° 3 : attend le n° 2")
    _json(share, 2).write_text(late, encoding="utf-8")
    _receive(three, share)
    assert _runs(three) == ["a", "b", "c", "z"]


def test_a_cut_sending_is_not_waited_for(pc1, pc2, share):  # noqa: F811
    """Envoi coupé avant son `.json` : son numéro ne revient jamais, ses runs sont repartis dans le lot suivant."""
    pc1.seed(["a"]).train().auto(share)
    _json(share, 2).with_name("000002.db.gz").write_bytes(b"coupe")
    _more(pc1, "b")
    pc1.auto(share)
    assert {n: m["previous"] for n, m in _sent(share).items()} == {1: 0, 3: 1}
    pc2.seed(["z"])
    _receive(pc2, share)
    assert _runs(pc2) == ["a", "b", "z"]


def _repack(share: Path, number: int, change) -> None:  # noqa: F811
    """Réécrit la base d'un lot, empreinte et taille comprises."""
    path = _json(share, number)
    gz, work = path.with_name(f"{number:06d}.db.gz"), share.parent / "refait.db"
    work.write_bytes(gzip.decompress(gz.read_bytes()))
    change(work)
    gz.write_bytes(gzip.compress(work.read_bytes()))
    work.unlink()
    _change(path, size=gz.stat().st_size, sha256=sync_tree.sha256_file(gz))


def _plain(path: Path, *statements: str) -> None:
    import sqlite3
    conn = sqlite3.connect(path)
    for sql in statements:
        conn.execute(sql)
    conn.commit()
    conn.close()


DEFECTS = {
    "tronqué": (lambda s: _json(s, 2).with_name("000002.db.gz").write_bytes(b"x"), "pas encore entièrement recopié"),
    "abîmé": (lambda s: _change(_json(s, 2), sha256="0" * 64), "sha256 différent"),
    "format futur": (lambda s: _change(_json(s, 2), format=99), "version plus récente de PATRICK"),
    "schéma futur": (lambda s: _change(_json(s, 2), schema_version=9999), "version plus récente de PATRICK"),
    "run en moins": (lambda s: _change(_json(s, 2), runs=["b", "fantome"]), "ne contient pas les runs qu'il annonce"),
    "orphelins": (lambda s: _repack(s, 2, lambda w: _plain(w, "DELETE FROM snapshot")), "sans leur run ou leur essai"),
    "pas une base": (lambda s: _repack(s, 2, lambda w: w.write_bytes(b"n'importe quoi" * 99)), "file is not a database"),
    "chemin dangereux": (lambda s: _change(_json(s, 2), tree={"store/../../evade": {"size": 1}}), "chemin hors du dossier"),
}


@pytest.mark.parametrize("name", DEFECTS)
def test_a_refused_lot_holds_back_its_pc_and_no_other(three, share, tmp_path, monkeypatch, name):  # noqa: F811
    damage, reason = DEFECTS[name]
    other = PC(tmp_path, "pc3", monkeypatch).seed(["y"]).train()
    other.auto(share)
    three.use()
    damage(share)
    out = _receive(three, share)
    assert _runs(three) == ["a", "y", "z"] and _said(out, reason), out["skipped"]
    assert _q(three.db, "SELECT pc, number FROM sync_received ORDER BY 1, 2") == [("pc1", 1), ("pc3", 1)]
    assert _q(three.db, "PRAGMA foreign_key_check") == []


@pytest.mark.parametrize("name", ["tronqué", "abîmé", "orphelins", "pas une base"])
def test_a_damaged_lot_is_passed_once_the_full_merge_brought_its_content(three, pc1, share, name):  # noqa: F811
    """Sinon il retiendrait pour toujours les lots suivants de son PC. Ses champions, annoncés une seule fois, sont dans le `.json`."""
    _change(_json(share, 2), champions=[{"target": "CELLULE", "horizon": 5, "run_id": "b", "promoted_at": "2026-12-01 00:00:00", "reason": "duel",
                                        "holdout_f1_dir": None}])
    DEFECTS[name][0](share)
    _receive(three, share)
    assert _runs(three) == ["a", "z"]                            # rien ne remplace encore son contenu
    sync_merge.merge_databases(str(three.db), str(pc1.db))
    out = _receive(three, share)
    assert out["skipped"] == [] and _in_title(three.db) == [("b", "2026-12-01 00:00:00", 1)]
    assert _q(three.db, "SELECT number, runs, champions FROM sync_received ORDER BY 1") == [(1, 1, 0), (2, 0, 1), (3, 0, 0)]


@pytest.mark.parametrize(("number", "missing"), [(1, "DELETE FROM run WHERE run_id = 'a'"), (2, "DELETE FROM job WHERE job_id = 'rl'"),
                                                 (1, "DELETE FROM trial_registry WHERE detail = 'y'")], ids=["run", "travail sans run", "registre"])
def test_a_damaged_lot_is_not_passed_while_something_is_missing(pc1, pc2, share, number, missing):  # noqa: F811
    """Un run, un travail sans run, ou des lignes de registre (elles comptent dans le Sharpe déflaté) : il suffit que l'un manque."""
    pc1.seed(["a"]).train()
    _exec(pc1.db, "INSERT INTO job (job_id, config_json, status, result_json) VALUES ('rl', '{\"rl\": {}}', 'done', '{}')")
    _exec(pc1.db, "INSERT INTO trial_registry (recorded_at, target, horizon, source, n_trials, detail) VALUES ('2026-12-09', 'T', 5, 'scan', 9, 'y')")
    pc1.auto(share)
    sent = _sent(share)
    assert sent[1]["rows"]["trial_registry"] == 2 and sent[2]["jobs"] == ["rl"]
    _change(_json(share, number), sha256="0" * 64)
    pc2.seed(["z"])
    sync_merge.merge_databases(str(pc2.db), str(pc1.db))
    _exec(pc2.db, missing)
    assert _said(_receive(pc2, share), "sha256 différent")
    assert (number,) not in _q(pc2.db, "SELECT number FROM sync_received")


def test_a_lot_written_by_an_older_version_is_migrated(three, share):  # noqa: F811
    """L'autre PC n'est pas encore à jour : sa base n'a pas les dernières tables."""
    _repack(share, 1, lambda w: _plain(w, "DROP TABLE sync_received", "DROP TABLE sync_champion_pending", "DELETE FROM schema_version WHERE version > 71"))
    _change(_json(share, 1), schema_version=71)
    _receive(three, share)
    assert _runs(three) == ["a", "b", "c", "z"]


@pytest.mark.parametrize("text", ["", "{", "[]", '{"runs": []}'])
def test_an_unreadable_json_is_not_a_lot(three, share, text):  # noqa: F811
    _json(share, 3).write_text(text, encoding="utf-8")
    _json(share, 1).with_name("000001 (1).json").write_text("{}", encoding="utf-8")
    out = _receive(three, share)
    assert _runs(three) == ["a", "b", "z"] and out["skipped"] == []


def test_an_unexpected_failure_is_told_and_retried(three, share, monkeypatch):  # noqa: F811
    real = sync_merge.merge_packet
    monkeypatch.setattr(sync_merge, "merge_packet", lambda *_a, **_k: {}["bug"])
    assert _said(_receive(three, share), "erreur inattendue : KeyError") and _runs(three) == ["z"]
    monkeypatch.setattr(sync_merge, "merge_packet", real)
    _receive(three, share)
    assert _runs(three) == ["a", "b", "c", "z"]


# --------------------------------------------------------------------------
# Un seul échange à la fois, état affiché
# --------------------------------------------------------------------------

def test_reception_and_full_merge_never_overlap(three, pc1, share, monkeypatch):  # noqa: F811
    monkeypatch.setattr(sync, "MERGE_WAIT_S", 0)
    _exec(pc1.db, "UPDATE job SET status = 'done'")
    pc1.auto(share)                                              # publication complète
    three.use()
    with sync.exchange_lock():
        assert _said(_receive(three, share), "une autre synchronisation est en cours")
        out = three.auto(share, only="pull")
        assert _said(out, "fusion reportée : une autre synchronisation est en cours"), out
    assert _runs(three) == ["z"]
    assert _said(three.auto(share, only="pull"), "fusion : 3 run(s)")


def test_a_lock_held_inside_the_exchange_is_not_mistaken_for_ours(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_SETTINGS_PATH", str(tmp_path / "settings.json"))
    with pytest.raises(sync.interprocess_lock.LockTimeout, match="autre"), sync.exchange_lock():
        raise sync.interprocess_lock.LockTimeout("autre")
    with sync.exchange_lock():                                   # rendu malgré l'erreur
        pass


def test_status_tells_what_arrived_and_what_waits(three, share):  # noqa: F811
    three.use()
    assert reception.status(str(share), str(three.db)) == {"received": 0, "last_at": None, "waiting": 3, "waiting_champions": 0}
    _change(_json(share, 3), champions=[{"target": "LOIN", "horizon": 5, "run_id": "ailleurs", "promoted_at": "2026-12-01", "reason": "duel",
                                        "holdout_f1_dir": None}])
    _receive(three, share)
    state = reception.status(str(share), str(three.db))
    assert (state["received"], state["waiting"], state["waiting_champions"]) == (3, 0, 1)
    assert datetime.fromisoformat(state["last_at"])


def test_status_of_a_database_not_created_yet(share, tmp_path):  # noqa: F811
    assert reception.status(str(share), str(tmp_path / "absente.db"))["received"] == 0
    assert packets.DIR == "runs"
