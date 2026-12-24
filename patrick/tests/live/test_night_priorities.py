"""AM21 (23/12/2026) : la passe bornée prend d'abord les modèles suivis (listes de suivi, champions qui ont un challenger en ombre), puis les
retards, puis le reste ; et une part de la nuit est réservée aux ombres, qui attendaient sinon toujours (124 reportées sur 124)."""
from __future__ import annotations

from datetime import timedelta

import pytest
from test_pass_failures_and_shadows import NOW, _World

from patrick.live import plan, refresh
from patrick.tracking import live_computed, watchlists


@pytest.fixture
def world(tmp_path, monkeypatch):
    w = _World(tmp_path, monkeypatch)
    yield w
    w.conn.close()


def _cands(world, *targets):
    out = []
    for target in targets:
        trial = world.conn.execute("SELECT trial_id FROM trial WHERE run_id = ?", (f"{target}_1",)).fetchone()[0]
        out.append(refresh.PredictCandidate(target, 1, f"{target}_1", trial, "x.joblib"))
    return out


def test_followed_models_come_before_the_late_ones(world):
    for target in ("AAA", "BBB", "CCC"):
        world.add(target)
    world.shadow("DDD")
    watchlists.create(world.conn, "Suivi", ["CCC"])
    order = refresh.order_stalest_first(_cands(world, "AAA", "BBB", "CCC", "DDD"), world.db)
    assert [c.target for c in order] == ["CCC", "DDD", "AAA", "BBB"] and [c.followed for c in order] == [True, True, False, False]
    world.run(*order)
    assert world.calls == ["CCC_1", "DDD_1", "AAA_1", "BBB_1"], "la boucle garde cet ordre"


def test_an_unreadable_list_of_followed_models_keeps_the_rest_of_the_order(world, caplog):
    world.add("AAA")
    world.conn.execute("DROP TABLE watchlist")
    assert [c.target for c in refresh.order_stalest_first(_cands(world, "AAA"), world.db)] == ["AAA"]
    assert "ÉTAPE EN ÉCHEC step=modèles suivis" in caplog.text


def test_the_oldest_shadows_come_first_and_an_asset_stays_together(world):
    for target in ("AAA", "BBB", "CCC"):
        world.shadow(target)
    live_computed.record(world.conn, live_computed.key("AAA_1_s", "shadow"), "2026-12-18")
    live_computed.record(world.conn, live_computed.key("BBB_1_s", "shadow"), "2026-12-10")
    world.shadows()
    assert world.calls == ["CCC_1_s", "BBB_1_s", "AAA_1_s"]


def test_the_slot_is_a_share_of_the_night_and_too_short_an_evening_has_none():
    stop = NOW + timedelta(hours=20)
    assert refresh.shadow_slot_end(NOW, stop) == NOW + timedelta(hours=20 * refresh.SHADOW_SHARE)
    assert refresh.shadow_slot_end(NOW, None) is None and refresh.shadow_slot_end(NOW, NOW + timedelta(minutes=20)) is None


def test_shadows_of_the_slot_are_counted_once_and_never_retried_the_same_night(world):
    for target in ("AAA", "BBB", "CCC"):
        world.shadow(target)
    world.errors = {"AAA_1_s": RuntimeError("boum")}
    stop = NOW + timedelta(hours=20)
    tried = {}
    refresh.shadow_slot(world.db, stop, tried, predict_live_fn=world.predict, once_per_close=True, track_failures=True,
                        clock=lambda: NOW if len(world.calls) < 2 else NOW + timedelta(hours=10))
    assert tried == {"AAA_1_s": "failed", "BBB_1_s": "ok"}
    late = world.shadows(stop_at=stop, clock=lambda: stop, tried=tried)
    assert world.calls == [] and (late["ok"], late["failed"], late["deferred"]) == (1, 1, 1)
    last = world.shadows(tried=tried)
    assert world.calls == ["CCC_1_s"] and (last["ok"], last["failed"], last["deferred"]) == (2, 1, 0)


def test_no_shadow_is_tried_when_the_disk_is_full(world, monkeypatch):
    world.shadow("AAA")
    monkeypatch.setattr(refresh, "_stop_for_low_space", lambda *a: "plus de place")
    tried = {}
    refresh.shadow_slot(world.db, NOW + timedelta(hours=20), tried, predict_live_fn=world.predict, clock=lambda: NOW)
    assert tried == {} and world.calls == []


def test_the_dry_run_serves_the_shadows_that_the_long_queue_used_to_push_back(world, monkeypatch):
    targets = [f"T{i:02d}" for i in range(40)]
    for target in targets:
        world.add(target)
    world.shadow("ZZZ")
    monkeypatch.setattr(refresh, "find_predictable_candidates", lambda conn, base_dir=None: _cands(world, *targets, "ZZZ"))
    monkeypatch.setattr(refresh, "split_for_funds", lambda cs, db_path=None: (cs[:1], cs[1:]))
    out = plan.simulate(world.db, now=NOW, stop_at=NOW + timedelta(hours=10), seconds_per_model=1800.0)
    assert out["shadows"] == {"n": 1, "deferred": 0} and out["rest"]["deferred"] > 0
    assert out["rest"]["models"][0]["target"] == "ZZZ" and out["rest"]["models"][0]["followed"]
