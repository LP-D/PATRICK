"""Fonds, chantier 3 : mode systématique « modèle ML avec seuils ». Aucun réseau."""
from __future__ import annotations

import datetime as dt
import json

import fund_support as fs
import pandas as pd
import pytest

from patrick.fund import service, store, systematic
from patrick.tracking import db as trackdb

TODAY = dt.date(2026, 1, 16)

# jour du signal -> score haussier (P(hausse) du modèle)
SCORES = {"2026-01-05": 0.55, "2026-01-06": 0.65, "2026-01-07": 0.58, "2026-01-08": 0.45, "2026-01-09": 0.50,
          "2026-01-12": 0.70, "2026-01-13": 0.62, "2026-01-14": 0.40, "2026-01-15": 0.61}


@pytest.fixture(autouse=True)
def _quotes(monkeypatch):
    fs.install(monkeypatch)


def _model(conn, scores=SCORES, segment="holdout", with_p_up=True) -> int:
    trackdb.upsert_snapshot(conn, "snap1", "hash1", None, None, None)
    trackdb.create_run(conn, "run1", target="^GSPC", horizon=5, snapshot_id="snap1", config_json="{}",
                       config_hash="h", git_sha="sha", seed=42)
    trial_id = trackdb.create_trial(conn, "run1", "GLOBAL", "XGBoost", "SMOTE", 3, "shap")
    for ts, score in scores.items():
        y_pred, proba = (3, score) if score >= 0.5 else (0, 1 - score)    # classe 3 = hausse forte, 0 = baisse forte
        conn.execute("INSERT INTO prediction (trial_id, ts, split, y_true, y_pred, y_proba, p_up) VALUES (?, ?, ?, 3, ?, ?, ?)",
                     (trial_id, ts, segment, y_pred, proba, score if with_p_up else None))
    conn.commit()
    return trial_id


def _config(trial_id, **kw) -> dict:
    cfg = {"trial_id": trial_id, "segment": "holdout", "enter": 0.6, "exit": 0.5, "allow_short": False,
           "instrument": {"kind": "equity", "symbol": "AAPL"}, "sizing": {"amount": 5000}}
    cfg.update(kw)
    return cfg


def _rule(conn, capital=100_000, **kw):
    sid = store.create_strategy(conn, "Macro CTO", "CTO", capital, "2026-01-05")
    tid = _model(conn)
    return sid, systematic.create_rule(conn, sid, "ML seuils", _config(tid, **kw))


# --------------------------------------------------------------------------- machine à états

def _series(values: list[float]) -> pd.Series:
    return pd.Series(values, index=pd.bdate_range("2026-01-05", periods=len(values)))


def _acts(signals):
    return [(s["ts"].strftime("%m-%d"), s["action"], s["side"]) for s in signals]


def test_decide_enters_at_threshold_and_exits_with_hysteresis():
    sig = systematic.decide(_series([0.55, 0.60, 0.55, 0.52, 0.49]), enter=0.6, exit_=0.5, allow_short=False)
    assert _acts(sig) == [("01-06", "open", "long"), ("01-09", "close", "long")]   # 0,55 et 0,52 : on garde


def test_decide_never_shorts_unless_allowed():
    scores = _series([0.30, 0.45, 0.70])
    assert _acts(systematic.decide(scores, 0.6, 0.5, allow_short=False)) == [("01-07", "open", "long")]
    assert _acts(systematic.decide(scores, 0.6, 0.5, allow_short=True)) == [
        ("01-05", "open", "short"), ("01-07", "close", "short"), ("01-07", "open", "long")]


def test_decide_flips_long_to_short_with_two_orders_the_same_day():
    sig = systematic.decide(_series([0.70, 0.55, 0.30]), enter=0.6, exit_=0.5, allow_short=True)
    assert _acts(sig) == [("01-05", "open", "long"), ("01-07", "close", "long"), ("01-07", "open", "short")]


def test_decide_ignores_missing_scores():
    sig = systematic.decide(_series([0.70, float("nan"), 0.55]), enter=0.6, exit_=0.5, allow_short=False)
    assert _acts(sig) == [("01-05", "open", "long")]


# --------------------------------------------------------------------------- configuration

