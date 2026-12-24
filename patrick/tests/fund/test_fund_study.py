"""IM15 : un fonds de test qui suit une étude robuste du laboratoire, séance après séance."""
from __future__ import annotations

import datetime as dt
import json

import fund_support as fs
import numpy as np
import pandas as pd
import pytest

from patrick.fund import autopilot, fees, service, store, study
from patrick.strategylab import jobs
from patrick.strategylab import service as lab

START = dt.date(2026, 1, 5)
RUN_ID = "abcdef012345"


@pytest.fixture(autouse=True)
def _quotes(monkeypatch):
    fs.install(monkeypatch)


def _wave(phase: float, idx=fs.IDX) -> pd.DataFrame:
    close = 100 + 10 * np.sin(np.arange(len(idx)) / 2.0 + phase)
    return pd.DataFrame({"open": close, "high": close, "low": close, "close": close, "volume": 1e6}, index=idx)


SERIES = {"MC.PA": _wave(0.0), "TTE.PA": _wave(1.5), "AAPL": _wave(3.0)}


def fetch(symbol):
    return SERIES.get(symbol)


def spec(**kw):
    return lab.normalise({"name": "Vague", "symbols": ["MC.PA", "TTE.PA", "AAPL"], "start": "2025-07-01", "end": "2025-12-31", "benchmark": "__EQUAL__",
                          "template": "custom", "rebalance": "weekly",
                          "rules": {"long_entry": {"all": [{"left": {"ind": "price"}, "op": ">", "right": {"ind": "sma", "n": 5}}]},
                                    "long_exit": {"all": [{"left": {"ind": "price"}, "op": "<", "right": {"ind": "sma", "n": 5}}]}}, **kw})


def saved(monkeypatch, state="robust", **kw):
    run = {"spec": spec(), "verdict": {"state": state}, "universe": [{"symbol": "MC.PA", "source": "Yahoo"}], "strategy": {"sizing": {}}, **kw}
    monkeypatch.setattr(jobs, "load_run", lambda run_id: run if run_id == RUN_ID else None)
    return run


@pytest.fixture
def sid(conn, monkeypatch):
    saved(monkeypatch)
    return study.create(conn, RUN_ID, 50_000, START)


def _orders(conn, sid):
    return [(o["ts"], o["symbol"], o["action"], o["side"], round(o["quantity"], 6)) for o in store.list_orders(conn, sid)]


def test_a_night_by_night_follow_and_a_single_catch_up_place_the_same_orders(conn, sid, monkeypatch):
    # Les frais estimés se tirent d'après l'identifiant, aléatoire, du fonds : quelques centimes d'écart font ou non acheter un titre de plus.
    monkeypatch.setattr(fees, "make_seed", lambda *parts: 1)
    days = [d.date() for d in fs.IDX if START <= d.date() <= dt.date(2026, 2, 10)]
    for day in days:
        study.run(conn, sid, day, fetch)
    nightly = _orders(conn, sid)
    store.set_study(conn, sid, {**store.get_study(conn, sid), "enabled": False})
    other = study.create(conn, RUN_ID, 50_000, START)
    study.run(conn, other, days[-1], fetch)
    assert _orders(conn, other) == nightly and len(nightly) > 10
    assert {o[2] for o in nightly} >= {"open", "close"}
    assert min(o[0] for o in nightly) == START.isoformat() and max(o[0] for o in nightly) < days[-1].isoformat()
    before = _orders(conn, other)
    assert study.run(conn, other, days[-1], fetch)["sessions"] == 0 and _orders(conn, other) == before


def test_the_positions_held_match_the_study(conn, sid):
    today = dt.date(2026, 2, 10)
    report = study.run(conn, sid, today, fetch)
    assert report["refused"] == [] and report["waiting"] is None
    target = study._targets(spec(), today, "2026-02-08", fetch)[-1]
    snap = service.strategy_snapshot(conn, store.get_strategy(conn, sid), dt.date.fromisoformat(target["day"]))
    held = {p["symbol"] for p in snap["positions"] if p["status"] == "open"}
    assert held == {s for s, w in target["weights"].items() if w > 0}
    assert all(0 <= w <= 0.34 for w in target["weights"].values())


def _held(sessions):
    return [{k for k, w in t["weights"].items() if w} for t in sessions[:11]]


def test_the_signal_never_sees_the_session_it_trades(conn):
    today = dt.date(2026, 2, 10)
    truth = study._targets(spec(), today, "2026-01-04", fetch)
    # les cours de la séance d'exécution et des suivantes changent : sa décision reste la même
    cut = pd.Timestamp(truth[10]["day"])
    bent = {s: df.assign(close=np.where(df.index >= cut, df["close"] * 3, df["close"])) for s, df in SERIES.items()}
    other = study._targets(spec(), today, "2026-01-04", bent.get)
    assert _held(other) == _held(truth) and len({frozenset(h) for h in _held(truth)}) > 1


def test_a_closed_market_never_looks_like_a_delisted_share(conn):
    """MC.PA n'a pas coté la veille : l'étude attend au lieu de la croire radiée et de la vendre."""
    today = dt.date(2026, 2, 10)
    late = {**SERIES, "MC.PA": SERIES["MC.PA"][SERIES["MC.PA"].index < "2026-02-09"]}
    assert study._targets(spec(), today, "2026-02-01", late.get) == [t for t in study._targets(spec(), today, "2026-02-01", fetch) if t["day"] < "2026-02-09"]


