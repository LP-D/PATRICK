"""Options de l'ADR 0054 (régime européen, exposition en stress, zone sans ordre, parité signée) : éteintes, rien ne change ; allumées, elles
font ce qu'elles disent. Aucun réseau."""
from __future__ import annotations

import datetime as dt
import json

import fund_support as fs
import numpy as np
import pandas as pd
import pytest
from test_fund_selection import World

from patrick.fund import autopilot, regime, risk_parity, signal_score, store, systematic

TODAY = dt.date(2026, 1, 16)
SIGNALS = [("2026-01-12", 3, 0.6), ("2026-01-13", 3, 0.6), ("2026-01-15", 0, 0.6)]


@pytest.fixture(autouse=True)
def _quotes(monkeypatch):
    fs.install(monkeypatch)


@pytest.fixture
def world(conn, monkeypatch):
    return World(conn, monkeypatch)


def _fund(conn, **settings) -> str:
    sid = store.create_strategy(conn, "Pilote", "CTO", 100_000, "2026-01-05")
    autopilot.configure(conn, sid, {"tier": "large", **settings})
    return sid


def _stress(monkeypatch, label="STRESS"):
    monkeypatch.setattr(regime, "for_wrapper", lambda conn, wrapper, today: label and {"label": label})


# --------------------------------------------------------------------------- éteintes : rien ne change

def test_off_the_options_leave_no_trace_in_settings_rules_or_plan(conn, world, monkeypatch):
    def forbidden(*a, **kw):
        raise AssertionError("régime lu alors que l'option est éteinte")
    monkeypatch.setattr(regime, "for_wrapper", forbidden)
    world.cell("AAPL", 3, live=SIGNALS)
    sid = _fund(conn)
    explicit = autopilot.Settings.from_dict({"stress_exposure": 1.0, "no_trade_multiple": 0.0}).to_dict()

    assert explicit == autopilot.Settings.from_dict({}).to_dict()
    assert not {"stress_exposure", "no_trade_multiple"} & set(store.get_autopilot(conn, sid)["settings"])
    plan = autopilot.preview(conn, sid, TODAY)
    assert "stress" not in plan and "min_conviction" not in plan["selected"][0]
    autopilot.run(conn, sid, TODAY)
    (rule,) = systematic.list_rules(conn, sid)
    assert rule["config"]["signal"] == {"mode": "direction", "min_confidence": 0.0}


@pytest.mark.parametrize("short", [True, False])
@pytest.mark.parametrize("sessions", [1, 5, None])
def test_without_a_band_the_events_are_those_of_a_band_every_signal_passes(short, sessions):
    days = pd.bdate_range("2026-01-01", periods=250)
    signals = pd.Series(np.random.default_rng(3).choice([-1.0, 0.0, 1.0], 250), index=days)
    strong = dict.fromkeys(days, True)
    assert systematic.decide_directional(signals, short, sessions) == systematic.decide_directional(signals, short, sessions, strong=strong,
                                                                                                    hold_on_weak=True)


@pytest.mark.parametrize("patch", [{"stress_exposure": 0}, {"stress_exposure": 1.2}, {"no_trade_multiple": -1}, {"no_trade_multiple": 99},
                                   {"no_trade_multiple": 1, "combo": {"rl": False, "vol": True}}])
def test_bad_option_values_are_refused(patch):
    with pytest.raises(store.FundError, match=next(iter(patch))):
        autopilot.Settings.from_dict(patch)


# --------------------------------------------------------------------------- QT7

@pytest.mark.parametrize("label, factor", [("STRESS", 0.5), ("CRASH", 0.5), ("NORMAL", 1.0), (None, 1.0)])
def test_stress_reduces_the_sizes_and_nothing_else(conn, world, monkeypatch, label, factor):
    world.cell("AAPL", 3, live=SIGNALS)
    base = autopilot.preview(conn, _fund(conn), TODAY)["selected"][0]
    _stress(monkeypatch, label)
    plan = autopilot.preview(conn, _fund(conn, stress_exposure=0.5), TODAY)
    assert plan["stress"] == {"regime": label, "exposure": factor}
    assert plan["selected"][0]["notional"] == pytest.approx(base["notional"] * factor) and plan["selected"][0]["weight"] == base["weight"]


def test_the_regime_of_a_fund_never_reads_after_today(conn, monkeypatch):
    from patrick.fund import prices
    idx = pd.bdate_range("2024-06-03", periods=500)
    close = pd.Series(4000 * np.exp(np.cumsum(np.random.default_rng(0).normal(0.0005, 0.005, 500))), index=idx)
    today = idx[400].date()
    seen = []
    monkeypatch.setattr(prices, "ensure_bars", lambda c, s: seen.append(s) or type("B", (), {"df": close.to_frame("close")})())
    before = regime.for_wrapper(conn, "PEA", today)
    close.iloc[401:] *= 0.5
    assert before is not None and before["day"] == today.isoformat() and regime.for_wrapper(conn, "PEA", today) == before
    assert set(seen) == {regime.EUROPE}


# --------------------------------------------------------------------------- QT6

