"""Les fichiers de cours qui ont perdu leur ligne d'index la retrouvent, sans jamais passer pour la version la plus récente."""
from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from typer.testing import CliRunner

from patrick.data.store import DataStore, update_json
from patrick.storage import store_index

KEY = "raw_^VIX"


def _df(seed):
    return pd.DataFrame({"VIX": np.random.default_rng(seed).normal(20, 1, 30), "b": 1.0}, index=pd.bdate_range("2020-01-01", periods=30, name="Date"))


def _version(store, seed, day, key=KEY):
    """Enregistre une version comme si on était le `day` à midi (dossier, date du fichier, ligne d'index)."""
    stamp = datetime.fromisoformat(f"{day}T12:00:00+00:00")
    sid = store.save(key, _df(seed), meta={"pit_version": "v"})
    with update_json(store._index_path()) as idx:
        entry = next(e for e in idx[key]["snapshots"] if e["snapshot_id"] == sid)
        old, new = entry["path"], store._snapshot_path(key, day, entry["content_hash"])
        os.makedirs(os.path.dirname(new), exist_ok=True)
        os.replace(old, new)
        os.utime(new, (stamp.timestamp(),) * 2)
        entry.update(snapshot_id=f"{day}__{sid.split('__', 1)[1]}", path=new, created_at=stamp.isoformat())
        return entry["snapshot_id"]


def _lose(store, *snapshot_ids):
    """Retire les lignes, garde les fichiers ; renvoie les lignes perdues."""
    with update_json(store._index_path()) as idx:
        lost = {e["snapshot_id"]: e for v in idx.values() for e in v["snapshots"] if e["snapshot_id"] in snapshot_ids}
        for v in idx.values():
            v["snapshots"] = [e for e in v["snapshots"] if e["snapshot_id"] not in snapshot_ids]
    return lost


def _ids(store, key=KEY):
    return [e["snapshot_id"] for e in store.list_snapshots(key)]


def _index_bytes(store):
    return Path(store._index_path()).read_bytes()


@pytest.fixture
def store(tmp_path):
    return DataStore(root=str(tmp_path / "store"))


def test_a_lost_line_comes_back_at_its_place_with_its_fields(store):
    ids = [_version(store, i, f"2026-12-0{i}") for i in (1, 2, 3)]
    lost = _lose(store, ids[1])
    with pytest.raises(FileNotFoundError):
        store.load(KEY, snapshot_id=ids[1])

    out = store_index.repair(store)
    assert out.added == [ids[1]] and out.files == 3 and not (out.unreadable or out.unknown_key or out.before_last)
    assert _ids(store) == ids
    back = store.list_snapshots(KEY)[1]
    assert back.pop("recovered_at")
    expected = lost[ids[1]]
    expected.pop("pit_version")                                                # inconnue du fichier : jamais inventée
    assert back == expected
    pd.testing.assert_frame_equal(store.load(KEY, snapshot_id=ids[1]), _df(2), check_freq=False)


def test_the_latest_version_stays_the_latest_even_when_a_newer_file_comes_back(store):
    ids = [_version(store, i, f"2026-12-0{i}") for i in (1, 2, 3)]
    _lose(store, ids[2], ids[0])
    assert store.latest_snapshot_id(KEY) == ids[1]
    out = store_index.repair(store)
    assert store.latest_snapshot_id(KEY) == ids[1]
    assert _ids(store) == [ids[0], ids[2], ids[1]] and out.before_last == [ids[2]]


def test_in_an_unsorted_list_it_never_lands_after_a_newer_version(store):
    """Un contenu confirmé plus tard part en fin de liste : les listes réelles ne sont pas triées par date (501 clés sur 520)."""
    a, lost, c, d = (_version(store, i, f"2026-12-0{i}") for i in (1, 2, 3, 4))
    _lose(store, lost)
    with update_json(store._index_path()) as idx:
        s = idx[KEY]["snapshots"]
        idx[KEY]["snapshots"] = [s[1], s[0], s[2]]                             # c, a, d
    store_index.repair(store)
    assert _ids(store) == [lost, c, a, d]


def test_a_truncated_file_is_reported_and_never_listed(store):
    ids = [_version(store, i, f"2026-12-0{i}") for i in (1, 2)]
    path = _lose(store, ids[0])[ids[0]]["path"]
    with open(path, "r+b") as f:
        f.truncate(23)
    before = _index_bytes(store)
    out = store_index.repair(store)
    assert out.unreadable == [ids[0]] and out.added == [] and out.backup is None
    assert _index_bytes(store) == before