def test_missing_quotes_write_nothing_and_are_retried(conn, sid):
    with pytest.raises(store.FundError, match="TTE.PA"):
        study.run(conn, sid, dt.date(2026, 1, 9), lambda s: None if s == "TTE.PA" else SERIES[s])
    state = store.get_study(conn, sid)
    assert "TTE.PA" in state["error"] and state["last_session"] is None and _orders(conn, sid) == []
    assert study.run(conn, sid, dt.date(2026, 1, 9), fetch)["sessions"] == 4 and store.get_study(conn, sid)["error"] is None


def test_an_interrupted_session_does_not_repeat_its_orders(conn, sid, monkeypatch):
    real, seen = service.place_order, []

    def cut(c, req, today=None):
        if len(seen) == 1:
            raise KeyboardInterrupt
        seen.append(req)
        return real(c, req, today)
    monkeypatch.setattr(service, "place_order", cut)
    with pytest.raises(KeyboardInterrupt):
        study.run(conn, sid, dt.date(2026, 1, 13), fetch)
    monkeypatch.setattr(service, "place_order", real)
    study.run(conn, sid, dt.date(2026, 1, 13), fetch)
    notes = [o["note"] for o in store.list_orders(conn, sid)]
    assert len(notes) == len(set(notes)) > 1


def test_a_short_target_becomes_a_cfd_and_flips(conn, sid):
    strategy = store.get_strategy(conn, sid)
    weights = {"day": "2026-01-06", "weights": {"MC.PA": -0.3, "TTE.PA": 0.3}, "all": True, "moved": []}
    assert study._session(conn, strategy, weights, True, fs.TODAY) == (2, [])
    flip = {"day": "2026-01-08", "weights": {"MC.PA": 0.3, "TTE.PA": -0.3}, "all": False, "moved": ["MC.PA", "TTE.PA"]}
    assert study._session(conn, strategy, flip, False, fs.TODAY) == (4, [])
    snap = service.strategy_snapshot(conn, strategy, fs.TODAY)
    assert {(p["symbol"], p["side"], p["kind"]) for p in snap["positions"] if p["status"] == "open"} == {("MC.PA", "long", "equity"), ("TTE.PA", "short", "cfd")}


@pytest.mark.parametrize(("change", "why"), [
    ({"state": "fragile"}, "robuste"),
    ({"universe": [{"symbol": "X", "source": "fichier"}]}, "fichier importé"),
    ({"strategy": {"pair": True}}, "paire"),
    ({"strategy": {"sizing": {"leverage": 2}}}, "emprunte"),
    ({"spec": {"name": "x", "execution": {"lag": 0}}}, "jour même"),
])
def test_only_a_robust_study_that_can_be_followed(conn, monkeypatch, change, why):
    saved(monkeypatch, **change)
    with pytest.raises(store.FundError, match=why):
        study.create(conn, RUN_ID, 50_000, START)
    assert store.list_strategies(conn) == []


def test_one_fund_per_study_then_stop(conn, sid):
    with pytest.raises(store.FundError, match="déjà suivie"):
        study.create(conn, RUN_ID, 50_000, START)
    with pytest.raises(store.FundError, match="introuvable"):
        study.create(conn, "autre", 50_000, START)
    study.stop(conn, sid)
    assert study.run_all(conn, dt.date(2026, 1, 9)) == []


def test_the_nightly_cycle_runs_it_once_and_only_on_the_pilot_pc(conn, sid, monkeypatch):
    seen = []
    monkeypatch.setattr(study, "run", lambda c, s, today=None, fetch=None: seen.append(s) or {"sessions": 1, "placed": 0, "refused": [], "waiting": None})
    autopilot.run_all(conn, fs.TODAY, needs_rl=False)
    autopilot.run_all(conn, fs.TODAY, needs_rl=True)
    assert seen == [sid]
    monkeypatch.setattr(autopilot.settings_mod, "fund_pilot", lambda: False)
    autopilot.run_all(conn, fs.TODAY, needs_rl=False)
    assert seen == [sid]


def test_the_page_creates_shows_and_stops_a_follow_up(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from patrick.webapp.app import app

    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "f.db"))
    fs.freeze_today(monkeypatch)
    saved(monkeypatch)
    index = [{"id": RUN_ID, "name": "<b>Vague</b>", "start": "2025-07-01", "end": "2025-12-31", "n_symbols": 3, "verdict": "robust"},
             {"id": "f" * 12, "name": "Faible", "verdict": "fragile"}]
    monkeypatch.setattr(jobs, "list_runs", lambda: index)
    client = TestClient(app)
    page = client.get("/fonds").text
    assert f'value="{RUN_ID}"' in page and "f" * 12 not in page and "<b>Vague" not in page
    bad = client.post("/api/fund/studies", json={"run_id": RUN_ID, "capital": 10})
    assert bad.status_code == 400 and "trop petit" in json.dumps(bad.json(), ensure_ascii=False)
    sid = client.post("/api/fund/studies", json={"run_id": RUN_ID, "capital": 20_000}).json()["strategy_id"]
    panel = client.get(f"/api/fund/strategies/{sid}/panel").text
    assert "Suit l&#39;étude" in panel and 'data-act="study-stop"' in panel
    assert client.delete(f"/api/fund/strategies/{sid}/study").status_code == 200
    assert 'data-act="study-stop"' not in client.get(f"/api/fund/strategies/{sid}/panel").text