def test_the_european_regime_reads_realised_volatility_and_says_so_without_a_vix():
    rng = np.random.default_rng(1)
    rets = np.r_[rng.normal(0.0005, 0.005, 400), rng.normal(-0.004, 0.03, 20)]
    px = 5000 * np.exp(np.cumsum(rets))
    days = [d.date().isoformat() for d in pd.bdate_range("2025-01-01", periods=len(px))]
    asked = []
    out = regime.current_europe(lambda s: asked.append(s) or {"dates": days, "closes": list(px)})
    assert asked == ["^STOXX50E"] and out["label"] == "CRASH"
    assert out["vix"] == pytest.approx(out["vol20"] * 100) and "vix" not in out["triggers"] and "vol20" in out["triggers"]
    assert regime.current_europe(lambda s: {"dates": [], "closes": []}) is None


# --------------------------------------------------------------------------- QT8

def test_a_weak_opposite_signal_neither_closes_nor_reverses():
    days = pd.bdate_range("2026-01-05", periods=3)
    signals = pd.Series([1.0, -1.0, 1.0], index=days)
    strong = {days[0]: True, days[1]: False, days[2]: False}
    plain = systematic.decide_directional(signals, True, 5)
    band = systematic.decide_directional(signals, True, 5, strong=strong, hold_on_weak=True)
    assert [e["action"] for e in plain] == ["open", "close", "open", "close", "open", "close"]
    assert [e["action"] for e in band] == ["open", "close"] and band[-1]["reason"] == "horizon"
    assert band[-1]["signal"] == plain[-1]["signal"]                   # le signal faible de même sens a renouvelé, sans ordre


def test_the_threshold_is_the_conviction_that_pays_the_round_trip():
    bar = signal_score.min_conviction(0.004, 0.02, 4, 1.0)
    assert bar * np.sqrt(2 / np.pi) * 0.02 * 2 == pytest.approx(0.004)
    assert signal_score.min_conviction(0.004, 0.02, 4, 2.0) == pytest.approx(2 * bar)


def test_the_threshold_stays_the_one_of_the_rule_s_creation(conn, world):
    world.cell("AAPL", 3, live=SIGNALS)
    sid = _fund(conn, no_trade_multiple=1.0)
    autopilot.run(conn, sid, TODAY)
    (rule,) = systematic.list_rules(conn, sid)
    bar = rule["config"]["signal"]["min_conviction"]
    assert bar > 0
    autopilot.configure(conn, sid, {"tier": "large", "no_trade_multiple": 1.0, "gross": 0.5})    # taille, donc coût relatif, différents
    autopilot.run(conn, sid, TODAY)
    (again,) = systematic.list_rules(conn, sid)
    assert again["rule_id"] == rule["rule_id"] and again["config"]["signal"]["min_conviction"] == bar


def test_a_rule_with_a_band_only_trades_the_strong_signals(conn, world):
    trial = world.cell("AAPL", 3, live=[("2026-01-07", 3, 0.2), ("2026-01-08", 3, 0.7), ("2026-01-09", 0, 0.2)])
    cfg = {"trial_id": trial, "segment": "live", "allow_short": True, "signal": {"mode": "direction", "min_conviction": 0.5},
           "hold": {"mode": "horizon", "sessions": 3}, "instrument": {"kind": "cfd", "symbol": "AAPL"}, "sizing": {"quantity": 1}}
    events = systematic._events(conn, systematic.validate_config(cfg))
    assert events[0]["signal"] == "2026-01-08" and [e["action"] for e in events] == ["open", "close"]
    with pytest.raises(store.FundError, match="horizon"):
        systematic.validate_config({**cfg, "hold": {"mode": "signal"}})
    assert json.loads(json.dumps(systematic.validate_config(cfg)))["signal"]["min_conviction"] == 0.5


# --------------------------------------------------------------------------- QT9

def _cov(rho: float) -> np.ndarray:
    return np.array([[1, rho, 0], [rho, 1, 0], [0, 0, 1]]) * 1e-4


def test_the_solver_equalises_risk_even_with_a_strong_negative_correlation():
    vix_like = np.array([[1.0, -0.8, -0.7], [-0.8, 1.0, 0.9], [-0.7, 0.9, 1.0]]) * np.outer([0.07, 0.01, 0.01], [0.07, 0.01, 0.01])
    w = risk_parity.erc_weights(vix_like)
    assert risk_parity.risk_contributions(w, vix_like) == pytest.approx(np.full(3, 1 / 3), abs=1e-8) and w.max() < 0.6


def test_a_hedged_pair_weighs_more_than_two_bets_in_the_same_direction():
    same, hedged = (risk_parity.signed_erc_weights(_cov(0.9), s) for s in ([1, 1, 1], [1, -1, 1]))
    assert same == pytest.approx(risk_parity.erc_weights(_cov(0.9))) and same[2] > same[0]
    assert hedged[0] == pytest.approx(hedged[1]) and hedged[0] > hedged[2]
    assert hedged == pytest.approx(risk_parity.erc_weights(_cov(-0.9)))


def test_the_sign_is_the_last_signal_and_long_only_funds_stay_long():
    def model(target, direction, short=True):
        return {"target": target, "allow_short": short, "last_signal": {"direction": direction}}
    models = [model("A", "DOWN"), model("B", "UP"), model("C", "DOWN", short=False), model("D", "DOWN"), model("D", "UP")]
    assert autopilot._signs(models, ["A", "B", "C", "D"]) == [-1.0, 1.0, 1.0, 1.0]


# --------------------------------------------------------------------------- PR3

def test_there_is_one_definition_of_up():
    from patrick.models import calibration
    from patrick.simulate import engine
    assert signal_score.UP_CLASSES == calibration.UP_CLASSES == engine._UP_CLASSES
