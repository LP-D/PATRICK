"""Envoi des runs au fil de l'eau (`patrick.sync.packets`) : ce qu'un lot contient, ce qui attend, ce qui ne part qu'une fois, et ce que
devient un envoi coupé. Bases légères sous `tmp_path`, jamais la vraie."""
from __future__ import annotations

import gzip
import json
import sqlite3
from pathlib import Path

import pytest
from test_sync_merge import _q, _seed

from patrick.sync import core as sync
from patrick.sync import merge as sync_merge
from patrick.sync import packets
from patrick.sync import tree as sync_tree
from patrick.tracking import db as trackdb


def _finish(path: Path, runs: list[str], *, status: str = "done", job: str | None = "done", at: str = "-2 hours",
            error: str | None = None) -> None:
    """Termine des runs de `_seed` (créés « running ») ; `job` : statut du travail `job_<run>` qui les porte, None = run sans travail."""
    conn = trackdb.connect(str(path))
    with conn:
        for run_id in runs:
            if job is not None:
                conn.execute("INSERT INTO job (job_id, config_json, status, result_json) VALUES (?, '{}', ?, '{}') "
                             "ON CONFLICT(job_id) DO UPDATE SET status = excluded.status", (f"job_{run_id}", job))
            conn.execute("UPDATE run SET status = ?, error = ?, job_id = ?, finished_at = datetime('now', ?) WHERE run_id = ?",
                         (status, error, f"job_{run_id}" if job is not None else None, at, run_id))
    conn.close()


def _base(tmp_path: Path, runs: list[str], *, name: str = "local.db", **kw) -> Path:
    path = tmp_path / name
    _seed(path, runs, **kw)
    _finish(path, runs)
    return path


def _exec(path: Path, sql: str, *args) -> None:
    conn = trackdb.connect(str(path))
    with conn:
        conn.execute(sql, args)
    conn.close()


def _build(path: Path, shared: packets.Shared | None = None, **kw) -> tuple[packets.Packet | None, Path]:
    work = path.with_name("paquet.db")
    work.unlink(missing_ok=True)
    packet = packets.build(str(path), work, shared or packets.Shared(),
                           **{"models_roots": [], "store_root": str(path.with_name("store")), **kw})
    return packet, work


def _rows(path: Path, table: str, where: str = "") -> list[tuple]:
    return sorted(_q(path, f"SELECT * FROM {table} {where}"), key=repr)


# --------------------------------------------------------------------------
# Choix et construction
# --------------------------------------------------------------------------

