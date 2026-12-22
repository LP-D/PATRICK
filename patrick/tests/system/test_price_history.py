"""Purge de l'historique des cours (ADR 0041) : ce que la règle garde, et une suppression qui ne laisse jamais une ligne sans fichier."""
from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from typer.testing import CliRunner

from patrick.core import settings
from patrick.data.store import DataStore, snapshot_rel, update_json
from patrick.storage import cli, price_history
from patrick.tracking import db as trackdb

KEY = "raw_AAPL"
NOW = datetime(2026, 12, 14, 12, tzinfo=UTC)


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_STORE_ROOT", str(tmp_path / "store"))
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "patrick.db"))
    return DataStore()


@pytest.fixture
def conn(store):
    c = trackdb.connect(os.environ["PATRICK_DB_PATH"])
    yield c
    c.close()


def _version(store, day, *, key=KEY, date_max=None, cols=2, pit="v7"):
    """Une version comme si on l'avait écrite le `day` à midi, avec des données jusqu'à `date_max`."""
    end = pd.Timestamp(date_max or day)
    seed = abs(hash((key, day, str(end), cols, pit))) % 2**32
    df = pd.DataFrame(np.random.default_rng(seed).normal(100, 1, (20, cols)), columns=[f"c{i}" for i in range(cols)],
                      index=pd.date_range(end=end, periods=20, name="Date"))
    sid = store.save(key, df, meta={"pit_version": pit})
    with update_json(store._index_path()) as idx:
        entry = idx[key]["snapshots"][-1]
        new = store._snapshot_path(key, day, entry["content_hash"])
        os.makedirs(os.path.dirname(new), exist_ok=True)
        os.replace(entry["path"], new)
        entry.pop("confirmed_at", None)
        entry.update(snapshot_id=f"{day}__{sid.split('__', 1)[1]}", path=new, created_at=f"{day}T12:00:00+00:00")
        return entry["snapshot_id"]


def _day(days_ago):
    return (NOW - timedelta(days=days_ago)).date().isoformat()


def _run(conn, run_id, snapshot_id, target="AAPL"):
    trackdb.upsert_snapshot(conn, snapshot_id, "h", None, None, None)
    trackdb.create_run(conn, run_id, target, 5, snapshot_id, "{}", "h", "sha", 0)


def _ids(store, key=KEY):
    return [e["snapshot_id"] for e in store.list_snapshots(key)]


def _files(store):
    return sorted(p.relative_to(store.root).as_posix() for p in Path(store.root).glob("snapshot=*/*.parquet"))


def _state(store):
    return _files(store), Path(store._index_path()).read_bytes(), os.stat(store._index_path()).st_mtime_ns, sorted(os.listdir(store.root))


def _consistent(store):
    """Chaque ligne a son fichier et chaque fichier sa ligne."""
    rows = sorted(snapshot_rel(e["snapshot_id"]) for v in store.info().values() for e in v["snapshots"])
    return rows == _files(store)


# --------------------------------------------------------------------------- la règle

def test_only_versions_nothing_needs_are_dropped(store, conn):
    cited, month, old, latest = _version(store, "2026-11-02"), _version(store, "2026-11-30"), _version(store, "2026-11-10"), _version(store, _day(1))
    _run(conn, "r1", cited)
    plan = price_history.plan(store, conn, now=NOW)
    assert set(plan.drop) == {old} and plan.drop_bytes == os.path.getsize(store.root + "/" + snapshot_rel(old))
    assert {r: n for r, (n, _) in plan.kept.items()} == {price_history.CITED: 1, price_history.LATEST: 1, price_history.MONTH: 1}
    assert month not in plan.drop and latest not in plan.drop


def test_a_version_cited_by_an_archived_model_is_kept(store, conn):
    cited, _, _ = _version(store, "2026-10-05"), _version(store, "2026-10-30"), _version(store, _day(1))
    conn.execute("INSERT INTO model_archive (run_id, target, horizon, role, snapshot_id) VALUES ('x', 'AAPL', 5, 'champion', ?)", (cited,))
    conn.commit()
    assert price_history.plan(store, conn, now=NOW).drop == {}