@pytest.mark.parametrize("patch, message", [
    ({"enter": 0.5}, "enter"),
    ({"enter": 1.0}, "enter"),
    ({"exit": 0.7}, "exit"),
    ({"exit": 0.4}, "exit"),
    ({"segment": "demain"}, "segment"),
    ({"instrument": {"kind": "option", "symbol": "AAPL"}}, "instrument"),
    ({"instrument": {"kind": "equity", "symbol": ""}}, "symbole"),
    ({"sizing": {}}, "montant"),
    ({"sizing": {"quantity": 2}}, "montant"),
    ({"allow_short": True}, "découvert"),
])
def test_validate_config_rejects_bad_values(patch, message):
    with pytest.raises(store.FundError, match=message):
        systematic.validate_config(_config(1, **patch))


def test_validate_config_future_needs_root_year_and_month():
    base = _config(1, allow_short=True, sizing={"quantity": 1},
                   instrument={"kind": "future", "spec": {"root": "ES", "year": 2026, "month": 12}})
    assert systematic.validate_config(base)["instrument"]["spec"]["month"] == 12
    for spec in ({"root": "ES"}, {"root": "ES", "year": 2026, "month": 13}, {"root": "ES", "year": "2026", "month": 12},
                 {"year": 2026, "month": 12}):
        with pytest.raises(store.FundError, match="future"):
            systematic.validate_config({**base, "instrument": {"kind": "future", "spec": spec}})


def test_validate_config_cfd_quantity_is_positive_and_may_be_fractional():
    cfg = _config(1, allow_short=True, instrument={"kind": "cfd", "symbol": "^GSPC", "spec": {"leverage": 2}},
                  sizing={"quantity": 3})
    assert systematic.validate_config(cfg)["sizing"] == {"quantity": 3}
    assert systematic.validate_config({**cfg, "sizing": {"quantity": 1.5}})["sizing"] == {"quantity": 1.5}
    with pytest.raises(store.FundError, match="quantité"):
        systematic.validate_config({**cfg, "sizing": {"quantity": 0}})


def test_create_rule_needs_an_existing_model_with_signals(conn):
    sid = store.create_strategy(conn, "Macro CTO", "CTO", 100_000, "2026-01-05")
    with pytest.raises(store.FundError, match="essai"):
        systematic.create_rule(conn, sid, "x", _config(999))
    tid = _model(conn)
    with pytest.raises(store.FundError, match="signal"):
        systematic.create_rule(conn, sid, "x", _config(tid, segment="live"))


def test_create_rule_counts_the_thresholds_as_a_configuration_tried(conn):
    sid = store.create_strategy(conn, "Macro CTO", "CTO", 100_000, "2026-01-05")
    tid = _model(conn)
    before = conn.execute("SELECT COUNT(*) FROM trial_registry").fetchone()[0]

    rule_id = systematic.create_rule(conn, sid, "ML seuils", _config(tid))

    assert conn.execute("SELECT COUNT(*) FROM trial_registry").fetchone()[0] == before + 1
    assert conn.execute("SELECT COUNT(*) FROM simulation").fetchone()[0] == 1
    assert systematic.get_rule(conn, rule_id)["config"]["enter"] == 0.6


def test_fund_rule_is_a_personal_table_never_synced_to_github(conn):
    from patrick.sync import core as sync
    assert "fund_rule" in sync.personal_tables(conn)


# --------------------------------------------------------------------------- plan

def test_plan_executes_one_session_after_the_signal_and_links_close_to_open(conn):
    _, rule_id = _rule(conn)
    plan = systematic.plan(conn, systematic.get_rule(conn, rule_id))

    assert [(p["signal"], p["action"], p["requested"]) for p in plan] == [
        ("2026-01-06", "open", "2026-01-07"), ("2026-01-08", "close", "2026-01-09"),
        ("2026-01-12", "open", "2026-01-13"), ("2026-01-14", "close", "2026-01-15"),
        ("2026-01-15", "open", "2026-01-16")]
    first_open, first_close = plan[0]["request"], plan[1]["request"]
    assert first_close["position_id"] == first_open["position_id"]
    assert plan[2]["request"]["position_id"] != first_open["position_id"]
    assert first_open["note"] == f"auto:{rule_id}:2026-01-06:open"
    assert first_open["amount"] == 5000 and first_open["symbol"] == "AAPL" and first_open["side"] == "long"
    assert all(p["requested"] > p["signal"] for p in plan)                 # jamais le jour du signal


