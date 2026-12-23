"""OP15 (23/12/2026) : une seconde passe de nuit à côté de la première, si on la demande et si la mémoire libre le permet.

Mesure du 23/12 sur données figées : deux passes en même temps calculent 6 modèles en 51 s, une seule 3 en 47 à 54 s, mêmes lignes au bit près."""
from __future__ import annotations

import datetime as dt
import logging

import pytest
from test_daily_predict import _two_batches

from patrick.live import refresh, second_pass
from patrick.tracking import db as trackdb

GB = 1024**3


@pytest.fixture
def launched(monkeypatch):
    calls = []

    class Process:
        pid = 4242

        def __init__(self, command, **kwargs):
            calls.append(command)

        def wait(self, timeout=None):
            calls.append("attendue")
            return 0

    monkeypatch.setattr(second_pass, "Popen", Process)
    monkeypatch.setattr(second_pass, "free_bytes", lambda: 8 * GB)
    return calls


def test_a_night_has_one_pass_unless_two_were_asked_for(tmp_path, monkeypatch, launched):
    mod, db_path = _two_batches(tmp_path, monkeypatch)[:2]
    assert second_pass.passes() == 1
    mod.main(["--db-path", db_path, "--skip-funds", "--no-drift"])
    assert launched == []


def test_the_second_pass_gets_the_same_work_its_own_log_and_is_waited_for(tmp_path, monkeypatch, launched):
    mod, db_path = _two_batches(tmp_path, monkeypatch)[:2]
    second_pass.set_passes("2")
    monkeypatch.setattr(mod, "run_daily_predictions", lambda batch, **kw: refresh.RunSummary())
    log = tmp_path / "daily_predict.log"
    mod.main(["--db-path", db_path, "--skip-funds", "--no-drift", "--log-file", str(log), "--stop-at", "2030-01-01T21:30:00+01:00"])
    command, end = launched
    assert end == "attendue" and "--helper" in command and "--skip-funds" in command
    assert command[command.index("--db-path") + 1] == db_path and command[command.index("--stop-at") + 1] == "2030-01-01T21:30:00+01:00"
    assert command[command.index("--log-file") + 1] == str(tmp_path / "daily_predict-2.log")


@pytest.mark.parametrize("arguments", [["--funds-only"], ["--skip-funds", "--force-predictions"], ["--skip-funds", "--limit", "9"]])
def test_no_second_pass_for_the_funds_a_forced_pass_or_a_trial(tmp_path, monkeypatch, launched, arguments):
    mod, db_path = _two_batches(tmp_path, monkeypatch)[:2]
    second_pass.set_passes(2)
    mod.main(["--db-path", db_path, "--no-drift", *arguments])
    assert launched == []


def test_too_little_free_memory_keeps_a_single_pass(tmp_path, monkeypatch, launched, caplog):
    second_pass.set_passes(2)
    monkeypatch.setattr(second_pass, "free_bytes", lambda: 3 * GB)
    with caplog.at_level(logging.INFO), second_pass.beside("x.py", [], None):
        pass
    assert launched == [] and "mémoire libre" in caplog.text


def test_a_second_pass_that_cannot_start_never_stops_the_night(monkeypatch, launched):
    second_pass.set_passes(2)
    monkeypatch.setattr(second_pass, "Popen", lambda *a, **k: (_ for _ in ()).throw(OSError("refusé")))
    with second_pass.beside("x.py", [], None):
        done = True
    assert done


def test_the_helper_only_predicts(tmp_path, monkeypatch):
    mod, db_path = _two_batches(tmp_path, monkeypatch)[:2]
    seen = []
    monkeypatch.setattr(mod, "run_daily_predictions", lambda batch, **kw: (seen.append(([c.target for c in batch], "clock" in kw)), refresh.RunSummary())[1])
    for name in ("run_autopilots", "shadow_round", "refresh_predictions_snapshot", "refresh_pooled_signal", "write_weekly_report", "trim_feature_cache"):
        monkeypatch.setattr(mod, name, lambda *a, _n=name, **k: seen.append(_n))
    second_pass.set_passes(2)
    assert mod.main(["--db-path", db_path, "--skip-funds", "--helper"]) == 0
    assert len(seen) == 1 and seen[0][1] is True


def test_the_helper_leaves_when_memory_runs_out(monkeypatch, caplog):
    limit = dt.datetime(2030, 1, 1, tzinfo=dt.UTC)
    memory = iter([4 * GB, 1 * GB, 4 * GB])
    monkeypatch.setattr(second_pass, "free_bytes", lambda: next(memory))
    clock = second_pass.memory_clock(limit)
    assert clock() < limit and clock() >= limit and clock() >= limit, "partie, elle ne revient pas"
    assert "mémoire" in caplog.text


def test_a_model_another_process_just_computed_is_not_redone_even_if_its_close_is_missing_at_the_source(tmp_path, monkeypatch):
    """Essai du 23/12 à deux passes sur une même base : la clôture de KO manquait chez Yahoo, ses modèles restaient « à refaire » et chaque
    passe les a calculés. La passe SUIVANTE, elle, doit bien réessayer."""
    from test_once_per_close import _cand, _World
    world = _World(tmp_path, monkeypatch)
    plain = world.predict

    def predict(run_id, db_path=None):
        if run_id == "AAA_1":
            world.mark("BBB_1", through="2026-12-18")             # l'autre passe vient de le faire, sans la barre du 21
            with trackdb.connect(db_path) as conn:
                conn.execute("UPDATE live_computed SET computed_at = '2026-12-22 15:00:00' WHERE run_id = 'BBB_1'")
            conn.close()
        return plain(run_id, db_path)

    monkeypatch.setattr(world, "predict", predict)
    world.mark("AAA_1", through="2026-12-17")
    summary = world.run(_cand("AAA"), _cand("BBB"))
    assert world.calls == ["AAA_1"] and [o.up_to_date for o in summary.outcomes] == [False, True]
    again = refresh._PassLoop(1, None, world.db, None, False, False, None, 0, 1, None, None, None, trackdb.connect(world.db))
    world.now = dt.datetime(2026, 12, 22, 22, 0, tzinfo=dt.UTC)
    assert again._just_done_elsewhere(_cand("BBB")) is False, "une clôture est passée depuis : à refaire"
    again.conn.close()
    world.run(_cand("BBB"))
    assert world.calls == ["BBB_1"]
