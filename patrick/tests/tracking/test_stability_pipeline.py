"""AM27 (lot J) : `patrick stability` avec le VRAI pipeline, sur des données synthétiques et un petit profil (suite lente)."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.config.schema import RunConfig
from patrick.data.sources import yfinance_source
from patrick.data.store import DataStore
from patrick.pipeline import engine
from patrick.tracking import db as trackdb
from patrick.tracking import reproduce as repro

pytestmark = pytest.mark.slow


def _files(root):
    """Fichiers et dates, sans les verrous vides de `net.single_flight` : ils évitent deux téléchargements simultanés et ne portent aucune donnée."""
    locks = root / "cache" / "locks"
    return {str(p.relative_to(root)): p.stat().st_mtime_ns for p in root.rglob("*")
            if p.is_file() and not (p.parent == locks and p.suffix == ".lock" and p.stat().st_size == 0)}


def test_two_seeds_of_a_small_real_training_stay_in_their_own_folder(tmp_path, monkeypatch):
    home = tmp_path / "home"
    for name, folder in {"PATRICK_DB_PATH": "patrick.db", "PATRICK_DATA_ROOT": "", "PATRICK_STORE_ROOT": "store", "PATRICK_CACHE_ROOT": "cache",
                         "PATRICK_FEATURE_CACHE_ROOT": "features", "PATRICK_FEATURE_CACHE_SHARED_ROOT": "shared", "PATRICK_ARTIFACT_BASE": "models"}.items():
        monkeypatch.setenv(name, str(home / folder))
    home.mkdir()
    rng = np.random.default_rng(0)
    n = 900
    raw = pd.DataFrame({"IDX_TEST": 100 * np.exp(np.cumsum(rng.normal(0, 0.01, n))), "SPX_LIKE": 3000 * np.exp(np.cumsum(rng.normal(0, 0.01, n)))},
                       index=pd.bdate_range("2015-01-01", periods=n))
    store = DataStore()
    snapshot = store.save("raw_^TEST", raw)
    config = RunConfig.model_validate({
        "name": "stab", "objective": {"target_symbol": "^TEST", "horizons": [1, 3], "regimes": ["GLOBAL"]},
        "universe": {"yf_tickers": ["SPX_LIKE"], "fred_series": {}, "start_date": "2015-01-01"},
        "features": {"families": ["technical"], "pool_prefilter": 30}, "validation": {"n_wf_folds": 2, "min_train_frac": 0.5},
        "selection": {"method": "shap", "n_features_grid": [5], "shap_sample": 100}, "sampler": {"candidates": ["none"]},
        "models": {"algos": ["XGBoost"]}, "tuning": {"enabled": False}, "output": {"dir": str(home / "runs"), "seed": 42}})
    conn = trackdb.connect(str(home / "patrick.db"))
    trackdb.upsert_snapshot(conn, snapshot, "h", 0, 1, "api")
    trackdb.create_run(conn, "origine", "^TEST", 3, snapshot, config.model_dump_json(), "h", "sha", 42)
    monkeypatch.setattr(engine, "ingest", lambda *a, **k: pytest.fail("le rejeu doit relire le snapshot, pas télécharger"))
    monkeypatch.setattr(yfinance_source, "_fetch_ohlc", lambda *a, **k: None)
    before = {k: v for k, v in _files(home).items() if not k.startswith("patrick.db")}
    out = repro.stability(conn, "origine", str(tmp_path / "work"), n_seeds=2)
    after = {k: v for k, v in _files(home).items() if not k.startswith("patrick.db")}
    assert [r["seed"] for r in out["seeds"]] == [42, 43] and out["spread"]["AUC_dir"]["sd"] >= 0 and 0 < out["same_direction"] <= 1
    assert out["seeds"][0]["metrics"] != out["seeds"][1]["metrics"]                       # la graine change bien quelque chose
    assert after == before                                                              # rien d'écrit hors du dossier de travail
    assert conn.execute("SELECT horizon, purpose, COUNT(*) FROM holdout_access GROUP BY 1, 2").fetchall() == [(3, "diagnostic", 2)]
    seed_db = trackdb.connect(str(tmp_path / "work" / "seed-42" / "patrick.db"))
    assert seed_db.execute("SELECT DISTINCT horizon FROM run").fetchall() == [(3,)]         # l'autre horizon du lancement n'est pas rejoué
    seed_db.close()
    assert conn.execute("SELECT COUNT(*) FROM champion").fetchone()[0] == 0
