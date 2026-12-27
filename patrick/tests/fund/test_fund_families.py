"""Familles de fonds de /fonds (`fund/families.py`) : rangement par question posée, doublons signalés, rien d'écrit en base."""
from __future__ import annotations

import re

import fund_support as fs
import pytest
from fastapi.testclient import TestClient

from patrick.fund import asset_classes, families, real_funds
from patrick.webapp import cached_views
from patrick.webapp.app import app


def _snap(name: str, held: str = "", side: str = "long", wrapper: str = "CTO", nav: float = 5_000.0) -> dict:
    orders = [{"symbol": s, "side": side, "action": "open"} for s in held.split()] + [{"symbol": "ZZ", "side": side, "action": "close"}]
    return {"strategy": {"strategy_id": f"id {name}", "name": name, "wrapper": wrapper}, "orders": orders,
            "kpis": {"capital": 5_000.0, "nav": nav, "fees": 0.0, "financing": 0.0, "edge_verdict": "none"}}


def _category(*snaps: dict) -> dict:
    return {"groups": [{"wrapper": None, "strategies": list(snaps)}], "fund": {"nav": sum(s["kpis"]["nav"] for s in snaps)}}


def test_every_fund_of_the_ranges_has_a_family_and_a_custom_name_goes_to_other():
    names = real_funds.all_names() | {asset_classes.strategy_name(c, k) for k, f in asset_classes.FAMILIES.items() for c in f.classes}
    names |= {asset_classes.tier_strategy_name(t, k) for k in asset_classes.FAMILIES for t in asset_classes.TIER_STRATEGIES}
    out = {f["key"]: [s["strategy"]["name"] for s in f["strategies"]] for f in families.group(_category(*(_snap(n) for n in names), _snap("Mon essai")))}

    assert out["other"] == ["Mon essai"] and list(out) == list(families.KEYS)
    assert "CTO Diebold-Mariano" in out["proven"] and "PEA Benjamini-Hochberg" in out["robust"] and "Systematic Crypto" in out["classes"]
    assert sum(map(len, out.values())) == len(names) + 1                             # aucun fonds perdu ni compté deux fois


def test_funds_of_the_same_question_sit_together_and_the_totals_add_up():
    found = families.group(_category(_snap("PEA Actions France"), _snap("PEA Tous signaux"), _snap("CTO Crypto"), _snap("CTO Actions France", nav=6_000.0)))

    assert [f["key"] for f in found] == ["signals", "classes"]
    assert [s["strategy"]["name"] for s in found[1]["strategies"]] == ["PEA Actions France", "CTO Actions France", "CTO Crypto"]
    assert found[1]["fund"]["nav"] == 16_000.0 and sum(f["share"] for f in found) == pytest.approx(1.0)


def test_a_twin_holds_only_securities_that_another_fund_took_on_the_same_side():
    double = families.twins([_snap("A", "X Y Z"), _snap("B", "X Y Z"), _snap("C", "W X Y Z"), _snap("D", "X Y Z", side="short"), _snap("E", "X Y")])

    assert set(double) == {"id A", "id B"}                      # C a un titre de plus, D est à la baisse, E a trop peu de titres
    assert double["id A"] == {"name": "B", "n": 3, "same": True}
    assert families.twins([_snap("A", "X Y Z"), _snap("C", "W X Y Z")])["id A"] == {"name": "C", "n": 3, "same": False}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "patrick.db"))
    fs.install(monkeypatch)
    fs.freeze_today(monkeypatch)
    monkeypatch.setattr(cached_views, "FIRST_BUILD_WAIT_S", 60.0)     # machine chargée : attendre la vue, pas « en préparation » (202)
    return TestClient(app)


def test_the_page_folds_the_families_even_the_one_of_the_fund_that_was_asked_for(client):
    assert client.post("/api/fund/real", json={}).status_code == 200
    mine = client.post("/api/fund/strategies", json={"name": "Mon essai", "wrapper": "PEA", "initial_capital": 5_000, "opened_on": "2026-01-05",
                                                     "category": "real", "fee_flat": 1}).json()["strategy_id"]

    html = client.get("/fragments/fund-overview").text
    assert re.findall(r'data-family="([^"]+)"( open)?', html) == [("real-signals", ""), ("real-other", "")]
    assert html.count('class="fund-row') == 3 and "Tous les signaux" in html and "Autres fonds" in html
    asked = client.get(f"/fragments/fund-overview?strategy={mine}").text
    assert re.findall(r'data-family="([^"]+)"( open)?', asked) == [("real-signals", ""), ("real-other", "")]
    assert "All signals" in client.get("/fragments/fund-overview?lang=en").text


def test_a_single_family_keeps_the_plain_table(client):
    fs.make_strategy(client, "Quant A")

    html = client.get("/fragments/fund-overview").text

    assert "data-family" not in html and 'class="fund-row' in html
