"""Groupe 4 du lot I (23/12/2026) : pause d'un modèle après cinq échecs (AM24), ombres en échec comptées (CO26) et promues aussi par
l'application ouverte (CO28), étapes annexes en échec visibles (AM23), simulation à blanc de la nuit (IM24)."""
from __future__ import annotations

import logging
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest
from lock_support import Holder

from patrick.data.freshness import ShortHistoryError
from patrick.live import plan as live_plan
from patrick.live import refresh
from patrick.tracking import champions, live_computed, live_pause, relaunch_stats
from patrick.tracking import db as trackdb

NOW = datetime(2026, 12, 22, 15, 0, tzinfo=UTC)                 # un mardi


def _cand(target: str, horizon: int = 1) -> refresh.PredictCandidate:
    return refresh.PredictCandidate(target, horizon, f"{target}_{horizon}", 1, "x.joblib")


class _World:
    def __init__(self, tmp_path, monkeypatch):
        self.db, self.now, self.calls, self.errors = str(tmp_path / "p.db"), NOW, [], {}
        self.conn = trackdb.connect(self.db)
        trackdb.upsert_snapshot(self.conn, "s", "h", 0, 0, None)
        monkeypatch.setattr(refresh, "utc_now", lambda: self.now)
        monkeypatch.setattr(relaunch_stats, "_now", lambda: self.now.strftime("%Y-%m-%d %H:%M:%S"))
        monkeypatch.setattr(refresh, "RESERVED_POLL_S", 0.01)

    def add(self, target: str, horizon: int = 1, suffix: str = "") -> int:
        run_id = f"{target}_{horizon}{suffix}"
        trackdb.create_run(self.conn, run_id, target=target, horizon=horizon, snapshot_id="s", config_json="{}", config_hash="h",
                           git_sha="g", seed=1)
        trial = trackdb.create_trial(self.conn, run_id, "GLOBAL", "XGBoost", "SMOTE", 1, "shap")
        trackdb.mark_best_trial(self.conn, trial, artifact_path=f"{run_id}.joblib")
        with self.conn:
            self.conn.execute("UPDATE run SET status = 'done' WHERE run_id = ?", (run_id,))
        return trial

    def shadow(self, target: str) -> str:
        self.add(target)
        trial = self.add(target, suffix="_s")
        champions.keep_as_shadow(self.conn, target, 1, f"{target}_1_s", trial, f"{target}_1")
        return f"{target}_1_s"

    def fail(self, run_id: str, n: int, days_ago: int) -> None:
        last = (self.now - timedelta(days=days_ago)).strftime("%Y-%m-%d %H:%M:%S")
        with self.conn:
            self.conn.execute("INSERT OR REPLACE INTO live_failure(run_id, reason, detail, n, first_at, last_at) VALUES (?, 'other', 'boum', ?, ?, ?)",
                              (run_id, n, last, last))

    def n(self, run_id: str) -> int | None:
        row = self.conn.execute("SELECT n FROM live_failure WHERE run_id = ?", (run_id,)).fetchone()
        return row and row[0]

    def predict(self, run_id, db_path=None, split="live"):
        self.calls.append(run_id)
        if run_id in self.errors:
            raise self.errors[run_id]
        live_computed.record(self.conn, live_computed.key(run_id, split), "2026-12-21")
        return {"y_pred": 1, "n_outcomes_updated": 0}

    def run(self, *candidates, **kwargs):
        self.calls = []
        return refresh.run_daily_predictions(list(candidates), predict_live_fn=self.predict, db_path=self.db,
                                             **{"once_per_close": True, "track_failures": True, **kwargs})

    def shadows(self, **kwargs):
        self.calls = []
        return refresh.run_shadow_predictions(self.db, predict_live_fn=self.predict, **{"once_per_close": True, "track_failures": True, **kwargs})


@pytest.fixture
def world(tmp_path, monkeypatch):
    w = _World(tmp_path, monkeypatch)
    yield w
    w.conn.close()


# ------------------------------------------------------------------------------------------------------------- AM24

def test_a_model_is_paused_at_its_fifth_failure_then_tried_again_and_freed_by_a_success(world, caplog):
    world.add("AAA")
    a = _cand("AAA")
    world.errors = {"AAA_1": RuntimeError("colonne absente")}
    for _day in range(live_pause.PAUSE_AFTER):
        assert len(world.run(a).failures) == 1
        world.now += timedelta(days=1)
    assert world.n("AAA_1") == 5

    with caplog.at_level(logging.INFO, logger="patrick.live.refresh"):
        summary = world.run(a)
    assert world.calls == [] and summary.failures == [] and [o.paused for o in summary.outcomes] == [True]
    assert "EN PAUSE target=AAA horizon=1 run_id=AAA_1" in caplog.text

    world.now += timedelta(days=live_pause.RETRY_DAYS - 1)
    world.run(a)
    assert world.calls == ["AAA_1"] and world.n("AAA_1") == 6, "essai de reprise, raté : la pause recommence"
    world.now += timedelta(days=1)
    world.run(a)
    assert world.calls == []
    world.errors = {}
    world.now += timedelta(days=live_pause.RETRY_DAYS)
    assert len(world.run(a).successes) == 1 and world.n("AAA_1") is None


