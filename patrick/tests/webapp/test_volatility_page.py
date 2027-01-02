"""Page `/volatilite` et API `/api/volatilite/*` ; aucun réseau."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from test_option_chains import DAY, NOW, _chain
from test_vix_futures import _panel

from patrick.data import option_chains
from patrick.webapp.app import app
from patrick.webapp.routes import volatility as routes

DAYS = pd.bdate_range("2022-01-03", "2026-03-31")


@pytest.fixture
def client(monkeypatch):
    closes = pd.Series(100 * np.exp(np.cumsum(np.random.default_rng(0).normal(0, 0.01, len(DAYS)))), index=DAYS)
    monkeypatch.setattr(routes.wealth_prices, "fetch_latest", lambda s: pd.Series(18.0, index=DAYS) if s in ("^VIX", "^GVZ") else closes if s == "^GSPC" else None)
    monkeypatch.setattr(routes.vix_futures, "panel", lambda today, months: _panel(pd.bdate_range("2026-01-05", "2026-03-31"), lambda i, left: 16 + left / 30))
    return TestClient(app)


def test_the_page_is_in_the_menu(client):
    html = client.get("/volatilite").text
    assert 'id="vlt-root"' in html and 'href="/volatilite"' in html and "^GSPC" in html


def test_the_curve_and_the_premium(client, monkeypatch):
    curve = client.get("/api/volatilite/curve").json()
    assert curve["available"] and curve["state"] == "contango" and curve["spot"] == 18.0
    seen = client.get("/api/volatilite/premium").json()
    assert seen["index"] == "^VIX" and seen["above"] > 0.5 and len(seen["chart"]["dates"]) <= routes.CHART_DAYS
    assert seen["seller"]["ci95"][0] <= seen["seller"]["mean"] <= seen["seller"]["ci95"][1]
    assert client.get("/api/volatilite/premium", params={"symbol": "GC=F"}).json() == {"available": False}
    assert client.get("/api/volatilite/premium", params={"symbol": "AAPL"}).status_code == 404
    monkeypatch.setattr(routes.vix_futures, "panel", lambda today, months: pd.DataFrame(columns=["date", "expiry", "settle", "volume", "open_interest"]))
    assert client.get("/api/volatilite/curve").json() == {"available": False}


def test_the_archived_chain_gives_its_volatility_by_expiry_and_its_smile(client):
    assert client.get("/api/volatilite/archive").json() == {"symbols": {}}
    option_chains.snapshot(("SPY",), NOW, lambda s, n: (DAY, _chain()))
    q = {"symbol": "SPY", "session": "2026-12-24"}
    term = client.get("/api/volatilite/term", params=q).json()
    assert [e["error"] for e in term["expiries"]] == [None, None]
    assert all(e["atm"] == pytest.approx(0.2, abs=0.002) and abs(e["skew"]) < 0.005 for e in term["expiries"])
    past = client.get("/api/volatilite/history", params={"symbol": "SPY"}).json()
    assert [s["session"] for s in past["sessions"]] == ["2026-12-24"] and past["days"] == 30
    assert client.get("/api/volatilite/history", params={"symbol": "QQQ"}).status_code == 404
    smile = client.get("/api/volatilite/smile", params={**q, "expiry": "2027-03-19"}).json()
    assert smile["fit_iv"] == pytest.approx([0.2] * routes.SMILE_POINTS, abs=0.005) and [x["q"] for x in smile["quantiles"]][3] == 0.5
    assert client.get("/api/volatilite/smile", params={**q, "expiry": "2030-01-01"}).status_code == 404
    assert client.get("/api/volatilite/term", params={"symbol": "../x", "session": "2026-12-24"}).status_code == 404


def test_the_calculator_prices_and_inverts(client):
    q = {"kind": "C", "spot": 42, "strike": 40, "days": 182.5, "sigma": 0.2, "rate": 0.1}
    assert client.get("/api/volatilite/option", params=q).json()["price"] == pytest.approx(4.76, abs=0.005)
    assert client.get("/api/volatilite/option", params={**q, "premium": 6}).json()["implied"] > 0.2
    assert client.get("/api/volatilite/option", params={**q, "premium": 90}).status_code == 422
    assert client.get("/api/volatilite/option", params={**q, "days": 0}).status_code == 422


def test_the_command_archives_the_named_symbols(monkeypatch):
    from typer.testing import CliRunner

    from patrick.cli import app as cli
    asked = []
    monkeypatch.setattr(option_chains, "snapshot", lambda names: asked.extend(names) or {"saved": list(names), "kept": [], "missing": []})
    result = CliRunner().invoke(cli, ["data", "options-snapshot", "--symbols", "spy, gld"])
    assert result.exit_code == 0 and asked == ["SPY", "GLD"] and "2 titre(s) archivé(s)" in result.output
