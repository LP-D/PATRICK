"""IM4 : import d'ordres CSV dans un fonds du laboratoire, aperçu et refus ligne par ligne."""
from __future__ import annotations

import fund_support as fs
import pytest

from patrick.fund import csv_import, service, store


@pytest.fixture(autouse=True)
def _quotes(monkeypatch):
    fs.install(monkeypatch)


@pytest.fixture
def sid(conn):
    return store.create_strategy(conn, "Labo", "CTO", 100_000, "2026-01-05", category="lab")


FILE = """Date;Symbole;Sens;Quantité;Prix;Frais
09/01/2026;MC.PA;Vente;4;;
07/01/2026;MC.PA;Achat;10;790,50;1,25
08/01/2026;mc.pa;Achat;2;;
12/01/2026;MC.PA;Vente;8;;
13/01/2026;MC.PA;Vente;1;;
08/01/2026;TTE.PA;Achat;0,5;;
xx/01/2026;TTE.PA;Prêt;3;;
08/01/2026;INCONNU;Achat;3;;
08/01/2026;TTE.PA;Achat;9000;;
"""


def _run(conn, sid, text=FILE, commit=False):
    return csv_import.run(conn, sid, text, commit, today=fs.TODAY)


def test_preview_checks_each_line_with_the_previous_ones_and_writes_nothing(conn, sid):
    out = _run(conn, sid)
    by_line = {r["line"]: r for r in out["rows"]}
    assert [by_line[n]["status"] for n in range(2, 11)] == ["ok", "ok", "ok", "ok", "refused", "refused", "refused", "refused", "refused"]
    assert out["to_write"] == 4 and out["written"] == 0 and store.list_orders(conn, sid) == []
    assert (by_line[3]["price"], by_line[3]["fees"], by_line[3]["date"]) == (790.5, 1.25, "2026-01-07")
    assert by_line[2]["price"] == pytest.approx(fs.price_on("MC.PA", "2026-01-09"))              # sans prix : la clôture du jour
    assert "aucune position ouverte" in by_line[6]["reasons"][0]
    assert "entière" in by_line[7]["reasons"][0]
    assert len(by_line[8]["reasons"]) == 2 and "cotation" in by_line[9]["reasons"][0] and by_line[10]["reasons"]


def test_commit_writes_open_increase_reduce_close_and_a_second_import_adds_nothing(conn, sid):
    preview = _run(conn, sid)
    done = _run(conn, sid, commit=True)
    assert done["written"] == 4 and [r["fees"] for r in done["rows"]] == [r["fees"] for r in preview["rows"]]      # l'aperçu disait vrai
    orders = store.list_orders(conn, sid)
    assert [(o["action"], o["quantity"]) for o in orders] == [("open", 10), ("increase", 2), ("reduce", 4), ("close", 8)]
    assert len({o["position_id"] for o in orders}) == 1
    snap = service.strategy_snapshot(conn, store.get_strategy(conn, sid), fs.TODAY)
    assert [p["status"] for p in snap["positions"]] == ["closed"]
    again = _run(conn, sid, FILE + "14/01/2026;TTE.PA;Achat;3;;\n", commit=True)
    assert again["written"] == 1 and sum(r["status"] == "already" for r in again["rows"]) == 4


def test_two_identical_lines_are_two_orders(conn, sid):
    text = "date,symbol,side,quantity\n2026-01-08,MC.PA,buy,1\n2026-01-08,MC.PA,buy,1\n"
    assert _run(conn, sid, text, True)["written"] == 2 and _run(conn, sid, text, True)["written"] == 0


def test_only_a_laboratory_fund_and_a_readable_file(conn, sid):
    quant = store.create_strategy(conn, "Quant", "CTO", 100_000, "2026-01-05")
    with pytest.raises(store.FundError, match="laboratoire"):
        _run(conn, quant)
    for text, why in (("", "vide"), ("date;sens\n1;2\n", "symbole, quantité"), ("date;symbole;sens;quantité\n" + "a;b;c;d\n" * 301, "300 au plus"), (None, "vide")):
        with pytest.raises(store.FundError, match=why):
            _run(conn, sid, text)