def test_four_failures_do_not_pause_and_a_forced_pass_ignores_the_pause(world):
    world.add("AAA"), world.add("BBB")
    world.fail("AAA_1", 4, days_ago=1)
    world.fail("BBB_1", 9, days_ago=1)
    world.run(_cand("AAA"), _cand("BBB"))
    assert world.calls == ["AAA_1"]
    world.run(_cand("BBB"), once_per_close=False)
    assert world.calls == ["BBB_1"]


def test_a_paused_model_neither_restarts_a_pass_nor_the_fund_phase(world, monkeypatch):
    world.add("AAA"), world.add("BBB")
    world.fail("AAA_1", 5, days_ago=1)
    live_computed.record(world.conn, "BBB_1", "2026-12-21")
    monkeypatch.setattr(refresh, "recent_pass", lambda: {"why": "recent", "finished_at": NOW.isoformat()})
    assert refresh.useless_pass([_cand("AAA"), _cand("BBB")], world.db) is not None

    asked = []
    refresh.predict_for_funds([_cand("AAA"), _cand("BBB")], lambda batch: (asked.append([c.run_id for c in batch]), refresh.RunSummary())[1], world.db)
    assert asked == [["AAA_1", "BBB_1"]], "pas de second essai pour un modèle en pause"


def test_the_paused_models_are_listed_with_their_next_try(world):
    world.add("AAA")
    shadow = world.shadow("BBB")
    world.fail("AAA_1", 7, days_ago=1)
    world.fail(shadow, 5, days_ago=2)
    world.fail("disparu", 9, days_ago=1)
    rows = live_pause.listing(world.conn, world.now)
    assert [(r["run_id"], r["target"], r["n"], r["retry_on"], r["shadow"]) for r in rows] == [
        ("AAA_1", "AAA", 7, "2026-12-24", False), (shadow, "BBB", 5, "2026-12-23", True)]


# ------------------------------------------------------------------------------------------------------------- CO26

def test_a_failing_shadow_is_counted_like_any_model_and_paused(world):
    shadow, fine = world.shadow("AAA"), world.shadow("BBB")
    world.errors = {shadow: RuntimeError("boum")}
    assert world.shadows() == {"n": 2, "ok": 1, "failed": 1, "deferred": 0, "up_to_date": 0, "paused": 0, "skipped": 0}
    assert world.n(shadow) == 1 and relaunch_stats.recent_failure_count(world.conn, days=3650) == 1, "visible dans « Prédictions en échec » de /sante"
    world.fail(shadow, 5, days_ago=1)
    assert world.shadows()["paused"] == 1 and world.calls == []
    assert fine


def test_a_shadow_without_enough_history_or_already_gone_is_not_a_failure(world):
    short, gone = world.shadow("AAA"), world.shadow("BBB")
    world.errors = {short: ShortHistoryError("AAA", 3, 250, 1), gone: ValueError(f"Run not found: {gone}")}
    out = world.shadows()
    assert (out["failed"], out["skipped"]) == (0, 2) and world.n(short) is None and world.n(gone) is None


def test_the_shadow_already_computed_for_this_close_is_not_redone_but_its_live_signal_still_is(world):
    shadow = world.shadow("AAA")
    world.shadows()
    assert world.shadows()["up_to_date"] == 1 and world.calls == []
    assert live_computed.through(world.conn, shadow) is None, "promue, elle doit encore écrire son signal réel"


def test_a_shadow_whose_asset_is_being_computed_elsewhere_is_left_for_the_next_pass(world):
    world.shadow("AAA")
    with Holder(str(refresh.asset_lock_path("AAA", world.db))):
        assert world.shadows()["deferred"] == 1 and world.calls == []


# ------------------------------------------------------------------------------------------------------------- CO28