# --------------------------------------------------------------------------- apply

def test_apply_places_the_orders_at_the_next_session_close(conn):
    sid, rule_id = _rule(conn)

    res = systematic.apply(conn, rule_id, TODAY)

    assert [o["action"] for o in res["placed"]] == ["open", "close", "open", "close", "open"]
    assert res["refused"] == [] and res["pending"] == [] and res["already"] == 0
    orders = store.list_orders(conn, sid)
    assert [(o["ts"], o["action"]) for o in orders] == [
        ("2026-01-07", "open"), ("2026-01-09", "close"), ("2026-01-13", "open"), ("2026-01-15", "close"),
        ("2026-01-16", "open")]
    assert orders[0]["price"] == pytest.approx(fs.price_on("AAPL", "2026-01-07"))
    assert orders[0]["note"] == f"auto:{rule_id}:2026-01-06:open"
    assert orders[1]["position_id"] == orders[0]["position_id"]


def test_apply_twice_never_duplicates_orders(conn):
    sid, rule_id = _rule(conn)
    systematic.apply(conn, rule_id, TODAY)

    again = systematic.apply(conn, rule_id, TODAY)

    assert again["placed"] == [] and again["already"] == 5
    assert len(store.list_orders(conn, sid)) == 5


def test_apply_keeps_a_future_execution_pending_then_places_it_later(conn):
    sid, rule_id = _rule(conn)

    early = systematic.apply(conn, rule_id, dt.date(2026, 1, 15))

    assert [p["signal"] for p in early["pending"]] == ["2026-01-15"]
    assert len(store.list_orders(conn, sid)) == 4
    late = systematic.apply(conn, rule_id, TODAY)
    assert [o["action"] for o in late["placed"]] == ["open"] and late["already"] == 4


def test_apply_reports_refused_orders_and_skips_the_close_of_a_refused_open(conn):
    sid, rule_id = _rule(conn, capital=1000)                  # 5000 € demandés pour 1000 € de capital

    res = systematic.apply(conn, rule_id, TODAY)

    assert res["placed"] == []
    assert len(res["refused"]) == 3 and all(r["reasons"] for r in res["refused"])    # les trois ouvertures
    assert [s["action"] for s in res["skipped"]] == ["close", "close"]               # fermetures sans position
    assert store.list_orders(conn, sid) == []


def test_apply_on_a_cfd_short_rule_opens_and_closes_in_both_directions(conn):
    sid = store.create_strategy(conn, "Macro CTO", "CTO", 100_000, "2026-01-05")
    tid = _model(conn, scores={"2026-01-06": 0.70, "2026-01-07": 0.30, "2026-01-08": 0.55})
    cfg = _config(tid, allow_short=True, instrument={"kind": "cfd", "symbol": "^GSPC", "spec": {"leverage": 2}},
                  sizing={"quantity": 2})
    rule_id = systematic.create_rule(conn, sid, "CFD long/short", cfg)

    res = systematic.apply(conn, rule_id, TODAY)

    assert res["refused"] == [], res["refused"]
    assert [(o["action"], o["side"]) for o in store.list_orders(conn, sid)] == [
        ("open", "long"), ("close", "long"), ("open", "short"), ("close", "short")]


def test_list_rules_returns_the_rules_of_a_strategy(conn):
    sid, rule_id = _rule(conn)
    assert [r["rule_id"] for r in systematic.list_rules(conn, sid)] == [rule_id]
    assert json.loads(conn.execute("SELECT config_json FROM fund_rule").fetchone()[0])["enter"] == 0.6


def test_service_is_the_only_way_orders_are_written(conn, monkeypatch):
    """Les ordres automatiques passent par `service.place_order` (mêmes règles que les manuels)."""
    _, rule_id = _rule(conn)
    calls = []
    real = service.place_order
    monkeypatch.setattr(service, "place_order", lambda c, req, today=None: calls.append(req) or real(c, req, today))

    systematic.apply(conn, rule_id, TODAY)

    assert len(calls) == 5


# --------------------------------------------------------------------------- choix du modèle : AUC / F1, suspects

