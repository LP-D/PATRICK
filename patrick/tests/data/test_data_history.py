"""Frise des trous (AF15), différence entre deux instantanés barre par barre (AF16) et routes de la page `/donnees` qui les affichent."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from patrick.analysis import data_explorer as dx
from patrick.analysis import data_history as dh
from patrick.data import quarantine
from patrick.data.store import DataStore
from patrick.webapp.app import app

DAYS = pd.bdate_range("2024-01-01", periods=300)


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_STORE_ROOT", str(tmp_path / "store"))
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "patrick.db"))
    return DataStore(root=str(tmp_path / "store"))


def _frame():
    rng = np.random.default_rng(1)
    return pd.DataFrame({c: 100 * np.cumprod(1 + rng.normal(0, 0.01, 300)) for c in ("OK", "HOLE", "DEAD")}, index=DAYS)


def test_gaps_are_dated_with_their_resumption_and_a_healthy_series_has_none(store):
    df = _frame()
    df.loc[DAYS[100]:DAYS[130], "HOLE"] = df["HOLE"].iloc[99]          # valeur reportée pendant 31 séances
    df.loc[DAYS[250]:, "DEAD"] = df["DEAD"].iloc[249]
    store.save("raw_OK", df)
    out = dh.gap_timeline(store, "raw_OK")
    rows = {r["column"]: r for r in out["columns"]}
    assert rows["OK"]["gaps"] == [] and out["n_with_gaps"] == 2
    [hole] = rows["HOLE"]["gaps"]
    assert (hole["from"], hole["resumed"]) == (str(DAYS[99].date()), str(DAYS[131].date())) and not rows["HOLE"]["open"]
    assert rows["DEAD"]["gaps"][-1] == {"from": str(DAYS[249].date()), "resumed": None, "days": (DAYS[-1] - DAYS[249]).days} and rows["DEAD"]["open"]


def test_a_monthly_series_is_judged_at_its_own_pace(store):
    monthly = pd.Series(np.arange(300) // 21, index=DAYS, dtype=float)
    store.save("raw_M", pd.DataFrame({"M": monthly}))
    assert dh.gap_timeline(store, "raw_M")["columns"][0]["gaps"] == []


def _two_versions(store):
    old, new = _frame(), _frame()
    old.iloc[60, 0] = np.nan
    new.iloc[50, 0] *= 1.05
    a = store.save("raw_OK", old)
    return a, store.save("raw_OK", new), old, new


def test_each_changed_bar_is_listed_oldest_version_first_whatever_the_order(store):
    a, b, old, _ = _two_versions(store)
    out = dh.revision_bars(store, "raw_OK", b, a, "OK")
    assert (out["older"], out["newer"], out["n"]) == (a, b, 2)
    appeared, changed = out["rows"]
    assert (appeared["date"], appeared["kind"], appeared["old"]) == (str(DAYS[60].date()), "appeared", None)
    assert changed["kind"] == "changed" and changed["rel"] == pytest.approx(0.05) and changed["old"] == pytest.approx(old.iloc[50, 0])
    assert dh.revision_bars(store, "raw_OK", a, b, "HOLE")["n"] == 0
    with pytest.raises(dx.DataError):
        dh.revision_bars(store, "raw_OK", a, b, "NOPE")


def test_the_count_agrees_with_the_summary_table(store):
    a, b, _, _ = _two_versions(store)
    row = dx.snapshot_revisions(store, "raw_OK", a, b)["columns"][0]
    assert row["changed"] + row["appeared"] + row["vanished"] == dh.revision_bars(store, "raw_OK", a, b, row["column"])["n"]


def test_routes(store):
    client = TestClient(app)
    a, b, _, _ = _two_versions(store)
    assert client.get("/api/donnees/gaps?key=raw_OK").json()["n_with_gaps"] == 0
    assert client.get("/api/donnees/gaps?key=raw_NOPE").status_code == 404
    assert client.get(f"/api/donnees/revision-bars?key=raw_OK&a={a}&b={b}&column=OK").json()["n"] == 2
    assert client.get("/api/donnees/revision-journal").json()["n"] == 1 and client.get("/api/donnees/revision-journal?key=raw_NOPE").json() == {"n": 0, "rows": []}
    assert isinstance(client.get("/api/donnees/sessions").json(), list)

    bar = {"date": "2024-03-01", "value": 1.0, "previous": 100.0, "change": -0.99, "z": 80.0}
    quarantine.report(store, {"XX": [{**bar, "kind": "pic"}, {**bar, "date": "2024-04-01", "kind": "rupture"}]})
    assert client.get("/api/donnees/quarantine").json()["n_pending"] == 2

    def decide(day, decision, symbol="XX"):
        return client.post("/api/donnees/quarantine", json={"symbol": symbol, "date": day, "decision": decision})
    assert decide("2024-03-01", "rejetee").json()["status"] == "rejetee"
    refused = decide("2024-04-01", "rejetee")
    assert (refused.status_code, refused.json()["detail"]) == (422, "not_a_spike")
    assert decide("2024-04-01", "gardee").status_code == 200 and decide("2024-04-01", "nimporte").status_code == 422
    assert decide("2024-03-02", "gardee").status_code == 404 and decide("2024-03-01", "gardee", "YY").status_code == 404
    assert client.get("/api/donnees/quarantine").json()["n_pending"] == 0
    assert decide("2024-03-01", "a_valider").status_code == 200 and client.get("/api/donnees/quarantine").json()["n_pending"] == 1


def test_sessions_and_page_in_both_languages(store):
    client = TestClient(app)
    for lang, word in (("fr", "Quarantaine"), ("en", "Quarantine")):

        page = client.get(f"/donnees?lang={lang}").text
        assert 'id="dx-p-quar"' in page and 'id="dx-p-gaps"' in page and word in page