def test_every_version_of_the_last_days_is_kept_even_uncited(store, conn):
    """Un run n'est inscrit qu'après son téléchargement, et une série que Yahoo ne sert plus se recolle jusqu'à dix jours après."""
    ids = [_version(store, _day(d)) for d in (13, 12, 10, 6, 5, 1)]
    plan = price_history.plan(store, conn, now=NOW)
    assert set(plan.drop) == set(ids[:2]) and plan.kept[price_history.RECENT][0] == 3


def test_an_old_version_just_found_again_is_kept(store, conn):
    """Le contenu d'il y a deux semaines revient : le run en cours citera cette version, pas une neuve."""
    old, _ = _version(store, _day(13)), _version(store, _day(12))
    _version(store, _day(1))
    assert old in price_history.plan(store, conn, now=NOW).drop
    with update_json(store._index_path()) as idx:
        entries = idx[KEY]["snapshots"]
        store._confirm(entries, next(e for e in entries if e["snapshot_id"] == old), {})
        entries[-1]["confirmed_at"] = (NOW - timedelta(hours=2)).isoformat()
    _version(store, _day(0))                                   # une autre configuration enregistre ensuite : `old` n'est plus la dernière
    assert old not in price_history.plan(store, conn, now=NOW).drop


def test_the_last_version_of_each_configuration_of_the_month_is_kept(store, conn):
    narrow_old, narrow, wide_old, _ = (_version(store, _day(13), cols=2), _version(store, _day(12), cols=2), _version(store, _day(13), cols=3),
                                       _version(store, _day(1), cols=3))
    assert set(price_history.plan(store, conn, now=NOW).drop) == {narrow_old, wide_old}
    assert narrow in _ids(store)


def test_the_version_with_the_freshest_data_is_kept(store, conn):
    """La dernière ligne n'est pas toujours celle aux données les plus récentes : une fusion ajoute les versions de l'autre PC à la fin."""
    fresh, _ = _version(store, _day(14), date_max="2026-12-01"), _version(store, _day(13), date_max="2026-11-20")
    _version(store, _day(12), date_max="2026-11-25")
    assert fresh not in price_history.plan(store, conn, now=NOW).drop


def test_the_version_that_explains_the_last_live_signal_is_kept(store, conn):
    cited, _, read_again, _, _ = [_version(store, f"2026-11-{d:02d}") for d in (3, 10, 12, 13, 30)]
    _version(store, _day(1))
    _run(conn, "r1", cited)
    trial = trackdb.create_trial(conn, "r1", "none", "XGBoost", "none", 3, "none")
    conn.execute("UPDATE trial SET is_best = 1 WHERE trial_id = ?", (trial,))
    conn.execute("INSERT INTO prediction (trial_id, ts, split, y_pred, y_proba) VALUES (?, '2026-11-11', 'live', 1, 0.6)", (trial,))
    conn.commit()
    plan = price_history.plan(store, conn, now=NOW)
    assert read_again not in plan.drop and plan.kept[price_history.EXPLAIN][0] == 1 and len(plan.drop) == 2


def test_both_versions_that_can_explain_a_signal_are_kept(store, conn):
    """ADR 0049 : un signal calculé après la clôture se relit sur la version prise après elle, un signal plus ancien sur la première du jour."""
    cited, in_session, after_close, _, _ = [_version(store, f"2026-11-{d:02d}") for d in (3, 11, 12, 13, 30)]
    _version(store, _day(1))
    _run(conn, "r1", cited)
    trial = trackdb.create_trial(conn, "r1", "none", "XGBoost", "none", 3, "none")
    conn.execute("UPDATE trial SET is_best = 1 WHERE trial_id = ?", (trial,))
    conn.execute("INSERT INTO prediction (trial_id, ts, split, y_pred, y_proba) VALUES (?, '2026-11-11', 'live', 1, 0.6)", (trial,))
    conn.commit()
    drop = price_history.plan(store, conn, now=NOW).drop
    assert in_session not in drop and after_close not in drop


