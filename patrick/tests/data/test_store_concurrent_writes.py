"""Deux programmes qui enregistrent en même temps dans le magasin de cours ne perdent plus de ligne d'index.

Mesuré le 13/12/2026 sur la vraie base : 3 092 fichiers parquet sur 105 928 sans ligne dans `_index.json`. `save` relisait l'index, écrivait le
parquet (plusieurs secondes) puis réécrivait l'index en entier, sans verrou : la ligne ajoutée entre-temps par un autre processus
disparaissait. Un run qui citait cette version se rabattait en silence sur la plus récente."""
from __future__ import annotations

import json
import subprocess
import sys
import textwrap
import threading

import numpy as np
import pandas as pd
import pytest
from lock_support import Holder

from patrick.data import store as store_mod
from patrick.data.store import DataStore
from patrick.sync import core as sync


def _df(seed=0, n=20):
    return pd.DataFrame({"x": np.random.default_rng(seed).normal(0, 1, n)}, index=pd.bdate_range("2020-01-01", periods=n))


def _unlisted(root) -> set[str]:
    """Fichiers parquet du magasin qui n'ont pas de ligne dans l'index."""
    index = json.loads((root / "_index.json").read_text(encoding="utf-8"))
    listed = {e["path"] for v in index.values() for e in v["snapshots"]}
    return {str(p) for p in root.glob("snapshot=*/*.parquet")} - listed


def test_a_save_made_by_another_program_during_ours_keeps_its_line(tmp_path, monkeypatch):
    """Le cas le plus fréquent : l'autre programme enregistre pendant que nous écrivons notre parquet."""
    real = DataStore._write_parquet
    other_done = []

    def write_while_the_other_saves(df, path):
        if not other_done:
            other_done.append(True)
            DataStore(root=str(tmp_path)).save("other", _df(1))
        real(df, path)

    monkeypatch.setattr(DataStore, "_write_parquet", staticmethod(write_while_the_other_saves))
    store = DataStore(root=str(tmp_path))
    store.save("ours", _df(0))
    assert store.exists("ours") and store.exists("other")
    assert _unlisted(tmp_path) == set()


WRITER = textwrap.dedent("""
    import sys
    import numpy as np, pandas as pd
    from patrick.data.store import DataStore
    root, name, n = sys.argv[1], sys.argv[2], int(sys.argv[3])
    store = DataStore(root=root)
    print("ready", flush=True)
    sys.stdin.readline()                # départ donné aux deux processus en même temps
    for i in range(n):
        df = pd.DataFrame({"x": np.arange(5.0) + i}, index=pd.bdate_range("2020-01-01", periods=5))
        store.save(f"{name}{i}", df)
        store.record_series_observations({f"{name}{i}": "2026-01-02"}, source="yfinance")
""")


def test_two_processes_saving_together_lose_nothing(tmp_path):
    n = 25
    procs = [subprocess.Popen([sys.executable, "-c", WRITER, str(tmp_path), name, str(n)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
             for name in ("a", "b")]
    for p in procs:
        assert p.stdout.readline().strip() == "ready"
    for p in procs:
        p.stdin.write("go\n")
        p.stdin.flush()
    assert [p.wait(timeout=120) for p in procs] == [0, 0]
    expected = {f"{name}{i}" for name in ("a", "b") for i in range(n)}
    store = DataStore(root=str(tmp_path))
    assert set(store.info()) == expected
    assert set(store._read_series_index()) == expected


def _merge(root, store):
    entry = {"snapshot_id": "2026-08-19__raw_VIX__abc", "path": "snapshot=2026-08-19/raw_VIX__abc.parquet", "content_hash": "abc"}
    sync._merge_store_indexes(root, {"raw_VIX": {"snapshots": [entry]}}, {"VIX": {"date_max": "2026-08-18"}})


WRITES = {
    "save": ("_index.json", lambda root, store: store.save("raw_VIX", _df())),
    "observations": ("_series_observations.json", lambda root, store: store.record_series_observations({"VIX": "2026-08-18"}, source="yfinance")),
    "provider_bars": ("_provider_bars.json",
                      lambda root, store: store.record_provider_bars("VIX", pd.Series([15.0], index=[pd.Timestamp("2026-08-18")]))),
    "sync_index": ("_index.json", _merge),
    "sync_series": ("_series_observations.json", _merge),
}


@pytest.mark.parametrize("name", WRITES)
def test_every_writer_waits_for_the_program_that_holds_the_file(tmp_path, name):
    file, write = WRITES[name]
    store = DataStore(root=str(tmp_path))
    (tmp_path / "snapshot=2026-08-19").mkdir()
    (tmp_path / "snapshot=2026-08-19" / "raw_VIX__abc.parquet").write_bytes(b"parquet")
    thread = threading.Thread(target=write, args=(tmp_path, store), daemon=True)
    with Holder(tmp_path / f"{file}.lock"):
        thread.start()
        thread.join(timeout=1.0)
        assert thread.is_alive() and not (tmp_path / file).exists()          # rien d'écrit tant que l'autre tient le verrou
    thread.join(timeout=30)
    assert not thread.is_alive() and "VIX" in (tmp_path / file).read_text(encoding="utf-8")


def test_the_parquet_is_written_without_holding_the_lock(tmp_path, monkeypatch):
    """L'écriture du parquet est la partie lente (disque mécanique) : les autres programmes ne doivent pas l'attendre."""
    from patrick.system.interprocess_lock import file_lock

    real = DataStore._write_parquet
    free = []

    def probe(df, path):
        with file_lock(tmp_path / "_index.json.lock"):                       # un seul essai : lève LockTimeout si `save` le tient
            free.append(True)
        real(df, path)

    monkeypatch.setattr(DataStore, "_write_parquet", staticmethod(probe))
    DataStore(root=str(tmp_path)).save("k", _df())
    assert free == [True]


def test_a_failed_update_leaves_the_file_as_it_was(tmp_path):
    path = tmp_path / "_index.json"
    path.write_text('{"a": 1}', encoding="utf-8")
    with pytest.raises(RuntimeError), store_mod.update_json(str(path)) as data:
        data["b"] = 2
        raise RuntimeError("interrompu")
    assert json.loads(path.read_text(encoding="utf-8")) == {"a": 1}
    assert list(tmp_path.glob("*.tmp")) == []


def test_saving_again_a_content_known_twice_moves_the_most_recent_of_the_two(tmp_path):
    """Une version retrouvée par la réparation peut avoir le même contenu qu'une version plus récente : c'est la plus récente qu'on confirme."""
    store = DataStore(root=str(tmp_path))
    recent = store.save("k", _df())
    with store_mod.update_json(store._index_path()) as idx:
        entry = idx["k"]["snapshots"][0]
        idx["k"]["snapshots"].insert(0, {**entry, "snapshot_id": "2020-01-01__k__ancien"})
    assert store.save("k", _df(), meta={"pit_version": "v"}) == recent
    assert store.latest_snapshot_id("k") == recent
