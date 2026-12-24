"""Fonds : recalage de l'historique des ordres automatiques passés trop tôt (ADR 0051, `patrick fund resettle`).

L'historique fautif est fabriqué par l'ANCIEN cycle (sans l'attente de la séance, `_at_settled_session` neutralisé), lancé chaque matin
avant la séance : il ne connaît que la barre de la veille. Le recalage doit retomber sur ce que place le cycle corrigé. Aucun réseau."""
from __future__ import annotations

import datetime as dt
import json
import pathlib

import fund_support as fs
import pandas as pd
import pytest
from test_fund_auto_execution import _cut_quotes, _refresh, _rule

from patrick.core import settings as settings_mod
from patrick.fund import resettle, service, store, systematic

SIGNALS = {"2026-09-21": 1, "2026-09-23": 1, "2026-09-25": 1}          # lundi, mercredi, vendredi ; tenue d'une séance
# Ce que place le cycle corrigé : achat à la séance qui suit le signal, vente une séance plus tard (le signal du vendredi est
# demandé le samedi : achat lundi 28, vente mardi 29, jamais les deux le lundi).
GOOD = [("open", "2026-09-22"), ("close", "2026-09-23"), ("open", "2026-09-24"), ("close", "2026-09-25"),
        ("open", "2026-09-28"), ("close", "2026-09-29")]


@pytest.fixture(autouse=True)
def _quotes(monkeypatch):
    fs.install(monkeypatch)


def _previous_session(day: dt.date) -> str:
    return (pd.Timestamp(day) - pd.offsets.BDay(1)).date().isoformat()


def _old_night_cycles(conn, monkeypatch, rule_id: str, first: dt.date, last: dt.date) -> None:
    """Le cycle d'avant l'ADR 0051, chaque matin de `first` à `last` : la barre du jour n'est pas encore publiée."""
    with monkeypatch.context() as m:
        m.setattr(systematic, "_at_settled_session", lambda conn, rule, item, orders, today, hedged: item)
        day = first
        while day <= last:
            _cut_quotes(m, {"AAPL": _previous_session(day)})
            _refresh(conn, "AAPL")
            systematic.apply(conn, rule_id, day)
            day += dt.timedelta(days=1)
    fs.install(monkeypatch)


def _sessions(conn, sid) -> list[tuple[str, str]]:
    return [(o["action"], o["ts"]) for o in store.list_orders(conn, sid)]


def _buggy_history(conn, monkeypatch, last: dt.date = dt.date(2026, 9, 30)) -> tuple[str, str]:
    sid, rule_id = _rule(conn, SIGNALS)
    _old_night_cycles(conn, monkeypatch, rule_id, dt.date(2026, 9, 22), last)
    return sid, rule_id


def test_the_old_night_cycle_fills_each_order_one_session_early(conn, monkeypatch):
    """Le défaut reproduit : chaque ordre au cours de la veille, et la position du vendredi achetée et vendue sur la même barre."""
    sid, _ = _buggy_history(conn, monkeypatch)

    assert _sessions(conn, sid) == [("open", "2026-09-21"), ("close", "2026-09-22"), ("open", "2026-09-23"), ("close", "2026-09-24"),
                                    ("open", "2026-09-25"), ("close", "2026-09-25")]


def test_resettle_moves_every_auto_order_to_the_session_the_fixed_cycle_uses(conn, monkeypatch, tmp_path):
    sid, _ = _buggy_history(conn, monkeypatch)
    _refresh(conn, "AAPL")                                                 # toutes les séances sont publiées
    today = dt.date(2026, 10, 1)

    seen = resettle.resettle(conn, sid, today)

    assert seen["applied"] is False and len(seen["updates"]) == 6 and seen["deletions"] == []
    assert seen["before"]["same_session"] == 1 and seen["after"]["same_session"] == 0
    assert _sessions(conn, sid)[0] == ("open", "2026-09-21")               # l'aperçu n'écrit rien

    done = resettle.resettle(conn, sid, today, apply=True, backup_dir=tmp_path)

    assert done["applied"] is True
    orders = store.list_orders(conn, sid)
    assert _sessions(conn, sid) == GOOD
    for o in orders:
        assert o["price"] == pytest.approx(fs.price_on("AAPL", o["ts"]))
        assert o["fx_rate"] == pytest.approx(fs.fx_on(o["ts"]))
    assert resettle.resettle(conn, sid, today)["updates"] == {}           # une seconde fois : plus rien à recaler

    saved = json.loads(pathlib.Path(done["backup"]).read_text(encoding="utf-8"))
    assert min(r["ts"] for r in saved["fund_order"]) == "2026-09-21"       # la version fautive est sauvegardée


