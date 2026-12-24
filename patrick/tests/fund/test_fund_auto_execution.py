"""Fonds, pilote automatique : un ordre automatique s'exécute au cours de clôture de SA séance, jamais à un cours antérieur.

Le cycle de la nuit (vers 4 h) passait les ordres dus le jour même alors que la séance n'avait pas encore eu lieu : `_execution_day`
retombait sur la dernière barre connue. Une vente due le lendemain d'un achat partait donc au cours de l'achat (P&L = -2 € de frais
dans un fonds reproductible) et un achat partait au cours du jour du signal, celui que le modèle venait de lire. Aucun réseau."""
from __future__ import annotations

import datetime as dt

import fund_support as fs
import pandas as pd
import pytest
from test_fund_alpha_rules import _alpha_model
from test_fund_alpha_rules import _config as _alpha_config

from patrick.fund import prices, service, store, systematic
from patrick.tracking import db as trackdb


@pytest.fixture(autouse=True)
def _quotes(monkeypatch):
    fs.install(monkeypatch)


def _cut_quotes(monkeypatch, last: dict[str, str], drop: dict[str, list[str]] | None = None) -> None:
    """Cotations factices arrêtées au jour `last[symbole]` (la séance suivante n'est pas encore publiée) ; `drop` : jours sans séance."""
    def download(symbol, start=None):
        df, ccy = fs.fake_download(symbol, start)
        if df is None:
            return df, ccy
        if symbol in last:
            df = df[df.index <= pd.Timestamp(last[symbol])]
        if drop and symbol in drop:
            df = df.drop(index=[pd.Timestamp(d) for d in drop[symbol]])
        return df, ccy
    monkeypatch.setattr(prices, "download_bars", download)


def _refresh(conn, *symbols) -> None:
    """Le cycle suivant relit les cotations (nouvelle séance publiée)."""
    for symbol in symbols:
        prices.ensure_bars(conn, symbol, max_age_hours=0)


def _rule(conn, signals: dict[str, int], sessions: int = 1, symbol: str = "AAPL") -> tuple[str, str]:
    """Règle « direction + sortie à l'horizon » : `signals` = jour -> +1 (hausse) / -1 (baisse)."""
    trackdb.upsert_snapshot(conn, "snap1", "hash1", None, None, None)
    trackdb.create_run(conn, "run1", target=symbol, horizon=sessions, snapshot_id="snap1", config_json="{}",
                       config_hash="h", git_sha="sha", seed=42)
    trial_id = trackdb.create_trial(conn, "run1", "GLOBAL", "XGBoost", "SMOTE", 3, "shap")
    for ts, sign in signals.items():
        conn.execute("INSERT INTO prediction (trial_id, ts, split, y_true, y_pred, y_proba) VALUES (?, ?, 'live', 3, ?, 0.7)",
                     (trial_id, ts, 3 if sign > 0 else 0))
    conn.commit()
    sid = store.create_strategy(conn, "Auto", "CTO", 100_000, "2026-01-05")
    cfg = {"trial_id": trial_id, "segment": "live", "allow_short": False, "signal": {"mode": "direction"},
           "hold": {"mode": "horizon", "sessions": sessions}, "instrument": {"kind": "equity", "symbol": symbol},
           "sizing": {"amount": 5000}}
    return sid, systematic.create_rule(conn, sid, f"Auto {symbol} h{sessions}", cfg)


def _fills(conn, sid) -> list[tuple[str, str, float]]:
    return [(o["action"], o["ts"], o["price"]) for o in store.list_orders(conn, sid)]


# --------------------------------------------------------------------------- la séance demandée n'est pas encore cotée

