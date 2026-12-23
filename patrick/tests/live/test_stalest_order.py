"""Ordre de la passe bornée : les modèles en retard d'abord (23/12/2026), et un modèle sans résultat ne reste pas en tête pour toujours.

Une vraie base, la vraie boucle (`run_daily_predictions(once_per_close=True)`) et de vrais verrous ; la prédiction est un faux qui écrit son
signal. AAA à DDD sont des actions américaines : le mardi 22/12/2026 à 15 h UTC, leur dernière séance close est celle du lundi 21.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from lock_support import Holder

from patrick.data.freshness import ShortHistoryError
from patrick.data.session_calendar import last_closed_session
from patrick.live import refresh
from patrick.tracking import db as trackdb
from patrick.tracking import live_computed


def _at(day: int, hour: int = 15) -> datetime:
    return datetime(2026, 12, day, hour, tzinfo=UTC)


class _World:
    def __init__(self, tmp_path, monkeypatch):
        self.db, self.now, self.calls = str(tmp_path / "p.db"), _at(22), []
        self.candidates: dict[str, refresh.PredictCandidate] = {}
        self.outcome: dict[str, object] = {}                   # run -> exception à lever, ou "muet" : réussite sans signal
        conn = trackdb.connect(self.db)
        trackdb.upsert_snapshot(conn, "s", "h", 0, 0, None)
        conn.close()
        monkeypatch.setattr(refresh, "utc_now", lambda: self.now)
        monkeypatch.setattr(refresh, "RESERVED_POLL_S", 0.01)

    def model(self, target: str, horizon: int, last_signal: str | None) -> refresh.PredictCandidate:
        run_id = f"{target}_{horizon}"
        conn = trackdb.connect(self.db)
        trackdb.create_run(conn, run_id, target=target, horizon=horizon, snapshot_id="s", config_json="{}", config_hash="h", git_sha="g", seed=1)
        trial_id = conn.execute("INSERT INTO trial (run_id, regime, algo, sampler, n_features, selector, params_json, is_best) "
                                "VALUES (?, 'pooled', 'rf', 'none', 5, 'shap', '{}', 1)", (run_id,)).lastrowid
        if last_signal:
            self._signal(conn, trial_id, last_signal)
        conn.commit()
        conn.close()
        self.candidates[run_id] = refresh.PredictCandidate(target, horizon, run_id, trial_id, "x.joblib")
        return self.candidates[run_id]

    @staticmethod
    def _signal(conn, trial_id: int, day: str) -> None:
        conn.execute("INSERT OR REPLACE INTO prediction (trial_id, ts, split, y_pred) VALUES (?, ?, 'live', 1)", (trial_id, day))

    def predict(self, run_id, db_path=None):
        self.calls.append(run_id)
        outcome = self.outcome.get(run_id)
        if isinstance(outcome, BaseException):
            raise outcome
        if outcome is None:
            c = self.candidates[run_id]
            day = last_closed_session(c.target.split("__")[0], "yfinance", self.now).isoformat()
            conn = trackdb.connect(self.db)
            self._signal(conn, c.trial_id, day)
            conn.commit()
            live_computed.record(conn, run_id, day)
            conn.close()
        return {"y_pred": None}

    def order(self) -> list[str]:
        return [c.run_id for c in refresh.order_stalest_first(list(self.candidates.values()), self.db)]

    def night(self, **kwargs) -> refresh.RunSummary:
        self.calls = []
        return refresh.run_daily_predictions(refresh.order_stalest_first(list(self.candidates.values()), self.db), predict_live_fn=self.predict,
                                             db_path=self.db, once_per_close=True, track_failures=True, **kwargs)


@pytest.fixture
def world(tmp_path, monkeypatch):
    return _World(tmp_path, monkeypatch)


def _mixed(world) -> None:
    """AAA : un modèle jamais prédit et un presque à jour ; BBB en retard ; CCC : à deux séances, pas encore en retard."""
    world.model("AAA", 1, "2026-12-18")
    world.model("AAA", 5, None)
    world.model("BBB", 1, "2026-12-15")
    world.model("BBB", 5, "2026-12-16")
    world.model("CCC", 1, "2026-12-17")


LATE_FIRST = ["AAA_5", "BBB_1", "BBB_5", "CCC_1", "AAA_1"]


def test_one_late_model_does_not_bring_the_up_to_date_models_of_its_asset(world):
    _mixed(world)
    assert world.order() == LATE_FIRST


def test_the_pass_really_computes_the_late_models_first(world):
    """La boucle regroupe les candidats par actif : l'ordre de la liste seul n'aurait aucun effet."""
    _mixed(world)
    summary = world.night()
    assert world.calls == LATE_FIRST and len(summary.successes) == 5


def test_an_asset_keeps_its_horizons_together_in_each_group(world):
    world.model("AAA", 1, "2026-12-10")
    world.model("BBB", 1, "2026-12-11")
    world.model("AAA", 5, "2026-12-16")
    world.model("AAA__val", 1, "2026-12-14")
    assert world.order() == ["AAA_1", "AAA_5", "AAA__val_1", "BBB_1"]


def test_a_pass_without_order_still_groups_the_labels_of_an_asset(world):
    """L'app et les fonds envoient les candidats dans l'ordre de la base, où `C__val` vient après `CAT`."""
    c, cat, c_val = world.model("C", 1, None), world.model("CAT", 1, None), world.model("C__val", 1, None)
    refresh.run_daily_predictions([c, cat, c_val], predict_live_fn=world.predict, db_path=world.db, once_per_close=True)
    assert world.calls == ["C_1", "C__val_1", "CAT_1"]


def test_an_asset_reserved_elsewhere_loses_no_model_of_either_group(world, monkeypatch):
    _mixed(world)
    monkeypatch.setattr(refresh, "RESERVED_WAIT_MAX_S", 0.03)
    with Holder(str(refresh.asset_lock_path("AAA", world.db))):
        summary = world.night()
    assert world.calls == ["BBB_1", "BBB_5", "CCC_1", "AAA_5", "AAA_1"]
    assert sorted(o.candidate.run_id for o in summary.outcomes) == sorted(world.candidates)


def test_a_late_asset_released_in_time_is_computed_before_the_other_group(world):
    _mixed(world)
    with Holder(str(refresh.asset_lock_path("AAA", world.db))) as holder:
        real = world.predict

        def predict(run_id, db_path=None):
            if run_id == "BBB_5":
                holder.proc.stdin.close()
                holder.proc.wait(timeout=10)
            return real(run_id, db_path)

        world.predict = predict
        world.night()
    assert world.calls == ["BBB_1", "BBB_5", "AAA_5", "CCC_1", "AAA_1"]


def test_the_time_limit_between_the_two_groups_counts_every_deferred_model(world):
    _mixed(world)
    limit = _at(22, 21)
    world_clock = lambda: limit if len(world.calls) >= 3 else limit - timedelta(hours=1)
    summary = world.night(stop_at=limit, clock=world_clock)
    assert world.calls == LATE_FIRST[:3] and "2 prédiction(s) reportée(s)" in summary.stopped


@pytest.mark.parametrize("outcome", [RuntimeError("colonnes absentes"), ShortHistoryError("AAA", 10, 100, 1), "muet"],
                         ids=["échec", "sauté", "réussi sans signal"])
def test_a_model_that_never_gives_a_signal_does_not_stay_first(world, outcome):
    world.model("AAA", 1, None)
    world.model("BBB", 1, "2026-12-15")
    world.outcome["AAA_1"] = outcome
    limit = _at(22, 21)
    world.night(stop_at=limit, clock=lambda: limit if world.calls else limit - timedelta(hours=1))
    assert world.calls == ["AAA_1"]                                             # la nuit n'a eu le temps que de lui

    world.now = _at(23)
    assert world.order() == ["BBB_1", "AAA_1"]
    world.night()
    assert world.calls == ["BBB_1", "AAA_1"]                                    # retenté, mais après les autres


def test_a_model_without_signal_comes_back_among_the_late_ones(world):
    """Essayé le 22 (séance du 21) : de nouveau en retard au bout de trois séances, donc avant un modèle à jour."""
    world.model("AAA", 1, None)
    world.outcome["AAA_1"] = RuntimeError("colonnes absentes")
    world.night()
    world.model("BBB", 1, "2026-12-18")
    world.now = _at(23)
    assert world.order() == ["BBB_1", "AAA_1"]
    world.model("CCC", 1, "2026-12-23")
    world.now = _at(28)                                                         # dernière séance close : le vendredi 25
    assert world.order() == ["BBB_1", "AAA_1", "CCC_1"]


def test_a_model_that_kills_the_pass_is_not_first_the_next_night(world):
    world.model("AAA", 1, None)
    world.model("BBB", 1, "2026-12-15")
    world.outcome["AAA_1"] = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        world.night()
    assert world.order() == ["BBB_1", "AAA_1"]


def test_an_unreadable_attempt_file_stops_nothing_and_repairs_itself(world):
    _mixed(world)
    path = refresh.attempts_path(world.db)
    path.write_text("{coupé", encoding="utf-8")
    assert world.order() == LATE_FIRST
    assert len(world.night().successes) == 5
    assert set(refresh.read_attempts(world.db)) >= set(world.calls[1:])


def test_an_injected_prediction_leaves_no_attempt(world):
    a = world.model("AAA", 1, None)
    refresh.run_daily_predictions([a], predict_live_fn=world.predict, db_path=world.db, once_per_close=True)
    assert not refresh.attempts_path(world.db).exists()


def test_old_attempts_are_forgotten(world):
    world.model("AAA", 1, None)
    world.night()
    world.candidates.clear()
    world.now = datetime(2027, 3, 1, 15, tzinfo=UTC)
    world.model("BBB", 1, None)
    world.night()
    assert set(refresh.read_attempts(world.db)) == {"BBB_1"}


def test_a_passing_read_error_does_not_erase_the_attempts(world, monkeypatch):
    """Un antivirus qui tient le fichier un instant : cet essai n'est pas noté, les autres restent."""
    a, b, c = (world.model(target, 1, None) for target in ("AAA", "BBB", "CCC"))
    refresh._note_attempt(a, world.db)
    refresh._note_attempt(b, world.db)
    real = refresh.Path.read_text

    def refused(path, *args, **kwargs):
        if path == refresh.attempts_path(world.db):
            raise PermissionError("fichier tenu")
        return real(path, *args, **kwargs)

    with monkeypatch.context() as patched:
        patched.setattr(refresh.Path, "read_text", refused)
        assert refresh.read_attempts(world.db) == {}                            # l'ordre s'en passe
        refresh._note_attempt(c, world.db)
    assert set(refresh.read_attempts(world.db)) == {"AAA_1", "BBB_1"}
