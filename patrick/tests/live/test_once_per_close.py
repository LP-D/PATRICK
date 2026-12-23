"""ADR 0050 : chaque modèle calculé une fois après chaque clôture de son marché, par la première passe qui arrive.

La vraie boucle (`run_daily_predictions(once_per_close=True)`), une vraie base et de vrais verrous ; la prédiction est un faux qui note la séance
couverte comme le fait `predict_live`. Le 21/12/2026 est un lundi ; AAA et BBB sont des actions américaines (clôture à 21 h 15 UTC).
"""
from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta

import pytest
from lock_support import Holder

from patrick.data.session_calendar import last_closed_session
from patrick.live import refresh
from patrick.tracking import db as trackdb
from patrick.tracking import live_computed, relaunch_stats


def _at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=UTC)


def _cand(target: str, horizon: int = 1) -> refresh.PredictCandidate:
    return refresh.PredictCandidate(target, horizon, f"{target}_{horizon}", 1, "x.joblib")


@pytest.fixture
def world(tmp_path, monkeypatch):
    return _World(tmp_path, monkeypatch)


class _World:
    def __init__(self, tmp_path, monkeypatch):
        self.db = str(tmp_path / "p.db")
        conn = trackdb.connect(self.db)
        trackdb.upsert_snapshot(conn, "s", "h", 0, 0, None)
        for target in ("AAA", "BBB", "BTC-USD"):
            for horizon in (1, 5):
                trackdb.create_run(conn, f"{target}_{horizon}", target=target, horizon=horizon, snapshot_id="s", config_json="{}",
                                   config_hash="h", git_sha="g", seed=1)
        conn.commit()
        conn.close()
        self.now, self.calls, self.failing, self.seen = _at(22, 15), [], set(), []
        monkeypatch.setattr(refresh, "utc_now", lambda: self.now)
        monkeypatch.setattr(refresh, "RESERVED_POLL_S", 0.01)

    def mark(self, run_id: str, through: str | None = None) -> None:
        conn = trackdb.connect(self.db)
        symbol = run_id.rsplit("_", 1)[0]
        live_computed.record(conn, run_id, through or last_closed_session(symbol, "yfinance", self.now).isoformat())
        conn.close()

    def predict(self, run_id, db_path=None):
        self.calls.append(run_id)
        if run_id in self.failing:
            raise RuntimeError("réseau coupé")
        self.mark(run_id)
        return {"y_pred": 1, "n_outcomes_updated": 0}

    def run(self, *candidates, once=True, **kwargs) -> refresh.RunSummary:
        self.calls = []
        return refresh.run_daily_predictions(list(candidates), predict_live_fn=self.predict, db_path=self.db, once_per_close=once,
                                             on_item=self.seen.append, **kwargs)

    def lock(self, target: str) -> str:
        return str(refresh.asset_lock_path(target, self.db))


def test_a_second_pass_skips_what_the_first_one_computed_until_the_next_close(world, caplog):
    a, b = _cand("AAA"), _cand("BBB")
    world.run(a, b)
    assert world.calls == ["AAA_1", "BBB_1"]

    world.now = _at(22, 20)
    with caplog.at_level(logging.INFO, logger="patrick.live.refresh"):
        second = world.run(a, b)
    assert world.calls == [] and second.failures == [] and second.successes == []
    assert [o.up_to_date and o.skipped for o in second.outcomes] == [True, True] and len(world.seen) == 4     # la progression avance quand même
    assert "2 modèle(s) déjà calculé(s)" in caplog.text

    world.now = _at(22, 21, 15)
    world.run(a, b)
    assert world.calls == ["AAA_1", "BBB_1"]                                   # une nouvelle clôture : à refaire


def test_a_failed_model_is_tried_again_by_the_next_pass(world):
    world.failing = {"AAA_1"}
    assert len(world.run(_cand("AAA"), _cand("BBB")).failures) == 1
    world.failing = set()
    world.run(_cand("AAA"), _cand("BBB"))
    assert world.calls == ["AAA_1"]


def test_a_close_missing_at_the_source_keeps_the_model_to_do(world):
    world.mark("AAA_1", through="2026-12-18")                                   # la barre du 21 n'était pas publiée
    world.run(_cand("AAA"))
    assert world.calls == ["AAA_1"]