def test_a_close_due_on_a_session_not_yet_quoted_waits_instead_of_filling_at_the_opening_price(conn, monkeypatch):
    """Achat le 25/09 (signal du 24/09), vente due le lundi 28/09 à 1 séance ; le cycle du 28/09 au matin n'a que la barre du 25/09."""
    _cut_quotes(monkeypatch, {"AAPL": "2026-09-25"})
    sid, rule_id = _rule(conn, {"2026-09-24": 1})

    early = systematic.apply(conn, rule_id, dt.date(2026, 9, 28))

    assert [o["action"] for o in early["placed"]] == ["open"]
    assert [(p["action"], p["requested"]) for p in early["pending"]] == [("close", "2026-09-28")]
    assert _fills(conn, sid) == [("open", "2026-09-25", pytest.approx(fs.price_on("AAPL", "2026-09-25")))]

    _cut_quotes(monkeypatch, {"AAPL": "2026-09-28"})                      # la séance du 28/09 est close et publiée
    _refresh(conn, "AAPL")
    late = systematic.apply(conn, rule_id, dt.date(2026, 9, 29))

    assert [o["action"] for o in late["placed"]] == ["close"]
    close = store.list_orders(conn, sid)[1]
    assert (close["ts"], close["price"]) == ("2026-09-28", pytest.approx(fs.price_on("AAPL", "2026-09-28")))


def test_an_open_never_fills_at_the_close_of_its_own_signal_day(conn, monkeypatch):
    """Signal du 02/10 : l'achat est demandé pour la séance suivante. Le cycle du 05/10 au matin n'a que le 02/10 : il attend."""
    _cut_quotes(monkeypatch, {"AAPL": "2026-10-02"})
    sid, rule_id = _rule(conn, {"2026-10-02": 1}, sessions=3)

    res = systematic.apply(conn, rule_id, dt.date(2026, 10, 5))

    assert res["placed"] == [] and res["refused"] == []
    assert [p["action"] for p in res["pending"]] == ["open", "close"]
    assert store.list_orders(conn, sid) == []


def test_a_bar_read_before_the_session_close_is_not_a_closing_price(conn, monkeypatch):
    """La barre du jour lue pendant la séance porte le dernier cours échangé : l'ordre attend une lecture faite après la clôture."""
    _cut_quotes(monkeypatch, {"AAPL": "2026-10-02"})
    sid, rule_id = _rule(conn, {"2026-10-01": 1})
    _refresh(conn, "AAPL")
    conn.execute("UPDATE fund_price_meta SET refreshed_at = '2026-10-02 15:00:00' WHERE symbol = 'AAPL'")  # 11 h à New York
    conn.commit()
    monkeypatch.setattr(prices, "_is_fresh", lambda stored, *_: stored is not None)   # le cycle sert la lecture stockée telle quelle

    during = systematic.apply(conn, rule_id, dt.date(2026, 10, 2))

    assert during["placed"] == [] and [p["action"] for p in during["pending"]] == ["open", "close"]   # la vente : due le 05/10

    conn.execute("UPDATE fund_price_meta SET refreshed_at = '2026-10-02 21:00:00' WHERE symbol = 'AAPL'")  # après 16 h à New York
    conn.commit()
    after = systematic.apply(conn, rule_id, dt.date(2026, 10, 2))

    assert [o["action"] for o in after["placed"]] == ["open"]
    assert store.list_orders(conn, sid)[0]["ts"] == "2026-10-02"


def test_a_quote_frozen_for_too_long_is_still_refused_with_its_reason(conn, monkeypatch):
    """Une série arrêtée depuis plus de `MAX_STALE_DAYS` n'attend pas indéfiniment : le refus dit pourquoi."""
    _cut_quotes(monkeypatch, {"AAPL": "2026-10-02"})
    _sid, rule_id = _rule(conn, {"2026-10-07": 1}, sessions=3)

    res = systematic.apply(conn, rule_id, dt.date(2026, 10, 12))

    assert [r["action"] for r in res["refused"]] == ["open"]
    assert "pas de cotation après le 2026-10-02" in res["refused"][0]["reasons"][0]


# --------------------------------------------------------------------------- jamais vendue sur la séance de l'achat