def test_the_open_app_predicts_and_promotes_the_shadows_like_the_night(monkeypatch, tmp_path):
    """Les ombres n'étaient prédites et promues que par la nuit ; reportées à l'heure limite nuit après nuit (112 le 20/12, 124 le 22/12)."""
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "p.db"))
    monkeypatch.setenv("PATRICK_HOME", str(tmp_path))
    order = []
    c = _cand("AAA")
    monkeypatch.setattr(refresh, "find_predictable_candidates", lambda conn: [c])
    monkeypatch.setattr(refresh, "split_for_funds", lambda candidates, db_path=None: ([], candidates))
    monkeypatch.setattr(refresh, "run_daily_predictions", lambda batch, **kw: (order.append("champions"), refresh.RunSummary())[1])
    monkeypatch.setattr(refresh, "run_autopilots", lambda db_path=None: order.append("fonds"))
    monkeypatch.setattr(refresh, "run_shadow_predictions", lambda db_path=None, **kw: (order.append(("ombres", "pace" in kw)), {"n": 1})[1])
    monkeypatch.setattr(refresh, "promote_shadows", lambda db_path=None: (order.append("promotion"), [])[1])
    monkeypatch.setattr(refresh, "replace_legacy_champions", lambda db_path=None: (order.append("anciens"), [])[1])
    for name in ("refresh_pooled_signal", "refresh_metric_panel", "write_weekly_report"):
        monkeypatch.setattr(refresh, name, lambda db_path=None: None)
    monkeypatch.setattr(refresh, "refresh_predictions_snapshot", lambda db_path=None: order.append(("tableau", refresh.refresh_status()["running"])))
    shadows = [("ombres", True), "promotion", "anciens"]
    refresh._refresh_once(str(tmp_path / "p.db"))
    assert order == ["champions", "fonds", ("tableau", True), *shadows], "le tableau des prédictions n'attend pas les ombres"

    order.clear()
    monkeypatch.setattr(refresh, "useless_pass", lambda candidates, db_path=None: {"why": "recent", "finished_at": NOW.isoformat()})
    refresh._refresh_once(str(tmp_path / "p.db"))
    assert order == shadows, "la nuit a fait les champions mais peut avoir reporté les ombres"
    order.clear()
    monkeypatch.setattr(refresh, "useless_pass", lambda candidates, db_path=None: {"why": "running", "pid": 1})
    refresh._refresh_once(str(tmp_path / "p.db"))
    assert order == []

    monkeypatch.setattr(refresh, "useless_pass", lambda candidates, db_path=None: None)
    monkeypatch.setattr(refresh, "promote_shadows", lambda db_path=None: [{"target": "AAA", "horizon": 1, "run_id": "s", "replaced": "c"}])
    refresh._refresh_once(str(tmp_path / "p.db"))
    assert order[-1] == ("tableau", False), "un nouveau champion : le tableau est refait"


def test_two_processes_never_promote_at_the_same_time(world, monkeypatch, caplog):
    calls = []
    monkeypatch.setattr(champions, "promote_ahead_shadows", lambda conn: (calls.append("réel"), [])[1])
    monkeypatch.setattr(champions, "replace_legacy_champions", lambda conn: (calls.append("ancien"), [])[1])
    monkeypatch.setattr(refresh, "PROMOTION_WAIT_S", 0.0)
    with Holder(str(refresh.promotion_lock_path(world.db))):
        assert refresh.promote_shadows(world.db) == [] and refresh.replace_legacy_champions(world.db) == []
    assert calls == [] and "autre processus" in caplog.text
    refresh.promote_shadows(world.db)
    refresh.replace_legacy_champions(world.db)
    assert calls == ["réel", "ancien"]


# ------------------------------------------------------------------------------------------------------------- AM23

def test_a_failing_annex_step_is_named_in_the_log_and_never_stops_the_pass(world, monkeypatch, caplog):
    from patrick.tracking import pooled_signal, weekly_report

    monkeypatch.setattr(pooled_signal, "refresh_if_stale", lambda conn: (_ for _ in ()).throw(sqlite3.OperationalError("database is locked")))
    monkeypatch.setattr(weekly_report, "write_if_due", lambda conn, folder: (_ for _ in ()).throw(TypeError("bogue")))
    assert refresh.refresh_pooled_signal(world.db) is None and refresh.write_weekly_report(world.db) is None
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("ÉTAPE EN ÉCHEC")]
    assert lines == ["ÉTAPE EN ÉCHEC step=signal regroupé : OperationalError: database is locked",
                     "ÉTAPE EN ÉCHEC step=rapport hebdomadaire : TypeError: bogue"]


def test_the_log_says_which_assets_were_already_up_to_date(world, caplog):
    for horizon in (1, 5):
        world.add("AAA", horizon)
        live_computed.record(world.conn, f"AAA_{horizon}", "2026-12-21")
    with caplog.at_level(logging.INFO, logger="patrick.live.refresh"):
        world.run(_cand("AAA", 1), _cand("AAA", 5))
    assert "À JOUR target=AAA n=2" in caplog.text


# ------------------------------------------------------------------------------------------------------------- IM24

