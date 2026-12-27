"""Onglet « Multivarié » de /exploration : VAR (réponses impulsionnelles, décomposition de la variance) et cointégration de Johansen avec VECM,
sur la sélection d'actifs de la page (séries synthétiques injectées à la place du réseau)."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from patrick.webapp.app import app
from patrick.webapp.routes import exploration as E

SYMS = ["^GSPC", "^NDX", "XLK"]


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "patrick.db"))
    monkeypatch.setenv("PATRICK_STORE_ROOT", str(tmp_path / "store"))
    monkeypatch.setenv("PATRICK_CACHE_ROOT", str(tmp_path / "cache"))
    E.clear_cache()
    rng = np.random.default_rng(3)
    idx = pd.bdate_range("2018-01-01", periods=900)
    common = np.cumsum(rng.normal(0, 0.01, 900))                     # tendance stochastique commune : les trois séries sont cointégrées

    def fake(symbol, source):
        own = np.zeros(900)
        for t in range(1, 900):
            own[t] = 0.5 * own[t - 1] + rng.normal(0, 0.01)
        return pd.Series(100 * np.exp(common * (1.0 + 0.2 * SYMS.index(symbol)) + own), index=idx)

    monkeypatch.setattr(E, "loader", fake)
    yield
    E.clear_cache()


@pytest.fixture
def client():
    return TestClient(app, base_url="http://localhost")


def _q(**extra):
    base = {"symbols": ",".join(SYMS), "freq": "D", "transform": "auto"}
    base.update(extra)
    return base


def test_the_page_has_a_multivariate_tab(client):
    assert 'data-panel="multi"' in client.get("/exploration").text


def test_var_returns_orders_stability_irf_and_fevd_for_the_selection(client):
    body = client.get("/api/exploration/var", params=_q(maxlag=3, periods=6)).json()["result"]
    assert body["names"] == SYMS and body["irf_order"] == SYMS and body["stable"] is True
    assert np.array(body["irf"]).shape == (7, 3, 3) and np.array(body["fevd"]).shape == (7, 3, 3)
    np.testing.assert_allclose(np.array(body["fevd"]).sum(axis=2), 1.0, atol=1e-6)


def test_var_needs_two_assets(client):
    r = client.get("/api/exploration/var", params=_q(symbols="^GSPC"))
    assert r.status_code == 400 and "au moins 2" in r.json()["error"]


def test_johansen_finds_the_common_trend_and_fits_a_vecm_on_the_chosen_rank(client):
    body = client.get("/api/exploration/johansen", params=_q(k_ar_diff=1, det_order=0)).json()["result"]
    assert body["names"] == SYMS and body["rank"] >= 1 and len(body["rows"]) == 3
    assert body["vecm"]["rank"] == body["rank"] and len(body["vecm"]["ect"]["values"]) > 500


def test_johansen_reports_a_full_rank_without_a_vecm(client):
    body = client.get("/api/exploration/johansen", params=_q(symbols="^GSPC,^NDX")).json()["result"]
    assert "rank" in body and ("vecm" in body) == (1 <= body["rank"] < 2)


# ---------------------------------------------------------------- DCC-GARCH
def test_the_multivariate_tab_offers_the_dcc(client):
    assert 'id="exp-dcc-run"' in client.get("/exploration").text


def test_dcc_returns_every_pair_and_the_last_matrix_then_comes_from_the_cache(client):
    first = client.get("/api/exploration/dcc", params=_q(window=40)).json()["result"]
    assert first["names"] == SYMS and len(first["pairs"]) == 3 and first["verdict"] in ("dynamic", "constant")
    assert np.array(first["matrix_last"]["matrix"]).shape == (3, 3) and first["rolling"] == 40 and first["cached"] is False
    pair = first["pairs"][0]
    assert len(pair["values"]) == len(first["dates"]) and len(pair["rolling"]) == len(first["dates"])
    second = client.get("/api/exploration/dcc", params=_q(window=40)).json()["result"]
    assert second["cached"] is True and second["params"] == first["params"]


@pytest.mark.parametrize("extra,fragment", [({"model": "egarch"}, "model"), ({"dist": "skewt"}, "dist"), ({"window": 5}, "window")])
def test_dcc_bad_parameters_are_readable_errors(client, extra, fragment):
    r = client.get("/api/exploration/dcc", params=_q(**extra))
    assert r.status_code == 400 and fragment in r.json()["error"]


def test_dcc_needs_two_assets(client):
    assert client.get("/api/exploration/dcc", params=_q(symbols="^GSPC")).status_code == 400


def test_copulas_and_tail_index_answer_for_the_selection(client):
    body = client.get("/api/exploration/copulas", params=_q(a="^GSPC", b=SYMS[1])).json()["result"]
    assert {r["family"] for r in body["rows"]} == {"gaussian", "student", "clayton"} and body["verdict"] in ("gaussian", "student", "clayton")
    rows = client.get("/api/exploration/tail_index", params=_q()).json()["result"]["rows"]
    assert [r["symbol"] for r in rows] == [s for s in SYMS for _ in range(2)] and all(r["alpha"] is None or r["alpha"] > 0 for r in rows)
    page = client.get("/exploration").text
    assert 'id="exp-cop-out"' in page and 'id="exp-hill-out"' in page


@pytest.mark.parametrize("gone_after, loaded", [(0, 0), (1, 1)])
def test_a_study_nobody_waits_for_is_not_started(client, monkeypatch, gone_after, loaded):
    """La page a coupé la requête, avant le chargement des cours ou pendant : l'étude n'est pas lancée."""
    from starlette.requests import Request

    asked, calls = [], []

    async def gone(self):
        asked.append(1)
        return len(asked) > gone_after

    real = E.get_panel
    monkeypatch.setattr(Request, "is_disconnected", gone)
    monkeypatch.setattr(E, "get_panel", lambda *a: (calls.append("cours"), real(*a))[1])
    monkeypatch.setattr(E, "run_study", lambda *a: calls.append("étude"))
    r = client.get("/api/exploration/correlation", params=_q())
    assert r.status_code == E.CLIENT_GONE and calls == ["cours"] * loaded


def test_an_unexpected_failure_is_a_readable_error(client, monkeypatch):
    def broken(*_):
        raise RuntimeError("moteur arrêté")
    monkeypatch.setattr(E, "run_study", broken)
    r = client.get("/api/exploration/pca", params=_q())
    assert r.status_code == 500 and "moteur arrêté" in r.json()["error"]


def test_on_demand_studies_answer_once_then_come_from_the_cache(client):
    page = client.get("/exploration").text
    assert 'data-panel="ask"' in page and 'id="exp-ask-run"' in page
    first, second = (client.get("/api/exploration/ask", params=_q(kind="contagion")).json()["result"] for _ in range(2))
    assert first["kind"] == "contagion" and len(first["net"]) == 3 and (first["cached"], second["cached"]) == (False, True)
    pair = client.get("/api/exploration/ask", params=_q(kind="response", a=SYMS[0], b=SYMS[1])).json()["result"]
    assert pair["n_tests"] == 6 and pair["p_adj"] >= pair["p"]


@pytest.mark.parametrize("extra", [{"kind": "autre"}, {"kind": "bubble"}, {"kind": "response", "a": SYMS[0], "b": SYMS[0]}, {"kind": "contagion", "symbols": SYMS[0]}])
def test_on_demand_studies_refuse_a_bad_request_readably(client, extra):
    r = client.get("/api/exploration/ask", params=_q(**extra))
    assert r.status_code == 400 and r.json()["error"]