def test_imported_series_and_files_without_a_row_are_left_alone(store, conn):
    for day in ("2026-10-01", "2026-10-02", "2026-10-03"):
        _version(store, day, key="import_cuivre")
    orphan = Path(store.root, "snapshot=2026-10-01", "raw_AAPL__coupe.parquet")
    orphan.write_bytes(b"PAR1")
    plan = price_history.plan(store, conn, now=NOW)
    assert plan.drop == {} and plan.kept[price_history.OTHER][0] == 3 and plan.unlisted == [1, 4]


def test_a_shorter_delay_than_the_repair_window_is_refused(store, conn):
    with pytest.raises(ValueError, match="au moins 11"):
        price_history.plan(store, conn, keep_days=10)


def test_the_plan_writes_nothing(store, conn):
    for day in ("2026-11-02", "2026-11-03", _day(1)):
        _version(store, day)
    before = _state(store)
    assert price_history.plan(store, conn, now=NOW).drop
    assert _state(store) == before


# --------------------------------------------------------------------------- la suppression

def _seed(store, conn):
    cited, old, _, latest = [_version(store, d) for d in ("2026-11-02", "2026-11-10", "2026-11-30", _day(1))]
    _run(conn, "r1", cited)
    return cited, old, latest


def test_apply_removes_rows_and_files_together(store, conn):
    cited, old, latest = _seed(store, conn)
    before = Path(store._index_path()).read_bytes()
    out = price_history.apply(store, conn, now=NOW)
    assert out.removed == 1 and out.bytes > 0 and out.failed == []
    assert old not in _ids(store) and _consistent(store) and _ids(store)[-1] == latest
    assert not Path(store.root, "snapshot=2026-11-10").exists()                    # dossier vide retiré
    assert Path(out.backup).read_bytes() == before and not Path(store.root, price_history.JOURNAL).exists()
    store.load(KEY, cited)
    assert price_history.apply(store, conn, now=NOW).removed == 0


def test_a_purge_cut_after_the_index_is_finished_next_time(store, conn, monkeypatch):
    _, old, _ = _seed(store, conn)
    monkeypatch.setattr(price_history, "_delete_listed", lambda *a, **k: None)
    price_history.apply(store, conn, now=NOW)
    monkeypatch.undo()
    monkeypatch.setenv("PATRICK_STORE_ROOT", store.root)
    assert snapshot_rel(old) in _files(store) and old not in _ids(store)
    assert price_history.apply(store, conn, now=NOW).removed == 1
    assert _consistent(store)


def test_a_purge_cut_before_the_index_deletes_nothing(store, conn):
    """Le journal est là mais l'index n'a pas été réécrit : les versions ont toujours leur ligne."""
    cited, _, latest = _seed(store, conn)
    Path(store.root, price_history.JOURNAL).write_text(json.dumps([snapshot_rel(s) for s in (cited, latest)]), encoding="utf-8")
    price_history.apply(store, conn, now=NOW)
    assert {cited, latest} <= set(_ids(store)) and _consistent(store)


def test_a_file_held_by_another_program_is_retried_later(store, conn, monkeypatch):
    _, old, _ = _seed(store, conn)
    real = Path.unlink

    def held(self, *a, **k):
        if self.suffix == ".parquet":
            raise PermissionError("tenu")
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "unlink", held)
    assert price_history.apply(store, conn, now=NOW).failed == [snapshot_rel(old)]
    monkeypatch.setattr(Path, "unlink", real)
    assert price_history.apply(store, conn, now=NOW).removed == 1
    assert _consistent(store)


def test_a_version_saved_during_the_purge_survives(store, conn, monkeypatch):
    """Entre le calcul de la règle et l'écriture de l'index, un autre programme enregistre : sa version devient la dernière et reste."""
    _, old, _ = _seed(store, conn)
    content = store.load(KEY, old).copy()
    plan = price_history.plan

    def plan_then_save(*a, **k):
        out = plan(*a, **k)
        store.save(KEY, content, meta={"pit_version": "v7"})
        return out

    monkeypatch.setattr(price_history, "plan", plan_then_save)
    assert price_history.apply(store, conn, now=NOW).removed == 0
    assert _ids(store)[-1] == old and _consistent(store)