def _score_the_best_trial(conn, trial_id: int, f1_dir: float, auc: float) -> None:
    trackdb.mark_best_trial(conn, trial_id, artifact_path=None)
    conn.execute("UPDATE run SET status = 'done' WHERE run_id = 'run1'")
    for metric, value in (("F1_dir", f1_dir), ("AUC_ovr_4cls", auc)):
        conn.execute("INSERT INTO fold_metric (trial_id, fold_index, split, metric, value) VALUES (?, 0, 'holdout', ?, ?)",
                     (trial_id, metric, value))
    conn.commit()


def test_available_models_carry_auc_and_f1_for_the_selector(conn):
    tid = _model(conn)
    _score_the_best_trial(conn, tid, f1_dir=0.54, auc=0.58)
    (model,) = systematic.available_models(conn)
    assert (model["auc"], model["f1_dir"], model["suspect"]) == (0.58, 0.54, None)
    assert model["kind"] == "raw"


def test_a_suspect_model_is_flagged_in_the_list_and_refused_at_creation(conn):
    """F1_dir 0,99 = fuite de données : visible dans le sélecteur, jamais tradable."""
    sid = store.create_strategy(conn, "Macro CTO", "CTO", 100_000, "2026-01-05")
    tid = _model(conn)
    _score_the_best_trial(conn, tid, f1_dir=0.99, auc=0.60)
    (model,) = systematic.available_models(conn)
    assert model["suspect"] and "0.99" in model["suspect"]
    with pytest.raises(store.FundError, match="suspect"):
        systematic.create_rule(conn, sid, "x", _config(tid))


def test_the_selector_counts_a_finished_models_history_once_but_sees_new_signals_and_archiving(tmp_path):
    conn = trackdb.connect(str(tmp_path / "selector.db"))
    tid = _model(conn)
    _score_the_best_trial(conn, tid, f1_dir=0.54, auc=0.58)
    statements = []
    conn.set_trace_callback(statements.append)

    def segments():
        statements.clear()
        found = [(m["segments"], m["pup_segments"]) for m in systematic.available_models(conn)]
        return found, sum("AVG(" in s and "FROM prediction" in s for s in statements)

    first, counted = segments()
    assert counted == 1 and first == [({"holdout": len(SCORES)}, {"holdout": len(SCORES)})]
    assert segments() == (first, 0)                                              # l'historique n'est pas recompté

    conn.executemany("INSERT INTO prediction (trial_id, ts, split, y_pred, y_proba, p_up) VALUES (?, ?, 'live', 3, 0.6, ?)",
                     [(tid, "2030-01-02", 0.6), (tid, "2030-01-03", None)])
    ((by_split, with_p),), counted = segments()
    assert counted == 0 and by_split == {"holdout": len(SCORES), "live": 2} and "live" not in with_p          # un signal sans P(hausse)

    conn.execute("DELETE FROM prediction WHERE split = 'holdout'")                # ce que fait l'archivage d'un run
    assert segments()[0] == [({"live": 2}, {})]
    conn.close()


def test_the_simulation_page_offers_ml_models_split_by_family(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from patrick.webapp.app import app

    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "p.db"))
    conn = trackdb.connect(str(tmp_path / "p.db"))
    store.create_strategy(conn, "Macro CTO", "CTO", 100_000, "2026-01-05")
    tid = _model(conn)
    _score_the_best_trial(conn, tid, f1_dir=0.52, auc=0.55)
    conn.close()
    html = TestClient(app).get("/simulate").text
    assert 'id="ml-rule-form"' in html and "Piloter avec un modèle ML entraîné" in html
    assert '<optgroup label="Directionnels' in html
    assert 'data-pup=' in html and 'data-horizon="5"' in html and 'data-symbol="^GSPC"' in html     # ticker prérempli à la sélection
    assert 'data-kind-hint="cfd"' in html and 'name="signal_mode"' in html and 'name="follow_champion"' in html
    assert "AUC 0.550" not in html                                          # le libellé ne porte plus que le nom, l'horizon et p
    assert 'src="/static/ml_rule.js?v=' in html


