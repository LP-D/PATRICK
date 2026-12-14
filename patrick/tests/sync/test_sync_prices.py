"""Le partage ne porte que les cours cités par un run (ADR 0041), et ce qui s'y est accumulé avant peut partir sans casser l'autre PC."""
from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest
from test_sync import _make_db
from test_sync_tree import _cite, _files, _pull, _push, _write_store
from typer.testing import CliRunner

from patrick.storage import cli
from patrick.sync import core as sync
from patrick.sync import price_share

NOW = datetime(2026, 12, 14, 12, tzinfo=UTC)
CITED = "snapshot=2026-08-19/raw_VIX__abc.parquet"
UNCITED = "snapshot=2026-08-20/raw_VIX__def.parquet"
RECENT = "snapshot=2026-12-10/raw_VIX__ghi.parquet"


@pytest.fixture
def pc1(tmp_path):
    """Un PC dont un run cite une version de cours sur trois : (base, magasin, partage)."""
    store, src = tmp_path / "pc1_store", tmp_path / "pc1.db"
    _write_store(store, {CITED: b"cite", UNCITED: b"pas cite", RECENT: b"recent"})
    _make_db(src, personal=False)
    _cite(src, CITED)
    return src, store, tmp_path / "share"


def _ro(path):
    return sqlite3.connect(str(path))


def _prices(root: Path) -> list[str]:
    """Fichiers de cours d'un partage ou d'un magasin."""
    return [f.removeprefix("store/") for f in _files(root) if f.endswith(".parquet")]


def _announce_everything(share: Path, store: Path) -> None:
    """Le partage tel qu'une version d'avant l'ADR 0041 le publiait : tout le magasin, annoncé par l'index et le manifeste."""
    manifest = json.loads((share / "manifest.json").read_text(encoding="utf-8"))
    for rel in (UNCITED, RECENT):
        target = share / "store" / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((store / rel).read_bytes())
        manifest["tree"][f"store/{rel}"] = {"size": target.stat().st_size}
    (share / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


def test_a_push_publishes_only_the_cited_versions(tmp_path, pc1):
    src, store, share = pc1
    manifest = _push(share, src, tmp_path, store_root=str(store))
    assert _prices(share) == [CITED]
    assert manifest["store"] == {"files": 1, "scope": "cited", "missing": ["snap_1"]}        # `snap_1` : run d'essai sans fichier
    assert list(json.loads((share / "store" / "_index.json").read_text(encoding="utf-8"))) == ["raw_VIX__abc"]


def test_an_old_share_that_announces_everything_brings_back_only_the_cited_versions(tmp_path, pc1):
    """Sinon la première fusion remettrait sur ce PC tout ce que la purge vient d'en retirer."""
    src, store, share = pc1
    _push(share, src, tmp_path, store_root=str(store))
    _announce_everything(share, store)
    result = _pull(share, tmp_path / "pc2.db", tmp_path)
    assert result["store_files"] == 1 and _prices(tmp_path / "pc2_store") == [CITED]


def test_a_merge_brings_the_cited_versions_too(tmp_path, pc1):
    src, store, share = pc1
    _push(share, src, tmp_path, store_root=str(store))
    _announce_everything(share, store)
    local = tmp_path / "pc2.db"
    _make_db(local, runs=("autre",), personal=False)
    result = sync.merge(str(share), db_path=str(local), store_root=str(tmp_path / "pc2_store"), models_dir=str(tmp_path / "m"),
                        backup_dir=str(tmp_path / "b"))
    assert result["store_files"] == 1
    assert _prices(tmp_path / "pc2_store") == [CITED]


def test_the_old_archive_layout_follows_the_same_rule(tmp_path, pc1):
    src, store, share = pc1
    _push(share, src, tmp_path, store_root=str(store), layout="zip")
    _pull(share, tmp_path / "pc2.db", tmp_path)
    assert _prices(tmp_path / "pc2_store") == [CITED]


# --------------------------------------------------------------------------- alléger le partage

def test_nothing_leaves_the_share_while_its_manifest_announces_it(tmp_path, pc1):
    src, store, share = pc1
    _push(share, src, tmp_path, store_root=str(store))
    _announce_everything(share, store)
    before = _files(share)
    conn = _ro(src)
    plan = price_share.plan(str(share), conn, now=NOW)
    assert set(plan.drop) == {UNCITED} and plan.announced == 1 and plan.files == 3 and plan.drop_bytes == len(b"pas cite")
    with pytest.raises(sync.SyncError, match="publication complète"):
        price_share.apply(str(share), conn, now=NOW)
    assert _files(share) == before

    _push(share, src, tmp_path, store_root=str(store))               # la publication suivante n'annonce plus que les versions citées
    assert price_share.apply(str(share), conn, now=NOW).removed == 1
    conn.close()
    assert _prices(share) == [CITED, RECENT]
    _pull(share, tmp_path / "pc2.db", tmp_path)                      # l'autre PC trouve tout ce que le manifeste annonce


def test_a_version_cited_only_by_a_packet_or_by_this_pc_stays(tmp_path, pc1):
    src, store, share = pc1
    _push(share, src, tmp_path, store_root=str(store))
    other = "snapshot=2026-08-21/raw_VIX__jkl.parquet"
    for rel in (UNCITED, other):
        (share / "store" / rel).parent.mkdir(parents=True, exist_ok=True)
        (share / "store" / rel).write_bytes(b"x")
    packet = share / "runs" / "PC2" / "000001.json"
    packet.parent.mkdir(parents=True)
    packet.write_text(json.dumps({"tree": {f"store/{UNCITED}": {"size": 1}, "models/a/b.joblib": {"size": 1}}}), encoding="utf-8")
    conn = _ro(src)
    assert set(price_share.plan(str(share), conn, now=NOW).drop) == {other}
    _cite(src, other)
    assert price_share.plan(str(share), conn, now=NOW).drop == {}

    packet.write_text('{"tree": {', encoding="utf-8")                # pas encore entièrement recopié par le Drive
    with pytest.raises(sync.SyncError, match="Lot illisible"):
        price_share.plan(str(share), conn, now=NOW)
    conn.close()


def test_the_command_shows_first_and_refuses_beside_a_worker(tmp_path, pc1, monkeypatch):
    from patrick.desktop import runtime

    src, store, share = pc1
    monkeypatch.setenv("PATRICK_DB_PATH", str(src))
    for name in ("worker_running", "nightly_running", "sync_running"):
        monkeypatch.setattr(runtime, name, lambda: False)
    run = lambda *a: CliRunner().invoke(cli.storage_app, ["prune-share", *a])
    assert run().exit_code == 1                                      # aucun dossier réglé
    _push(share, src, tmp_path, store_root=str(store))
    (share / "store" / UNCITED).parent.mkdir(parents=True)
    (share / "store" / UNCITED).write_bytes(b"x")
    before = _files(share)
    res = run("--folder", str(share))
    assert res.exit_code == 0 and "à retirer : 1 fichiers" in res.output and _files(share) == before
    monkeypatch.setattr(runtime, "worker_running", lambda: True)
    assert run("--folder", str(share), "--apply").exit_code == 2 and _files(share) == before
    monkeypatch.setattr(runtime, "worker_running", lambda: False)
    assert "Supprimé : 1 fichiers" in run("--folder", str(share), "--apply").output and _prices(share) == [CITED]