def test_a_save_that_loses_its_version_to_the_purge_writes_a_new_one(store, conn, monkeypatch):
    _, old, _ = _seed(store, conn)
    content = store.load(KEY, old).copy()
    find, calls = store._same_content, []

    def purge_after_first_lookup(entries, content_hash):
        found = find(entries, content_hash)
        if not calls:
            calls.append(1)
            price_history.apply(store, conn, now=NOW)
        return found

    monkeypatch.setattr(store, "_same_content", purge_after_first_lookup)
    sid = store.save(KEY, content, meta={"pit_version": "v7"})
    assert sid != old and _ids(store)[-1] == sid and _consistent(store)
    pd.testing.assert_frame_equal(store.load(KEY, sid), content, check_exact=True, check_freq=False)


# --------------------------------------------------------------------------- la commande

@pytest.fixture
def quiet(monkeypatch):
    from patrick.desktop import runtime

    for name in ("worker_running", "nightly_running", "sync_running"):
        monkeypatch.setattr(runtime, name, lambda: False)
    return runtime


def _old_versions(store):
    """Deux versions d'un même mois, vieilles de plusieurs mois, puis une version du jour : la première part toujours."""
    today = datetime.now(UTC).date()
    return [_version(store, d) for d in ("2025-03-03", "2025-03-04", today.isoformat())]


def _call(*args):
    return CliRunner().invoke(cli.storage_app, ["prune-prices", *args])


def test_the_command_only_shows_unless_told_to_apply(store, conn, quiet):
    _old_versions(store)
    before = _state(store)
    res = _call()
    assert res.exit_code == 0 and "À retirer : 1 versions" in res.output and "Rien n'a été supprimé" in res.output
    assert _state(store) == before
    res = _call("--apply")
    assert res.exit_code == 0 and "Supprimé : 1 fichiers" in res.output and _consistent(store)


@pytest.mark.parametrize("busy", ["worker_running", "nightly_running", "sync_running"])
def test_apply_refuses_while_something_works(store, conn, quiet, monkeypatch, busy):
    _old_versions(store)
    monkeypatch.setattr(quiet, busy, lambda: True)
    before = _state(store)
    res = _call("--apply")
    assert res.exit_code == 2 and "Rien n'a été supprimé" in res.output and _state(store) == before


def test_the_purge_waits_for_no_exchange_with_the_other_pc(store, conn, quiet):
    """Un run reçu pendant la purge pourrait citer une version qu'elle vient de juger inutile."""
    from patrick.sync import core as sync

    _old_versions(store)
    before = _state(store)
    with sync.exchange_lock():
        res = _call("--apply")
        assert res.exit_code == 2 and "synchronisation est en cours" in res.output
        _call("--nightly")
        assert _call("--auto").exit_code == 0
    assert _state(store) == before


def test_the_nightly_call_does_nothing_until_turned_on(store, conn, quiet, monkeypatch):
    _old_versions(store)
    before = _state(store)
    assert "éteinte" in _call("--auto").output and _state(store) == before
    _call("--nightly")
    assert settings.load()[price_history.KEY_NIGHTLY] is True

    monkeypatch.setattr(quiet, "worker_running", lambda: True)
    res = _call("--auto")
    assert res.exit_code == 0 and _state(store) == before       # un worker vit : rien, et l'étape de nuit n'est pas en échec

    monkeypatch.setattr(quiet, "worker_running", lambda: False)
    monkeypatch.setattr(quiet, "nightly_running", lambda: True)  # l'appel vient d'elle
    assert "Supprimé : 1" in _call("--auto").output
    _call("--no-nightly")
    assert price_history.KEY_NIGHTLY not in settings.load()


def test_a_too_short_delay_is_refused_by_the_command(store, conn):
    _version(store, "2025-03-03")
    res = _call("--keep-days", "3")
    assert res.exit_code == 1 and "au moins 11" in res.output