def test_creating_or_deleting_a_rule_refreshes_the_strategy_stamp(conn):
    sid, rule_id = _rule(conn)
    old = "2000-01-01 00:00:00.000"
    conn.execute("UPDATE fund_strategy SET updated_at = ?", (old,))
    conn.commit()

    assert systematic.delete_rule(conn, rule_id)

    assert conn.execute("SELECT updated_at FROM fund_strategy WHERE strategy_id = ?", (sid,)).fetchone()[0] > old
    conn.execute("UPDATE fund_strategy SET updated_at = ?", (old,))
    conn.commit()
    systematic.create_rule(conn, sid, "Encore", _config(conn.execute("SELECT trial_id FROM trial").fetchone()[0]))
    assert conn.execute("SELECT updated_at FROM fund_strategy WHERE strategy_id = ?", (sid,)).fetchone()[0] > old


# --------------------------------------------------------------------------- P(hausse) obligatoire

def test_a_rule_reads_the_recorded_probability_of_a_rise_not_the_confidence_of_the_predicted_class(conn):
    """À 4 classes la confiance d'une prédiction baissière vaut ~0,35 : `1 − confiance` en faisait un score de 0,65, donc un LONG."""
    trackdb.upsert_snapshot(conn, "snap1", "hash1", None, None, None)
    trackdb.create_run(conn, "run1", target="^GSPC", horizon=5, snapshot_id="snap1", config_json="{}",
                       config_hash="h", git_sha="sha", seed=42)
    tid = trackdb.create_trial(conn, "run1", "GLOBAL", "XGBoost", "SMOTE", 3, "shap")
    # classe prédite 0 (baisse forte) à 0,35 de confiance, P(hausse) = 0,30 ; classe prédite 3 à 0,35, P(hausse) = 0,62
    for ts, y_pred, conf, p_up in (("2026-01-05", 0, 0.35, 0.30), ("2026-01-06", 3, 0.35, 0.62)):
        conn.execute("INSERT INTO prediction (trial_id, ts, split, y_true, y_pred, y_proba, p_up) VALUES (?, ?, 'holdout', 3, ?, ?, ?)",
                     (tid, ts, y_pred, conf, p_up))
    conn.commit()
    scores = systematic.load_scores(conn, {"trial_id": tid, "segment": "holdout"})
    assert scores.round(2).tolist() == [0.30, 0.62]             # et non [0,65, 0,35]
    assert systematic.decide(scores, enter=0.6, exit_=0.5, allow_short=True) == [
        {"ts": pd.Timestamp("2026-01-05"), "action": "open", "side": "short", "score": 0.30},
        {"ts": pd.Timestamp("2026-01-06"), "action": "close", "side": "short", "score": 0.62},
        {"ts": pd.Timestamp("2026-01-06"), "action": "open", "side": "long", "score": 0.62}]


def test_a_model_without_the_probability_of_a_rise_cannot_back_a_threshold_rule_but_a_direction_rule(conn):
    sid = store.create_strategy(conn, "Macro CTO", "CTO", 100_000, "2026-01-05")
    tid = _model(conn, with_p_up=False)
    _finish(conn, tid)
    with pytest.raises(store.FundError, match=r"P\(hausse\)"):
        systematic.create_rule(conn, sid, "ML seuils", _config(tid))
    (offered,) = systematic.available_models(conn)                                  # il est proposé : tous les modèles le sont
    assert offered["trial_id"] == tid and offered["segments"] == {"holdout": len(SCORES)} and offered["pup_segments"] == {}
    with pytest.raises(store.FundError, match=r"P\(hausse\)"):
        systematic.load_scores(conn, {"trial_id": tid, "segment": "holdout"})
    direction = {**_config(tid), "signal": {"mode": "direction"}}                   # le mode direction n'a pas besoin de p_up
    assert systematic.create_rule(conn, sid, "Direction", direction)


def _finish(conn, trial_id):
    trackdb.mark_best_trial(conn, trial_id)
    trackdb.finish_run(conn, "run1", status="done", n_trials=1)


def test_a_model_with_the_probability_of_a_rise_is_offered(conn):
    tid = _model(conn)
    _finish(conn, tid)
    assert [m["trial_id"] for m in systematic.available_models(conn)] == [tid]
    assert systematic.p_up_segments(conn, tid) == {"holdout": len(SCORES)}