def test_the_dry_run_follows_the_real_order_skips_and_deadline_without_computing_or_writing(world, monkeypatch):
    for target in ("AAA", "BBB", "CCC", "DDD"):
        world.add(target)
    live_computed.record(world.conn, "CCC_1", "2026-12-21")
    world.fail("DDD_1", 6, days_ago=1)
    world.shadow("EEE")
    monkeypatch.setattr(refresh, "find_predictable_candidates", lambda conn, base_dir=None: [_cand(t) for t in ("AAA", "BBB", "CCC", "DDD")])
    monkeypatch.setattr(refresh, "split_for_funds", lambda cs, db_path=None: ([c for c in cs if c.target == "BBB"], [c for c in cs if c.target != "BBB"]))
    before = list(world.conn.iterdump())
    full = live_plan.simulate(world.db, now=world.now, stop_at=world.now + timedelta(hours=1), seconds_per_model=60.0)
    assert [m["run_id"] for m in full["funds"]["models"]] == ["BBB_1"] and [m["run_id"] for m in full["rest"]["models"]] == ["AAA_1"]
    assert (full["rest"]["up_to_date"], full["rest"]["paused"], full["rest"]["deferred"]) == (1, 1, 0)
    assert full["shadows"] == {"n": 1, "deferred": 0} and full["seconds"] == 180.0
    short = live_plan.simulate(world.db, now=world.now, stop_at=world.now + timedelta(seconds=90), seconds_per_model=60.0)
    assert short["rest"]["deferred"] == 0 and short["shadows"] == {"n": 1, "deferred": 1}
    assert list(world.conn.iterdump()) == before and world.calls == []
    assert not list((refresh.attempts_path(world.db).parent).glob("*live-attempts*"))


def test_losing_the_order_of_the_pass_is_reported_like_any_failed_step(tmp_path, monkeypatch, caplog):
    """Ces deux replis laissaient la passe continuer dans l'ordre d'origine (fonds en dernier compris) sans rien dans le bilan."""
    monkeypatch.setattr(trackdb, "connect", lambda *a, **k: (_ for _ in ()).throw(sqlite3.OperationalError("illisible")))
    candidates = [_cand("AAA")]
    assert refresh.order_stalest_first(candidates, "x.db") == candidates and refresh.split_for_funds(candidates, "x.db") == ([], candidates)
    # le recalcul d'une vue, lancé en tâche de fond par un autre test, peut écrire sa propre erreur au même moment
    steps = [m.split(" : ")[0] for m in caplog.messages if m.startswith("ÉTAPE EN ÉCHEC")]
    assert steps == ["ÉTAPE EN ÉCHEC step=ordre de passage", "ÉTAPE EN ÉCHEC step=modèles utiles aux fonds"]


def test_an_unexpected_failure_of_the_upkeep_never_stops_the_pass(world, monkeypatch, caplog):
    def boom(*a, **k):
        raise RuntimeError("inattendu")
    world.add("AAA")
    monkeypatch.setattr(refresh.cache_eviction, "evict_feature_cache", boom)
    assert refresh.trim_feature_cache() is None
    assert refresh._stop_for_low_space(boom, 10, 1) is None
    readings = iter([5])
    assert refresh._stop_for_low_space(lambda: next(readings), 10, 1) is not None, "seconde mesure impossible : la première, trop basse, décide"
    with monkeypatch.context() as m:
        m.setattr(trackdb, "connect", boom)
        assert refresh._open_failure_tracker(world.db) is None
    steps = {m.split(" : ")[0] for m in caplog.messages if m.startswith("ÉTAPE EN ÉCHEC")}
    assert steps == {"ÉTAPE EN ÉCHEC step=éviction du cache de variables", "ÉTAPE EN ÉCHEC step=mesure de l'espace libre",
                     "ÉTAPE EN ÉCHEC step=suivi des échecs"}


def test_a_paused_model_stays_in_the_health_check_between_two_tries(tmp_path, monkeypatch):
    """Le contrôle ne regardait que deux jours ; une pause en dure trois : il serait redevenu vert sans que rien soit réparé."""
    monkeypatch.undo()
    conn = trackdb.connect(str(tmp_path / "h.db"))
    trackdb.upsert_snapshot(conn, "s", "h", 0, 0, None)
    detail = "Training pool columns missing from the fresh data: ['OJ=F_rsi_14d'] -- x"
    for run_id, n, days in (("pause", 5, 3), ("quatre", 4, 3), ("abandonne", 9, 40)):
        trackdb.create_run(conn, run_id, target=run_id, horizon=1, snapshot_id="s", config_json="{}", config_hash="h", git_sha="g", seed=1)
        conn.execute("INSERT INTO live_failure(run_id, reason, detail, n, first_at, last_at) VALUES (?, 'missing_columns', ?, ?, datetime('now'), "
                     "datetime('now', ?))", (run_id, detail, n, f"-{days} days"))
    conn.commit()
    assert relaunch_stats.recent_failure_count(conn) == 1
    assert relaunch_stats.lost_series(conn) == [{"series": "OJ=F", "n_models": 1}]
    conn.close()