def test_everything_is_computed_again_on_demand_or_with_an_injected_prediction(world):
    world.run(_cand("AAA"))
    world.run(_cand("AAA"), once=False)
    assert world.calls == ["AAA_1"]
    world.run(_cand("AAA"), once=None)                                          # comme les tests qui injectent leur prédiction
    assert world.calls == ["AAA_1"]


def test_an_asset_computed_by_another_process_is_left_for_the_end(world):
    """Sans cette réservation, la nuit rattrape l'application et les deux calculent les mêmes modèles jusqu'au bout."""
    released = []
    with Holder(world.lock("AAA")) as holder:
        real = world.predict

        def predict(run_id, db_path=None):
            if run_id == "BBB_5" and not released:
                holder.proc.stdin.close()                                       # l'autre processus meurt : Windows libère son verrou
                holder.proc.wait(timeout=10)
                released.append(True)
            return real(run_id, db_path)

        world.predict = predict
        summary = world.run(_cand("AAA"), _cand("AAA", 5), _cand("BBB"), _cand("BBB", 5))
    assert world.calls == ["BBB_1", "BBB_5", "AAA_1", "AAA_5"] and len(summary.outcomes) == 4


def test_an_asset_the_other_process_finished_is_not_waited_for(world):
    with Holder(world.lock("AAA")):
        real = world.predict

        def predict(run_id, db_path=None):
            world.mark("AAA_1")                                                 # l'autre processus l'a fini, sur un horizon qui n'est pas à nous
            return real(run_id, db_path)

        world.predict = predict
        summary = world.run(_cand("AAA"), _cand("BBB"))
    assert world.calls == ["BBB_1"] and [o.candidate.target for o in summary.outcomes if o.up_to_date] == ["AAA"]


def test_an_asset_held_too_long_is_computed_anyway(world, monkeypatch):
    monkeypatch.setattr(refresh, "RESERVED_WAIT_MAX_S", 0.03)
    with Holder(world.lock("AAA")):
        world.run(_cand("AAA"), _cand("BBB"))
    assert world.calls == ["BBB_1", "AAA_1"]                                    # un doublon vaut mieux qu'un signal manquant


def test_the_time_limit_also_applies_while_waiting(world):
    limit = _at(22, 21)
    with Holder(world.lock("AAA")):
        times = iter([limit - timedelta(minutes=1)] * 3 + [limit] * 50)
        summary = world.run(_cand("AAA"), _cand("AAA", 5), stop_at=limit, clock=lambda: next(times))
    assert world.calls == [] and summary.stopped and "2 prédiction(s) reportée(s)" in summary.stopped


def test_two_assets_do_not_share_a_lock_and_a_reserved_windows_name_is_usable(world):
    assert refresh.asset_lock_path("^VIX", world.db) != refresh.asset_lock_path("VIX", world.db)
    assert refresh.asset_lock_path("AAA__val", world.db) == refresh.asset_lock_path("AAA", world.db)
    assert not refresh.asset_lock_path("CON.DE", world.db).name.upper().startswith("CON")


def test_the_markets_that_closed_during_the_fund_phase_are_computed_again_before_the_cycle(world):
    """Les fonds gardent des signaux frais : la phase commence à 23 h 30 UTC et finit après la clôture des cryptos (minuit UTC)."""
    world.now = _at(22, 23, 30)
    batches = []

    def run(batch):
        batches.append([c.run_id for c in batch])
        summary = world.run(*batch)
        world.now = _at(23, 0, 40)
        return summary

    summary = refresh.predict_for_funds([_cand("AAA"), _cand("BTC-USD")], run, world.db)
    assert batches == [["AAA_1", "BTC-USD_1"], ["BTC-USD_1"]] and world.calls == ["BTC-USD_1"]
    assert len(summary.outcomes) == 2


def test_a_fund_phase_stopped_by_a_full_disk_is_not_continued(world):
    world.now = _at(22, 23, 30)

    def run(batch):
        world.now = _at(23, 0, 40)
        return refresh.RunSummary(aborted="Disque plein")

    assert refresh.predict_for_funds([_cand("BTC-USD")], run, world.db).aborted == "Disque plein"