def test_a_friday_signal_held_one_session_is_sold_on_tuesday_not_on_the_monday_it_was_bought(conn):
    """Signal du vendredi 09/01 : achat demandé le samedi, exécuté lundi 12/01 ; samedi + 1 séance = lundi, la vente part mardi."""
    sid, rule_id = _rule(conn, {"2026-01-09": 1}, sessions=1)

    systematic.apply(conn, rule_id, dt.date(2026, 1, 16))

    assert [(a, ts) for a, ts, _ in _fills(conn, sid)] == [("open", "2026-01-12"), ("close", "2026-01-13")]


def test_a_holiday_on_the_requested_day_shifts_the_close_with_the_open(conn, monkeypatch):
    """Pas de séance le 07/01 : l'achat demandé ce jour-là part le 08/01, la vente à 2 séances le 12/01 (deux séances après le 08)."""
    _cut_quotes(monkeypatch, {}, drop={"AAPL": ["2026-01-07"]})
    sid, rule_id = _rule(conn, {"2026-01-06": 1}, sessions=2)

    systematic.apply(conn, rule_id, dt.date(2026, 1, 16))

    assert [(a, ts) for a, ts, _ in _fills(conn, sid)] == [("open", "2026-01-08"), ("close", "2026-01-12")]


def test_no_automatic_position_ever_opens_and_closes_on_the_same_session(conn, monkeypatch):
    """Garde-fou : des signaux chaque jour, h1, cycles du matin et du soir mélangés : jamais d'achat et de vente sur la même barre."""
    days = [d.date().isoformat() for d in pd.bdate_range("2026-09-14", "2026-10-01")]
    sid, rule_id = _rule(conn, {d: (1 if i % 3 else -1) for i, d in enumerate(days)}, sessions=1)
    for last, today in (("2026-09-18", "2026-09-21"), ("2026-09-25", "2026-09-25"), ("2026-10-02", "2026-10-05")):
        _cut_quotes(monkeypatch, {"AAPL": last})
        _refresh(conn, "AAPL")
        systematic.apply(conn, rule_id, dt.date.fromisoformat(today))

    sessions: dict[str, dict[str, str]] = {}
    for o in store.list_orders(conn, sid):
        sessions.setdefault(o["position_id"], {})[o["action"]] = o["ts"]
    closed = [s for s in sessions.values() if "close" in s]
    assert len(closed) >= 3
    assert all(s["close"] > s["open"] for s in closed), sessions


# --------------------------------------------------------------------------- paire couverte

def test_a_hedged_pair_waits_while_its_hedge_leg_has_no_quote_for_the_session(conn, monkeypatch):
    """L'actif a coté le 02/10, pas encore le benchmark : rien n'est placé (jamais de jambe actif seule ni de couverture au cours de la veille)."""
    _cut_quotes(monkeypatch, {"AAPL": "2026-10-02", "^GSPC": "2026-10-01"})
    sid = store.create_strategy(conn, "Macro CTO", "CTO", 100_000, "2026-01-05")
    tid = _alpha_model(conn, scores={"2026-10-01": 0.70})
    rule_id = systematic.create_rule(conn, sid, "Alpha couvert", _alpha_config(tid))

    res = systematic.apply(conn, rule_id, dt.date(2026, 10, 2))

    assert res["placed"] == [] and res["refused"] == [] and [p["action"] for p in res["pending"]] == ["open"]
    assert store.list_orders(conn, sid) == []


def test_a_manual_ticket_keeps_filling_at_the_last_known_close(conn, monkeypatch):
    """Inchangé pour une saisie à la main : un ordre du matin part au dernier cours connu (aperçu « du jour » de la page)."""
    _cut_quotes(monkeypatch, {"MC.PA": "2026-10-02"})
    sid = store.create_strategy(conn, "Main", "CTO", 100_000, "2026-01-05")

    placed = service.place_order(conn, {"strategy_id": sid, "action": "open", "instrument_kind": "equity", "symbol": "MC.PA",
                                        "side": "long", "quantity": 1, "date": "2026-10-05"}, dt.date(2026, 10, 5))

    assert store.get_order(conn, placed["order_id"])["ts"] == "2026-10-02"
