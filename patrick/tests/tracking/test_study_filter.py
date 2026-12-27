"""Filtre d'alignement des études (`tracking/study_filter.py`) : suspect écarté, sain gardé, inconnu compté à part."""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from patrick.data.store import snapshot_rel
from patrick.tracking import db, study_filter


def _config(symbol: str, *, source="yfinance", rule=2, version=2, tickers=("OTHER",), lags=None) -> dict:
    return {"objective": {"target_symbol": symbol, "target_source": source, "session_rule": rule,
                          "alignment": {"version": version, "column_lags": lags or {}}},
            "universe": {"yf_tickers": list(tickers), "fred_series": {}}, "validation": {"holdout_months": 15}}


@pytest.fixture
def world(tmp_path):
    """Une base et un magasin : `add(run_id, config, table)` crée un run et, si elle est donnée, sa table d'entraînement."""
    conn = db.connect(str(tmp_path / "patrick.db"))
    root = tmp_path / "store"

    def add(run_id: str, config, table: pd.DataFrame | None = None) -> None:
        snapshot = f"2026-12-01__raw_X__{run_id}"
        db.upsert_snapshot(conn, snapshot, run_id, 1, 0, "api")
        text = config if isinstance(config, str) else json.dumps(config)
        target = "X" if isinstance(config, str) else config["objective"]["target_symbol"]
        db.create_run(conn, run_id, target, 1, snapshot, text, "h", "sha", 1)
        if table is not None:
            path = root / snapshot_rel(snapshot)
            path.parent.mkdir(parents=True, exist_ok=True)
            table.to_parquet(path)

    yield conn, root, add
    conn.close()


def _table(target: str, *, stray: str | None = None, n: int = 1500) -> pd.DataFrame:
    rng = np.random.default_rng(3)
    idx = pd.bdate_range("2018-01-01", periods=n, name="Date")
    price = pd.Series(100 * np.exp(np.cumsum(rng.normal(0, 0.01, n))), index=idx)
    df = pd.DataFrame({target: price, "OTHER": np.exp(np.cumsum(rng.normal(0, 0.01, n)))}, index=idx)
    if stray == "leak":
        df["STRAY"] = price.shift(-1).ffill()
    elif stray == "honest":
        df["STRAY"] = np.exp(np.cumsum(rng.normal(0, 0.01, n)))
    return df


def test_each_run_is_kept_suspect_or_unknown(world):
    conn, root, add = world
    add("fred", _config("DGS2", source="fred"), _table("DGS2"))
    add("fx1", _config("EURUSD=X", rule=1), _table("EURUSD=X"))
    add("fx2", _config("EURUSD=X"), _table("EURUSD=X"))
    add("clean", _config("AAA"), _table("AAA"))
    add("stray_leak", _config("AAA"), _table("AAA", stray="leak"))
    add("stray_ok", _config("AAA"), _table("AAA", stray="honest"))
    add("stray_lagged", _config("AAA", lags={"STRAY": 1}), _table("AAA", stray="leak"))
    add("no_table", _config("AAA"))
    add("no_guard", _config("AAA", version=0), _table("AAA"))
    add("unreadable", "{}")

    runs = study_filter.select_runs(conn, ["fred", "fx1", "fx2", "clean", "stray_leak", "stray_ok", "stray_lagged", "no_table", "no_guard",
                                           "unreadable", "missing", "clean"], root)

    assert runs.kept == {"fx2", "clean", "stray_ok", "stray_lagged"}
    assert set(runs.suspect) == {"fred", "fx1", "stray_leak"} and runs.suspect["stray_leak"] == study_filter.UNDECLARED
    assert runs.unknown == {"no_table": study_filter.NO_TABLE, "no_guard": study_filter.NO_GUARD,
                            "unreadable": study_filter.UNREADABLE, "missing": study_filter.UNREADABLE}
    lines = runs.describe()
    assert "4 run(s) gardé(s) sur 11, 3 suspect(s) écarté(s), 4 de statut inconnu" in lines[0]
    assert any("inconnu, 2 run(s)" in line for line in lines)


def test_the_filter_works_on_a_read_only_connection(world, tmp_path):
    import sqlite3

    _, root, add = world
    add("clean", _config("AAA"), _table("AAA"))
    ro = sqlite3.connect((tmp_path / "patrick.db").as_uri() + "?mode=ro", uri=True)
    try:
        assert study_filter.select_runs(ro, ["clean"], root).kept == {"clean"}
    finally:
        ro.close()