@pytest.mark.parametrize(("late", "again"), [(("BBB_1",), [["BBB_1"]]), (("AAA_1", "BBB_1"), [])])
def test_a_close_missing_at_the_source_is_asked_again_before_the_fund_cycle(world, late, again):
    """Yahoo omet parfois la dernière barre d'un actif, puis la sert une heure après. Si aucun actif du marché ne l'a, c'est un jour férié : rien
    à redemander."""
    batches = []

    def run(batch):
        batches.append([c.run_id for c in batch])
        for c in batch:
            world.mark(c.run_id, through="2026-12-18" if c.run_id in late and len(batches) == 1 else None)
        return refresh.RunSummary(outcomes=[refresh.PredictOutcome(c, True) for c in batch])

    summary = refresh.predict_for_funds([_cand("AAA"), _cand("BBB")], run, world.db)
    assert batches == [["AAA_1", "BBB_1"], *again] and len(summary.outcomes) == 2


@pytest.mark.parametrize(("closed_today", "open_today"), [("0700.HK", "7203.T"), ("^HSI", "7203.T"), ("MC.PA", "SAP.DE"), ("^FCHI", "^GDAXI"),
                                                          ("DX-Y.NYB", "EURUSD=X")])
def test_a_holiday_on_one_exchange_is_not_taken_for_a_missing_close(world, closed_today, open_today):
    """Le 25/12, Tokyo cote et Hong Kong non : même région du calendrier, places différentes. Sans cela, tous les modèles de la place fermée
    seraient calculés deux fois avant le cycle."""
    batches = []

    def run(batch):
        batches.append([c.target for c in batch])
        for c in batch:
            world.mark(c.run_id, through="2026-12-18" if c.target == closed_today else None)
        return refresh.RunSummary(outcomes=[refresh.PredictOutcome(c, True) for c in batch])

    refresh.predict_for_funds([_cand(closed_today), _cand(open_today)], run, world.db)
    assert batches == [[closed_today, open_today]]


def _recent(now: datetime, hours: float = 3) -> None:
    refresh.pass_state_path().write_text(json.dumps(
        {"running": False, "finished_at": (now - timedelta(hours=hours)).isoformat(), "finished_source": "app", "total": 2, "done": 2}),
        encoding="utf-8")


def test_a_recent_pass_dispenses_only_when_every_model_has_its_last_close(world):
    """Une passe finie à 17 h dispensait la suivante jusqu'à 5 h du matin : les clôtures du soir n'étaient calculées que le lendemain."""
    a, b = _cand("AAA"), _cand("BBB")
    world.run(a, b)
    _recent(world.now)
    assert refresh.useless_pass([a, b], world.db)["why"] == "recent"
    world.now = _at(22, 21, 15)
    assert refresh.useless_pass([a, b], world.db) is None


def test_a_model_that_keeps_failing_does_not_restart_a_whole_pass(world):
    a, b = _cand("AAA"), _cand("BBB")
    world.run(b)
    _recent(world.now)
    conn = trackdb.connect(world.db)
    relaunch_stats.record_live_failure(conn, "AAA_1", "Training pool columns missing from the fresh data: ['X_ret']")
    assert refresh.useless_pass([a, b], world.db) is None                       # un premier échec peut être passager : à retenter
    conn.execute("UPDATE live_failure SET n = ?", (relaunch_stats.MIN_FAILURES,))
    conn.commit()
    conn.close()
    assert refresh.useless_pass([a, b], world.db)["why"] == "recent"


def test_the_app_starts_again_when_a_market_closed_since_its_last_pass(world, monkeypatch):
    world.mark("AAA_1", through="2026-12-18")
    _recent(world.now)
    runs = []
    monkeypatch.setattr(refresh, "find_predictable_candidates", lambda conn: [_cand("AAA")])
    monkeypatch.setattr(refresh, "run_daily_predictions", lambda batch, **k: runs.append([c.run_id for c in batch]) or refresh.RunSummary())
    monkeypatch.setattr(refresh, "run_autopilots", lambda path=None: [])
    for name in ("refresh_pooled_signal", "refresh_metric_panel", "write_weekly_report"):
        monkeypatch.setattr(refresh, name, lambda path=None: None)
    refresh._refresh_once(world.db)
    assert runs == [["AAA_1"]]