def test_a_file_whose_name_matches_no_key_is_reported(store):
    sid = _version(store, 1, "2026-12-01")
    path = store.list_snapshots(KEY)[0]["path"]
    os.replace(path, path.replace("raw_IDX_VIX", "raw_INCONNU"))
    out = store_index.repair(store)
    assert out.unknown_key == [sid.replace("raw_IDX_VIX", "raw_INCONNU")] and out.added == []


def test_a_copied_file_is_dated_by_its_folder_not_by_the_copy(store):
    ids = [_version(store, i, f"2026-12-0{i}") for i in (1, 2, 3)]
    path = _lose(store, ids[1])[ids[1]]["path"]
    os.utime(path, (datetime(2026, 12, 9, tzinfo=UTC).timestamp(),) * 2)       # recopié depuis l'autre PC une semaine plus tard
    store_index.repair(store)
    assert _ids(store) == ids
    assert store.list_snapshots(KEY)[1]["created_at"] == "2026-12-02T23:59:59+00:00"


def test_the_command_keeps_a_copy_of_the_old_index_and_the_dry_run_writes_nothing(store, monkeypatch):
    from patrick.storage import cli

    monkeypatch.setenv("PATRICK_STORE_ROOT", store.root)
    ids = [_version(store, i, f"2026-12-0{i}") for i in (1, 2)]
    _lose(store, ids[0])
    before = _index_bytes(store)

    res = CliRunner().invoke(cli.storage_app, ["repair-store-index", "--dry-run"])
    assert res.exit_code == 0 and "1 à réinscrire" in res.output
    assert _index_bytes(store) == before and _backups(store) == []

    res = CliRunner().invoke(cli.storage_app, ["repair-store-index"])
    assert res.exit_code == 0, res.output
    assert "1 réinscrite" in res.output and _ids(store) == ids
    (backup,) = _backups(store)
    assert Path(store.root, backup).read_bytes() == before
    assert json.loads(before) != store.info()


def _backups(store):
    return [f for f in os.listdir(store.root) if f.startswith("_index.avant-reparation-")]


# --------------------------------------------------------------------------
# Versions venues d'un autre PC (`adopt`)
# --------------------------------------------------------------------------

def _received(store, day, name, key=KEY):
    """Une version reçue : son fichier est déjà copié ici, sa ligne n'y est pas."""
    path = Path(store._snapshot_path(key, day, name))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"parquet")
    return {"snapshot_id": f"{day}__{path.stem}", "content_hash": name, "path": str(path), "created_at": f"{day}T12:00:00+00:00"}


def _ids(store, key=KEY):
    return [e["snapshot_id"] for e in store.info()[key]["snapshots"]]


def test_a_received_version_never_becomes_the_last_one(tmp_path):
    store = DataStore(str(tmp_path))
    mine = [_version(store, 1, "2026-12-01"), _version(store, 2, "2026-12-05")]
    old, between, newer = (_received(store, d, n) for d, n in (("2026-11-20", "a1"), ("2026-12-03", "b2"), ("2026-12-09", "c3")))
    assert store_index.adopt(store, {KEY: {"snapshots": [newer, old, between]}}) == 3
    assert _ids(store) == [old["snapshot_id"], mine[0], between["snapshot_id"], newer["snapshot_id"], mine[1]]
    assert store.latest_snapshot_id(KEY) == mine[1]


def test_a_key_unknown_here_keeps_the_received_order(tmp_path):
    store = DataStore(str(tmp_path))
    entries = [_received(store, d, n) for d, n in (("2026-11-20", "a1"), ("2026-12-09", "c3"), ("2026-12-03", "b2"))]
    assert store_index.adopt(store, {KEY: {"snapshots": entries}}) == 3
    assert _ids(store) == [e["snapshot_id"] for e in entries]


def test_nothing_to_adopt_leaves_the_index_file_alone(tmp_path, monkeypatch):
    store = DataStore(str(tmp_path))
    _version(store, 1, "2026-12-01")
    absent = {**_received(store, "2026-11-20", "a1"), "path": str(tmp_path / "jamais_copie.parquet")}
    monkeypatch.setattr(store_index, "update_json", lambda *_a, **_k: pytest.fail("index réécrit pour rien"))
    assert store_index.adopt(store, {KEY: {"snapshots": [*store.info()[KEY]["snapshots"], absent]}}) == 0
