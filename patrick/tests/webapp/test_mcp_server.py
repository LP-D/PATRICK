"""Serveur MCP en lecture seule (`patrick/mcp_server.py`), interrogé en mémoire par le client du SDK ; l'application répond par son `TestClient`."""
from __future__ import annotations

import ast
import asyncio
import json
from pathlib import Path

import pytest
import requests
from fastapi.testclient import TestClient
from mcp import Client
from test_sec_source import _company

from patrick import mcp_server
from patrick.client import PatrickClient
from patrick.webapp.app import app


class _Local:
    """Session de type `requests` au-dessus du `TestClient` (dont les erreurs HTTP ne sont pas celles de `requests`)."""

    def __init__(self):
        self.client, self.paths = TestClient(app), []

    def get(self, url, params=None, timeout=None):
        self.paths.append(url)
        got, resp = self.client.get(url, params=params), requests.Response()
        resp.status_code, resp._content, resp.url = got.status_code, got.content, url
        return resp


def _ask(*calls, client=None):
    server = mcp_server.build(client or PatrickClient(base_url="", session=_Local()))

    async def talk():
        async with Client(server) as session:
            tools = (await session.list_tools()).tools
            return tools, [await session.call_tool(name, args) for name, args in calls]
    return asyncio.run(talk())


def _text(result) -> str:
    return result.content[0].text


def test_every_tool_is_declared_read_only_and_described():
    tools, _ = _ask()
    assert len(tools) >= 12
    for tool in tools:
        notes = tool.annotations.model_dump()
        assert tool.name.startswith("patrick_") and tool.description, tool.name
        assert (notes.get("read_only_hint", notes.get("readOnlyHint")), notes.get("destructive_hint", notes.get("destructiveHint"))) == (True, False), tool.name


def test_no_tool_reaches_personal_data_and_the_reader_refuses_it():
    """Toutes les routes écrites dans le module, sauf la liste des routes interdites elle-même."""
    tree = ast.parse(Path(mcp_server.__file__).read_text(encoding="utf-8"))
    routes = {n.value for f in ast.walk(tree) if isinstance(f, ast.FunctionDef) for n in ast.walk(f) if isinstance(n, ast.Constant) and str(n.value).startswith("/api/")}
    assert len(routes) >= 10 and not [r for r in routes if r.startswith(mcp_server.EXCLUDED)]
    tools, _ = _ask()
    assert not [t.name for t in tools for word in ("wealth", "patrimoine", "decision", "fund") if word in t.name]


def test_tools_answer_with_the_data_of_the_application(monkeypatch):
    from patrick.webapp.routes import fundamentals
    monkeypatch.setattr(fundamentals.sec_source, "company_facts", lambda s, refresh=True: _company() if s == "AAPL" else None)
    _, (runs, option, accounts, unknown) = _ask(("patrick_list_runs", {}), ("patrick_price_option", {"kind": "C", "spot": 42, "strike": 40, "days": 182.5, "sigma": 0.2, "rate": 0.1}),
                                                ("patrick_get_company_accounts", {"symbol": "AAPL", "day": "2025-02-11"}),
                                                ("patrick_get_company_accounts", {"symbol": "ZZZ", "day": "2025-02-11"}))
    assert json.loads(_text(runs)) == {"data": []}
    assert json.loads(_text(option))["data"]["price"] == pytest.approx(4.76, abs=0.005)
    assert json.loads(_text(accounts))["data"]["revenue"] == 1200
    assert unknown.is_error and "Aucun compte connu" in _text(unknown)


def test_errors_say_what_to_do():
    class Closed:
        @staticmethod
        def get(url, params=None, timeout=None):
            raise requests.ConnectionError("refusé")
    _, (down,) = _ask(("patrick_get_drift", {}), client=PatrickClient(session=Closed))
    assert down.is_error and "Ouvre l'application" in _text(down)
    _, (section, run, bad) = _ask(("patrick_get_run_analysis", {"run_id": "r", "section": "inconnue"}), ("patrick_get_run_trials", {"run_id": "../wealth"}),
                                  ("patrick_price_option", {"kind": "X", "spot": 1, "strike": 1, "days": 1, "sigma": 1}))
    assert "calibration" in _text(section) and run.is_error and bad.is_error


def test_long_lists_keep_their_ends():
    short = mcp_server.shorten({"a": list(range(100)), "b": [1, 2]}, keep=4)
    assert short == {"a": [0, 1, "… 96 éléments omis …", 98, 99], "b": [1, 2]}


def test_the_option_archive_is_read_but_never_taken(monkeypatch):
    from test_option_chains import DAY, NOW, _chain

    from patrick.data import option_chains
    monkeypatch.setattr(option_chains, "fetch", lambda *a: pytest.fail("aucun téléchargement"))
    _, (empty,) = _ask(("patrick_list_option_archive", {}))
    assert json.loads(_text(empty))["data"] == {"symbols": {}}
    option_chains.snapshot(("SPY",), NOW, lambda s, n: (DAY, _chain()))
    q = {"symbol": "SPY", "session": "2026-12-24"}
    _, (listed, term, past, unknown, path) = _ask(("patrick_list_option_archive", {}), ("patrick_get_option_term", q), ("patrick_get_option_history", {"symbol": "SPY"}),
                                                  ("patrick_get_option_term", {**q, "session": "2026-12-23"}), ("patrick_get_option_term", {**q, "session": "../x"}))
    assert json.loads(_text(listed))["data"]["symbols"] == {"SPY": ["2026-12-24"]}
    assert len(json.loads(_text(term))["data"]["expiries"]) == 2 and json.loads(_text(past))["data"]["sessions"][0]["session"] == "2026-12-24"
    assert unknown.is_error and path.is_error