def test_a_retired_rule_without_a_plan_is_resettled_from_its_notes(conn, monkeypatch, tmp_path):
    """Règle dont le plan ne se calcule plus (run élagué) : jours demandés reconstruits depuis les notes, même résultat."""
    sid, _ = _buggy_history(conn, monkeypatch)
    _refresh(conn, "AAPL")

    def no_plan(conn, rule):
        raise store.FundError("aucun signal")

    monkeypatch.setattr(systematic, "plan", no_plan)
    out = resettle.resettle(conn, sid, dt.date(2026, 10, 1), apply=True, backup_dir=tmp_path)

    assert _sessions(conn, sid) == GOOD
    assert out["stats"]["hors plan : fermeture à l'horizon, échéance"] == 3


def test_an_order_whose_session_has_not_closed_yet_is_removed_and_replaced_by_the_fixed_cycle(conn, monkeypatch, tmp_path):
    """Recalage le lundi 28/09 au matin : la séance du 28 n'est pas publiée. La position du vendredi (achat et vente au cours du 25)
    est retirée ; le cycle corrigé la repasse ensuite à ses vraies séances."""
    sid, rule_id = _buggy_history(conn, monkeypatch, last=dt.date(2026, 9, 28))
    morning = dt.date(2026, 9, 28)

    out = resettle.resettle(conn, sid, morning, apply=True, backup_dir=tmp_path)

    assert len(out["deletions"]) == 2
    assert _sessions(conn, sid) == GOOD[:4]

    _refresh(conn, "AAPL")
    systematic.apply(conn, rule_id, dt.date(2026, 10, 1))
    assert _sessions(conn, sid) == GOOD


def test_manual_orders_are_left_alone(conn, monkeypatch, tmp_path):
    sid, _ = _buggy_history(conn, monkeypatch)
    _refresh(conn, "AAPL")
    manual = service.place_order(conn, {"strategy_id": sid, "action": "open", "instrument_kind": "equity", "symbol": "MC.PA",
                                        "side": "long", "quantity": 2, "date": "2026-09-23"}, dt.date(2026, 10, 1))["order_id"]
    before = store.get_order(conn, manual)

    resettle.resettle(conn, sid, dt.date(2026, 10, 1), apply=True, backup_dir=tmp_path)

    assert store.get_order(conn, manual) == before


def test_resettle_refuses_to_write_on_a_pc_that_does_not_pilot_the_funds(conn, monkeypatch, tmp_path):
    sid, _ = _buggy_history(conn, monkeypatch)
    _refresh(conn, "AAPL")
    monkeypatch.setattr(settings_mod, "fund_pilot", lambda: False)

    assert len(resettle.resettle(conn, sid, dt.date(2026, 10, 1))["updates"]) == 6     # l'aperçu reste possible
    with pytest.raises(store.FundError, match="ne pilote pas"):
        resettle.resettle(conn, sid, dt.date(2026, 10, 1), apply=True, backup_dir=tmp_path)
    assert _sessions(conn, sid)[0] == ("open", "2026-09-21")


def test_rewrite_orders_only_touches_the_named_fund(conn, monkeypatch):
    sid, _ = _buggy_history(conn, monkeypatch)
    other = store.create_strategy(conn, "Autre", "CTO", 100_000, "2026-01-05")
    order_id = store.list_orders(conn, sid)[0]["order_id"]

    store.rewrite_orders(conn, other, {order_id: {"ts": "2026-09-22"}}, [order_id])

    assert store.get_order(conn, order_id)["ts"] == "2026-09-21"
    with pytest.raises(store.FundError, match="non recalable"):
        store.rewrite_orders(conn, sid, {order_id: {"quantity": 1}}, [])


def test_cli_previews_then_applies_with_a_backup(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from patrick.cli import app
    from patrick.tracking import db as trackdb

    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "patrick.db"))
    monkeypatch.setattr(resettle.paths, "backups_dir", lambda: tmp_path / "sauvegardes")
    conn = trackdb.connect()
    sid, _ = _buggy_history(conn, monkeypatch)
    _refresh(conn, "AAPL")
    conn.close()
    runner = CliRunner()

    seen = runner.invoke(app, ["fund", "resettle", "--category", "quant", "--today", "2026-10-01"])
    assert seen.exit_code == 0, seen.output
    assert "6 ordre(s) recalé(s)" in seen.output and "aperçu" in seen.output and "même séance 1 -> 0" in seen.output

    done = runner.invoke(app, ["fund", "resettle", "--strategy", sid, "--today", "2026-10-01", "--apply"])
    assert done.exit_code == 0, done.output
    assert "sauvegarde" in done.output and list((tmp_path / "sauvegardes").glob("fonds_recalage_*.json"))
    conn = trackdb.connect()
    assert _sessions(conn, sid) == GOOD
    conn.close()