# --------------------------------------------------------------------------- dimensionnement proportionnel au score

def test_conviction_weight_grows_with_the_distance_to_one_half_and_saturates():
    w = systematic.conviction_weight
    assert w(0.75) == pytest.approx(1.0) and w(0.90) == 1.0 and w(0.25) == pytest.approx(1.0) and w(0.05) == 1.0     # symétrique, plafonné à 1
    assert w(0.62) == pytest.approx(0.48)                                                                              # 0,12 / 0,25
    assert w(0.38) == pytest.approx(0.48)
    assert w(0.51) == 0.25 and w(0.50) == 0.25                                                                         # plancher
    assert w(0.62, saturation=0.62) == 1.0 and w(0.56, saturation=0.62, floor=0.1) == pytest.approx(0.5)


def test_scaled_sizing_rounds_by_instrument():
    s = systematic.scaled_sizing
    assert s({"amount": 5000}, "equity", 0.48) == {"amount": 2400.0}
    assert s({"amount": 1234.567}, "etf", 0.5) == {"amount": 617.28}                         # au centime
    assert s({"quantity": 10}, "future", 0.48) == {"quantity": 5} and s({"quantity": 2}, "future", 0.25) == {"quantity": 1}   # entier >= 1
    assert s({"quantity": 3}, "cfd", 0.5) == {"quantity": 1.5} and s({"quantity": 4}, "cfd", 0.5) == {"quantity": 2}
    assert s({"quantity": 0.0001}, "cfd", 0.25) == {"quantity": systematic.MIN_CFD_QUANTITY}


def test_validate_config_scale_by_score_is_normalised_and_limited_to_threshold_rules():
    base = _config(1)
    assert "scale_by_score" not in systematic.validate_config(base)
    assert systematic.validate_config({**base, "scale_by_score": True})["scale_by_score"] == {"saturation": 0.75, "floor": 0.25}
    assert systematic.validate_config({**base, "scale_by_score": {"saturation": 0.7, "floor": 0.5}})["scale_by_score"] == {
        "saturation": 0.7, "floor": 0.5}
    for bad, message in (({"saturation": 0.5}, "saturation"), ({"saturation": 1.2}, "saturation"), ({"floor": 0}, "floor"),
                         ({"floor": 1.5}, "floor")):
        with pytest.raises(store.FundError, match=message):
            systematic.validate_config({**base, "scale_by_score": bad})
    with pytest.raises(store.FundError, match="proportionnel"):
        systematic.validate_config({**base, "scale_by_score": True, "signal": {"mode": "direction"}})
    with pytest.raises(store.FundError, match="proportionnel"):
        systematic.validate_config({**base, "scale_by_score": True, "hold": {"mode": "horizon", "sessions": 5}})


def test_plan_sizes_each_opening_by_its_own_score_and_leaves_the_close_alone(conn):
    _, rule_id = _rule(conn, scale_by_score={"saturation": 0.7, "floor": 0.1})
    plan = systematic.plan(conn, systematic.get_rule(conn, rule_id))

    opens = [p for p in plan if p["action"] == "open"]
    assert [(p["signal"], p["score"]) for p in opens] == [("2026-01-06", 0.65), ("2026-01-12", 0.70), ("2026-01-15", 0.61)]
    assert [p["request"]["amount"] for p in opens] == pytest.approx([5000 * 0.15 / 0.2, 5000.0, 5000 * 0.11 / 0.2])
    assert all("amount" not in p["request"] for p in plan if p["action"] == "close")


def test_plan_without_scale_by_score_keeps_the_fixed_size(conn):
    _, rule_id = _rule(conn)
    assert {p["request"]["amount"] for p in systematic.plan(conn, systematic.get_rule(conn, rule_id)) if p["action"] == "open"} == {5000}


def test_apply_places_the_proportional_sizes(conn):
    sid, rule_id = _rule(conn, scale_by_score={"saturation": 0.7, "floor": 0.1})

    systematic.apply(conn, rule_id, TODAY)

    opens = [o for o in store.list_orders(conn, sid) if o["action"] == "open"]
    assert len(opens) == 3 and opens[1]["quantity"] > opens[0]["quantity"] > opens[2]["quantity"]       # 0,70 > 0,65 > 0,61 : conviction décroissante