def test_a_packet_holds_the_run_and_everything_attached_to_it(tmp_path):
    path = _base(tmp_path, ["a"], wealth="w1")
    _exec(path, "UPDATE trial SET artifact_path = 'runs/' || run_id || '/' || algo || '.joblib'")     # un chemin complet ne part pas tel quel
    _exec(path, "INSERT INTO data_quality_issue (snapshot_id, series, reason, detail) VALUES ('snap_1', 'X', 'trou', 'd')")
    _exec(path, "INSERT INTO run_placebo (run_id, variant, metric, value) VALUES ('a', 'lag_5', 'AUC', 0.5)")
    _exec(path, "INSERT INTO vol_model_cache (snapshot_id, ticker, model, fit_end_idx, test_end_idx, data_hash, result_json) "
                "VALUES ('snap_1', 'X', 'garch', 1, 2, 'h', '{}')")
    _exec(path, "INSERT INTO worker_heartbeat (id, pid, updated_at) VALUES (1, 4242, '2026-12-13')")

    packet, work = _build(path)

    assert packet.selection.runs == ["a"] and packet.selection.jobs == ["job_a"]
    conn = sqlite3.connect(work)
    tables = [n for (n,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")]
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    conn.close()
    for table in tables:
        kind = sync_merge.table_class(table)
        if kind in ("core", "run", "trial", "register"):
            assert _rows(work, table) == _rows(path, table), table
        elif table != "schema_version":
            assert _rows(work, table) == [], table
    assert packet.meta["rows"]["prediction"] == 6 and packet.meta["rows"]["run_placebo"] == 1


def test_a_run_waits_for_the_end_of_its_job(tmp_path):
    """« done » est écrit avant le duel des champions, qui peut encore supprimer le run : seul un `job` fini le libère."""
    path = _base(tmp_path, ["fini", "en_duel"])
    _finish(path, ["en_duel"], job="running")
    assert _build(path)[0].selection.runs == ["fini"]
    _finish(path, ["en_duel"], job="error", status="failed")
    assert sorted(_build(path)[0].selection.runs) == ["en_duel", "fini"]


def test_a_run_without_a_job_waits_one_hour(tmp_path):
    path = _base(tmp_path, ["ancien", "recent"])
    _finish(path, ["ancien"], job=None, at="-61 minutes")
    _finish(path, ["recent"], job=None, at="-10 minutes")
    assert _build(path)[0].selection.runs == ["ancien"]


def test_an_unfinished_run_never_leaves(tmp_path):
    path = tmp_path / "local.db"
    _seed(path, ["en_cours"])
    packet, work = _build(path)
    assert packet.selection.runs == [] and _rows(work, "run") == []        # seul le registre des essais a du neuf


def test_a_finished_job_without_a_run_travels_alone(tmp_path):
    """Un entraînement par renforcement n'a pas de ligne `run` : son résultat est dans `job.result_json`."""
    path = _base(tmp_path, ["a"])
    _exec(path, "INSERT INTO job (job_id, config_json, status, result_json) VALUES ('rl_1', '{\"rl\": {}}', 'done', '{\"sharpe\": 1}')")
    _exec(path, "INSERT INTO job (job_id, config_json, status) VALUES ('rl_2', '{}', 'running')")
    shared = packets.Shared()
    first, _ = _build(path, shared)
    assert (first.selection.runs, first.selection.jobs) == (["a"], ["job_a"])
    shared.add(first.meta)
    second, work = _build(path, shared)
    assert (second.selection.runs, second.selection.jobs) == ([], ["rl_1"])
    assert _q(work, "SELECT job_id, result_json FROM job") == [("rl_1", '{"sharpe": 1}')]


def test_published_runs_are_left_out_and_a_batch_holds_at_most_fifty(tmp_path):
    path = tmp_path / "local.db"
    conn = trackdb.connect(str(path))
    trackdb.upsert_snapshot(conn, "s", "h", 1, 1, "api")
    runs = [f"r{i:03d}" for i in range(120)]
    for run_id in runs:
        trackdb.create_run(conn, run_id, "T", 5, "s", "{}", "cfg", "sha", 42)
    conn.close()
    _finish(path, runs, job=None)
    shared, sizes, sent = packets.Shared(), [], []
    while (packet := _build(path, shared)[0]) is not None:
        sizes.append(len(packet.selection.runs))
        sent += packet.selection.runs
        shared.add(packet.meta)
    assert sizes == [50, 50, 20] and sorted(sent) == runs


def test_a_champion_promoted_after_its_run_left_is_announced_once(tmp_path):
    path = _base(tmp_path, ["a", "b"])
    shared = packets.Shared()
    first, _ = _build(path, shared)
    assert first.selection.champions == []
    shared.add(first.meta)
    shared.marks, shared.last_at = first.meta["marks"], "2026-12-13T00:00:00+00:00"
    _exec(path, "INSERT INTO champion (target, horizon, run_id, trial_id, promoted_at, reason, holdout_f1_dir) "
                "SELECT 'T_a', 5, 'a', trial_id, '2026-12-13 08:00:00', 'duel', 0.61 FROM trial WHERE run_id = 'a' AND is_best = 1")
    second, work = _build(path, shared)
    assert second.selection.runs == []
    assert second.meta["champions"] == [{"target": "T_a", "horizon": 5, "run_id": "a", "promoted_at": "2026-12-13 08:00:00",
                                         "reason": "duel", "holdout_f1_dir": 0.61}]
    assert _rows(work, "champion") == []                                   # la table du lot pointerait vers un run absent
    shared.add(second.meta)
    assert _build(path, shared)[0] is None


def test_a_champion_waits_for_its_run(tmp_path):
    path = _base(tmp_path, ["a"], champion_at="2026-12-13 08:00:00")
    _finish(path, ["a"], job="running")
    assert _build(path)[0].selection.champions == []
    _finish(path, ["a"])
    assert [c["run_id"] for c in _build(path)[0].selection.champions] == ["a"]


def test_registers_resume_after_the_mark_and_restart_when_the_base_was_replaced(tmp_path):
    path = _base(tmp_path, ["a", "b"])
    shared = packets.Shared()
    first, work = _build(path, shared)
    assert len(_rows(work, "trial_registry")) == 2
    assert first.meta["marks"]["trial_registry"] == [2, "2026-10-01 00:00:00"]
    shared.add(first.meta)
    shared.marks = first.meta["marks"]
    _exec(path, "INSERT INTO trial_registry (target, horizon, source, n_trials) VALUES ('T_z', 5, 'optuna', 9)")
    second, work = _build(path, shared)
    assert _q(work, "SELECT registry_id, target FROM trial_registry") == [(3, "T_z")]
    assert second.meta["marks"]["trial_registry"][0] == 3

    _exec(path, "UPDATE trial_registry SET recorded_at = '2026-11-11 11:11:11' WHERE registry_id = 2")     # autre base, mêmes numéros
    assert len(_rows(_build(path, shared)[1], "trial_registry")) == 3


def test_registers_alone_leave_once_a_day(tmp_path):
    path = _base(tmp_path, ["a"])
    shared = packets.Shared()
    shared.add(_build(path, shared)[0].meta)
    shared.last_at = sync.datetime.now(sync.UTC).isoformat()
    assert _build(path, shared)[0] is None
    shared.last_at = "2026-12-01T00:00:00+00:00"
    assert list(_build(path, shared)[0].selection.registers) == ["trial_registry"]


def test_a_long_register_leaves_in_several_packets_without_losing_a_row(tmp_path, monkeypatch):
    path = _base(tmp_path, ["a"])
    for i in range(6):
        _exec(path, "INSERT INTO trial_registry (target, horizon, source, n_trials) VALUES (?, 5, 'optuna', 1)", f"T{i}")
    monkeypatch.setattr(packets, "MAX_REGISTER_ROWS", 3)
    shared, sent = packets.Shared(), []
    while (packet := _build(path, shared)[0]) is not None:
        sent.append([i for (i,) in _q(path.with_name("paquet.db"), "SELECT registry_id FROM trial_registry ORDER BY 1")])
        shared.add(packet.meta)
        shared.marks, shared.last_at = packet.meta["marks"], sync.datetime.now(sync.UTC).isoformat()
    assert sent == [[1, 2, 3], [4, 5, 6]]                                   # la 7e, seule, attend un run ou le lendemain
    shared.last_at = "2026-12-01T00:00:00+00:00"
    _build(path, shared)
    assert _q(path.with_name("paquet.db"), "SELECT registry_id FROM trial_registry") == [(7,)]


def test_the_journal_of_the_other_pc_is_not_sent_back(tmp_path):
    path = _base(tmp_path, ["a"])
    for entry, origin in (("mien", None), ("autre", "import")):
        _exec(path, "INSERT INTO prediction_journal (recorded_at, kind, target, horizon, signal_date, prev_hash, entry_hash, imported_from) "
                    "VALUES ('2026-12-13', 'signal', 'T', 1, '2026-12-13', 'p', ?, ?)", entry, origin)
    packet, work = _build(path)
    assert _q(work, "SELECT entry_hash FROM prediction_journal") == [("mien",)]
    assert packet.meta["marks"]["prediction_journal"] == [1, "mien"]


def test_a_model_is_renamed_by_content_and_no_local_path_leaves(tmp_path):
    path = _base(tmp_path, ["a"])
    model = tmp_path / "runs" / "a.joblib"
    model.parent.mkdir()
    model.write_bytes(b"modele")
    model.with_name("a_meta.json").write_text("{}", encoding="utf-8")
    _exec(path, "UPDATE trial SET artifact_path = CASE is_best WHEN 1 THEN ? END", str(model))
    packet, work = _build(path)
    arc = f"models/{sync_tree.sha256_file(model)[:16]}/a.joblib"
    assert packet.files == [(model, arc), (model.with_name("a_meta.json"), arc.replace("a.joblib", "a_meta.json"))]
    assert _q(work, "SELECT artifact_path FROM trial WHERE artifact_path IS NOT NULL") == [(arc,)]
    assert packet.meta["models"] == {"included": 1, "missing": []}


def test_a_username_in_a_config_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(sync.Path, "home", classmethod(lambda cls: Path("C:/Users/dupont42")))
    path = _base(tmp_path, ["a", "b"])
    _finish(path, ["a"], status="failed", error=r"PermissionError: C:\Users\dupont42\x")
    _, work = _build(path)                                                 # un message d'erreur est nettoyé, pas refusé
    assert "dupont42" not in _q(work, "SELECT error FROM run WHERE run_id = 'a'")[0][0]
    _exec(path, "UPDATE run SET config_json = ? WHERE run_id = 'b'", json.dumps({"dir": "C:/Users/dupont42/runs"}))
    with pytest.raises(packets.PacketRefused) as refused:
        _build(path)
    assert refused.value.tables == {"run"} and sorted(refused.value.selection.runs) == ["a", "b"]


def test_only_the_price_file_cited_by_the_run_is_listed(tmp_path):
    path = _base(tmp_path, ["a"], snapshot="2026-12-11__raw_X__aaa")
    store = tmp_path / "store"
    entries = []
    for day, digest in (("2026-12-11", "aaa"), ("2026-12-12", "bbb")):
        file = store / f"snapshot={day}" / f"raw_X__{digest}.parquet"
        file.parent.mkdir(parents=True)
        file.write_bytes(digest.encode())
        entries.append({"snapshot_id": f"{day}__raw_X__{digest}", "path": str(file), "rows": 3})
    (store / "_index.json").write_text(json.dumps({"raw_X": {"snapshots": entries}}), encoding="utf-8")
    packet, _ = _build(path)
    rel = "snapshot=2026-12-11/raw_X__aaa.parquet"
    assert packet.files == [(store / rel, f"store/{rel}")]
    assert packet.meta["store_index"] == {"raw_X": {"snapshots": [{**entries[0], "path": rel}]}}
    assert packet.meta["store"] == {"files": 1, "missing": []}
    (store / "_index.json").write_text("{}", encoding="utf-8")             # ligne d'index perdue : le fichier part quand même
    packet, _ = _build(path)
    assert (packet.files, packet.meta["store_index"]) == ([(store / rel, f"store/{rel}")], {})
    (store / rel).unlink()
    assert _build(path)[0].meta["store"] == {"files": 0, "missing": ["2026-12-11__raw_X__aaa"]}


# --------------------------------------------------------------------------
# Envoi sur le partage
# --------------------------------------------------------------------------

class PC:
    """Un PC : sa base, son état (`PATRICK_SETTINGS_PATH`), son nom sur le partage."""

    def __init__(self, tmp_path: Path, name: str, monkeypatch, *, packets_on: bool = True):
        self.name, self.monkeypatch, self.packets_on = name, monkeypatch, packets_on
        self.dir = tmp_path / name
        self.dir.mkdir()
        self.db = self.dir / "patrick.db"

    def seed(self, runs: list[str], **kw) -> PC:
        _base(self.dir, runs, name="patrick.db", **{"snapshot": f"snap_{self.name}", **kw})
        return self

    def use(self) -> PC:
        self.monkeypatch.setenv("PATRICK_SETTINGS_PATH", str(self.dir / "settings.json"))
        sync.settings_mod.save({sync.KEY_PC_NAME: self.name, sync.KEY_MIN_PUSH_HOURS: 0, packets.KEY_SYNC_PACKETS: self.packets_on})
        return self

    def auto(self, share: Path, only: str | None = "push") -> dict:
        self.use()
        return sync.auto(str(share), only=only, db_path=str(self.db), store_root=str(self.dir / "store"), models_roots=[],
                         models_dir=str(self.dir / "models"), backup_dir=str(self.dir / "backups"))

    def train(self) -> PC:
        """Un entraînement en cours : la publication complète attend."""
        _exec(self.db, "INSERT INTO job (job_id, config_json, status) VALUES ('en_cours', '{}', 'running')")
        return self


@pytest.fixture
def share(tmp_path):
    folder = tmp_path / "share"
    folder.mkdir()
    return folder


@pytest.fixture
def pc1(tmp_path, monkeypatch):
    return PC(tmp_path, "pc1", monkeypatch)


@pytest.fixture
def pc2(tmp_path, monkeypatch):
    return PC(tmp_path, "pc2", monkeypatch)


def _sent(share: Path, pc: str = "pc1") -> dict[int, dict]:
    return {int(p.stem): json.loads(p.read_text(encoding="utf-8")) for p in sorted((share / "runs" / pc).glob("??????.json"))}


def _unpack(share: Path, meta: dict, dest: Path) -> Path:
    gz = share / "runs" / meta["pc"] / f"{meta['number']:06d}.db.gz"
    assert (gz.stat().st_size, sync_tree.sha256_file(gz)) == (meta["size"], meta["sha256"])
    dest.write_bytes(gzip.decompress(gz.read_bytes()))
    return dest


def _said(out: dict, text: str) -> bool:
    return any(text in line for line in out["actions"] + out["skipped"])


def test_auto_sends_finished_runs_while_a_training_is_running(pc1, share, tmp_path):
    pc1.seed(["a", "b"]).train()
    out = pc1.auto(share)
    assert _said(out, "publication reportée : un entraînement est en cours")
    assert _said(out, "envoi au fil de l'eau : 2 run(s) en 1 lot(s)")
    meta = _sent(share)[1]
    assert (meta["format"], meta["pc"], meta["runs"]) == (1, "pc1", ["a", "b"])
    assert _q(_unpack(share, meta, tmp_path / "recu.db"), "SELECT run_id FROM run ORDER BY 1") == [("a",), ("b",)]


def test_nothing_is_sent_when_the_setting_is_off(tmp_path, monkeypatch, share):
    pc = PC(tmp_path, "pc1", monkeypatch, packets_on=False).seed(["a"]).train()
    out = pc.auto(share)
    assert not (share / "runs").exists() and not _said(out, "envoi")


def test_the_setting_is_off_by_default():
    assert packets.enabled() is False


def test_a_second_pass_sends_nothing_and_a_new_run_leaves_alone(pc1, share):
    pc1.seed(["a"]).train()
    pc1.auto(share)
    assert not _said(pc1.auto(share), "envoi")
    _seed(pc1.db, ["b"], snapshot="snap_pc1")
    _finish(pc1.db, ["b"])
    pc1.auto(share)
    assert {n: m["runs"] for n, m in _sent(share).items()} == {1: ["a"], 2: ["b"]}


def test_losing_the_local_state_sends_nothing_twice(pc1, share):
    pc1.seed(["a"]).train()
    pc1.auto(share)
    for name in (packets.CACHE_NAME, sync.STATE_NAME):
        (pc1.dir / name).unlink(missing_ok=True)
    assert not _said(pc1.auto(share), "envoi")


def test_runs_of_the_full_publication_and_of_the_other_pc_are_not_sent_again(tmp_path, monkeypatch, share, pc2):
    complet = PC(tmp_path, "pc1", monkeypatch, packets_on=False).seed(["publie"], champion_at="2026-11-01 00:00:00")
    complet.auto(share)
    assert (share / "manifest.json").exists()
    pc2.seed(["de_pc2"]).train().auto(share)
    _seed(complet.db, ["de_pc2", "nouveau"], snapshot="snap_pc1")           # `de_pc2` : déjà reçu de l'autre PC
    _finish(complet.db, ["de_pc2", "nouveau"])
    complet.packets_on = True
    complet.train().auto(share)
    assert [(m["runs"], m["champions"]) for m in _sent(share).values()] == [(["nouveau"], [])]


def test_a_full_publication_still_being_copied_does_not_stop_the_send_once_it_was_read(tmp_path, monkeypatch, share):
    pc = PC(tmp_path, "pc1", monkeypatch, packets_on=False).seed(["publie"])
    pc.auto(share)
    pc.packets_on = True
    base = share / "db" / "patrick.db"
    whole = base.read_bytes()
    base.write_bytes(whole[:-4096])
    assert _said(pc.train().auto(share), "pas encore entièrement recopiée") and _sent(share) == {}
    base.write_bytes(whole)
    pc.auto(share)                                                         # lue une fois : la liste est gardée
    base.write_bytes(b"x" * 10)
    manifest = json.loads((share / "manifest.json").read_text(encoding="utf-8"))
    manifest["files"]["db/patrick.db"]["sha256"] = "autre"
    (share / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    _seed(pc.db, ["nouveau"], snapshot="snap_pc1")
    _finish(pc.db, ["nouveau"])
    pc.auto(share)
    assert [m["runs"] for m in _sent(share).values() if m["runs"]] == [["nouveau"]]


def test_a_send_cut_before_the_json_starts_again_under_the_next_number(pc1, share, monkeypatch):
    pc1.seed(["a"]).train()
    real = Path.write_text
    monkeypatch.setattr(Path, "write_text", lambda self, *a, **kw: (_ for _ in ()).throw(OSError("coupure"))
                        if self.name == "000001.json" else real(self, *a, **kw))
    assert _said(pc1.auto(share), "envoi des runs : coupure")
    cut = (share / "runs" / "pc1" / "000001.db.gz").read_bytes()
    monkeypatch.setattr(Path, "write_text", real)
    pc1.auto(share)
    assert {n: m["runs"] for n, m in _sent(share).items()} == {2: ["a"]}
    assert (share / "runs" / "pc1" / "000001.db.gz").read_bytes() == cut


def test_a_json_cut_in_the_middle_does_not_count_as_sent(pc1, share):
    pc1.seed(["a"]).train()
    (share / "runs" / "pc1").mkdir(parents=True)
    (share / "runs" / "pc1" / "000001.json").write_text('{"runs": ["a"', encoding="utf-8")
    pc1.auto(share)
    assert json.loads((share / "runs" / "pc1" / "000002.json").read_text(encoding="utf-8"))["runs"] == ["a"]


def test_an_unreadable_packet_of_another_pc_is_ignored_but_ours_postpones_the_send(pc1, share, monkeypatch):
    pc1.seed(["a"]).train()
    pc1.auto(share)
    (share / "runs" / "pc2").mkdir()
    (share / "runs" / "pc2" / "000001.json").write_text("{}", encoding="utf-8")
    (pc1.dir / packets.CACHE_NAME).unlink()
    _seed(pc1.db, ["b"], snapshot="snap_pc1")
    _finish(pc1.db, ["b"])
    real, blocked = Path.read_text, "pc1"
    monkeypatch.setattr(Path, "read_text", lambda self, *a, **kw: (_ for _ in ()).throw(PermissionError("occupé"))
                        if self.parent.name == blocked and self.stem == "000001" else real(self, *a, **kw))
    assert _said(pc1.auto(share), "illisible pour l'instant")
    blocked = "pc2"
    pc1.auto(share)
    monkeypatch.setattr(Path, "read_text", real)
    assert _sent(share)[2]["runs"] == ["b"]


def test_a_conflict_copy_made_by_the_sharing_service_is_not_a_packet(pc1, share):
    pc1.seed(["a"]).train()
    (share / "runs" / "pc2").mkdir(parents=True)
    (share / "runs" / "pc2" / "000001 (1).json").write_text(json.dumps(
        {"runs": ["a"], "jobs": [], "champions": [], "marks": {}, "created_at": "2026-12-13T00:00:00+00:00"}), encoding="utf-8")
    pc1.auto(share)
    assert _sent(share)[1]["runs"] == ["a"]


def test_the_price_file_and_the_model_of_a_run_are_copied_once(pc1, share):
    pc1.seed(["a"], snapshot="2026-12-11__raw_X__aaa").train()
    model = pc1.dir / "a.joblib"
    model.write_bytes(b"modele")
    _exec(pc1.db, "UPDATE trial SET artifact_path = CASE is_best WHEN 1 THEN ? END", str(model))
    file = pc1.dir / "store" / "snapshot=2026-12-11" / "raw_X__aaa.parquet"
    file.parent.mkdir(parents=True)
    file.write_bytes(b"cours")
    file.with_name("raw_X__bbb.parquet").write_bytes(b"pas cite")
    (pc1.dir / "store" / "_index.json").write_text(json.dumps({"raw_X": {"snapshots": [
        {"snapshot_id": "2026-12-11__raw_X__aaa", "path": str(file)}]}}), encoding="utf-8")
    pc1.auto(share)
    meta = _sent(share)[1]
    arc = f"models/{sync_tree.sha256_file(model)[:16]}/a.joblib"
    assert meta["tree"] == {arc: {"size": 6}, "store/snapshot=2026-12-11/raw_X__aaa.parquet": {"size": 5}}
    assert (share / arc).read_bytes() == b"modele"
    assert [p.name for p in (share / "store").rglob("*.parquet")] == ["raw_X__aaa.parquet"]


def test_a_nearly_full_share_stops_the_send_but_not_the_rest(pc1, share, monkeypatch):
    pc1.seed(["a"], wealth="w1").train()
    real = sync._free_bytes
    monkeypatch.setattr(sync, "_free_bytes", lambda p: 1 << 30 if str(p).startswith(str(share)) else real(p))
    out = pc1.auto(share)
    assert _said(out, "envoi des runs : Disque presque plein") and _sent(share) == {}
    assert (share / "wealth-pc1.json").exists()
    monkeypatch.setattr(sync, "_free_bytes", real)
    pc1.auto(share)
    assert [m["runs"] for m in _sent(share).values()] == [["a"]]


def test_two_passes_at_once_do_not_write_the_same_packet(pc1, share):
    pc1.seed(["a"]).train().use()
    with sync.exchange_lock():
        assert _said(pc1.auto(share), "envoi des runs : une autre synchronisation est en cours")
    assert _sent(share) == {}


def test_one_faulty_run_does_not_block_the_others(pc1, share, monkeypatch):
    monkeypatch.setattr(sync.Path, "home", classmethod(lambda cls: Path("C:/Users/dupont42")))
    runs = [f"r{i}" for i in range(7)]
    pc1.seed(runs).train()
    _exec(pc1.db, "UPDATE run SET config_json = ? WHERE run_id = 'r4'", json.dumps({"dir": "C:/Users/dupont42/runs"}))
    out = pc1.auto(share)
    assert sorted(r for m in _sent(share).values() for r in m["runs"]) == sorted(set(runs) - {"r4"})
    assert _said(out, "laissé de côté : r4")
    assert "job_r4" not in {j for m in _sent(share).values() for j in m["jobs"]}          # son travail l'attend
    _exec(pc1.db, "UPDATE run SET config_json = '{}' WHERE run_id = 'r4'")
    pc1.auto(share)
    last = _sent(share)[max(_sent(share))]
    assert (last["runs"], last["jobs"]) == (["r4"], ["job_r4"])


def test_a_failed_full_publication_does_not_hold_the_runs_back(pc1, share, monkeypatch):
    pc1.seed(["a"])
    monkeypatch.setattr(sync, "push", lambda *a, **kw: (_ for _ in ()).throw(sync.SyncError("refus")))
    with pytest.raises(sync.SyncError):
        pc1.auto(share)
    assert _sent(share)[1]["runs"] == ["a"]


def test_a_packet_merges_into_the_other_pc(pc1, pc2, share, tmp_path):
    """Les numéros d'essai des deux PC se chevauchent : après fusion, chaque run garde ses prédictions et ses métriques."""
    pc1.seed(["a", "b"]).train().auto(share)
    pc2.seed(["c"])
    received = _unpack(share, _sent(share)[1], tmp_path / "recu.db")
    detail = ("SELECT t.run_id, t.algo, p.ts, p.y_pred, f.metric, f.value FROM trial t JOIN prediction p USING (trial_id) "
              "JOIN fold_metric f USING (trial_id) WHERE t.run_id IN ('a', 'b') ORDER BY 1, 2, 3")
    report = sync_merge.merge_databases(str(pc2.db), str(received))
    assert report["new_run_ids"] == ["a", "b"] and report["trial_offset"] == 2
    assert _q(pc2.db, detail) == _q(pc1.db, detail) != []
    before = _rows(pc2.db, "trial_registry")
    assert sync_merge.merge_databases(str(pc2.db), str(received))["new_runs"] == 0         # rejoué : rien ne change
    assert _rows(pc2.db, "trial_registry") == before


def test_status_counts_the_waiting_runs(pc1, share):
    pc1.seed(["a", "b"]).train().use()
    assert packets.status(str(share), str(pc1.db)) == {"enabled": True, "waiting_runs": 2, "last_number": 0, "last_at": None}
    pc1.auto(share)
    after = packets.status(str(share), str(pc1.db))
    assert (after["waiting_runs"], after["last_number"], after["last_at"]) == (0, 1, _sent(share)[1]["created_at"])
