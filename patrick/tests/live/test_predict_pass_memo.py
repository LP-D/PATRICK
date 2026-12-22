"""Passe de prédictions accélérée (01/12/2026) : les lignes écrites sont EXACTEMENT celles d'avant, au bit près.

Une vraie passe (`run_daily_predictions` -> `predict_live` -> `build_full_feature_pool`, rattrapage compris) sur quatre champions
d'une même cible qui lisent des jeux de séries différents, une fois avec la mémoire des variables par série
(`features/column_memo.py`) et une fois sans : toutes les colonnes de toutes les lignes `prediction` doivent être égales. Les
modèles sont des faux déterministes (aucun entraînement) dont la sortie dépend de chaque bit des variables lues.
"""
from __future__ import annotations

import shutil
import sqlite3
from functools import partial
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from sklearn.preprocessing import RobustScaler

from patrick.config.schema import RunConfig
from patrick.data.store import DataStore
from patrick.features import column_memo, parametric_parallel, pool_cache
from patrick.live import predict as predict_module
from patrick.live.refresh import PredictCandidate, run_daily_predictions
from patrick.pipeline import engine
from patrick.selection.universe_reduction import restrict_to_required_series
from patrick.tracking import db as trackdb


class _LinearModel:
    """Probabilités = softmax(X @ W) : un bit de plus dans une variable change la sortie."""

    classes_ = np.array([0, 1, 2, 3])

    def __init__(self, n_features: int, seed: int):
        self.w = np.random.default_rng(seed).normal(0, 1, (n_features, 4))

    def predict_proba(self, X, context=None):
        z = np.asarray(X, dtype=float) @ self.w
        z = np.exp(z - z.max(axis=1, keepdims=True))
        return z / z.sum(axis=1, keepdims=True)

    def predict(self, X):
        return self.classes_[np.argmax(self.predict_proba(X), axis=1)]


class _WindowModel(_LinearModel):
    """Réseau à fenêtre : lit les `window` dernières lignes ; ses barres de rattrapage sont sautées."""

    needs_history = True
    window = 3


def _raw(n=260, seed=11) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2018-09-03", periods=n)
    cols = {"TGT": 100 * np.exp(np.cumsum(rng.normal(0, 0.01, n)))}
    for name in ("AAA", "BBB", "CCC"):
        cols[name] = 50 * np.exp(np.cumsum(rng.normal(0, 0.012, n)))
    return pd.DataFrame(cols, index=idx)


def _config(horizon: int, start: str = "2018-09-03") -> RunConfig:
    return RunConfig.model_validate({
        "name": "memo-pass", "objective": {"target_symbol": "^TGT", "horizons": [horizon]},
        "universe": {"yf_tickers": ["AAA", "BBB", "CCC"], "fred_series": {}, "start_date": start},
        "features": {"families": ["technical", "vol_models", "interactions"], "vol_models": ["kalman", "heston_proxy"]}})


@pytest.fixture
def pass_setup(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_FEATURE_CACHE", "0")            # chaque pool vraiment calculé, avec ou sans la mémoire
    monkeypatch.delenv(parametric_parallel.ENV_JOBS, raising=False)
    monkeypatch.setattr(engine, "download_ohlc", lambda *a, **k: None)   # pas de réseau pour la cible fictive
    raw = _raw()
    full = engine.build_full_feature_pool(raw, _config(1), "TGT")
    usable = [c for c in full.columns if c != "TGT" and full[c].iloc[-30:].notna().all() and full[c].notna().sum() > 120]

    def by_series(names: set[str]) -> list[str]:
        # Des variables causales ET l'ajustement de Kalman sur tout l'historique : celui-là change quand la
        # série est coupée (rattrapage) ou commence plus tard (autre univers), une mémoire mal clée se verrait.
        mine = [c for c in usable if c.split("_")[0] in names]
        fitted = [c for c in mine if c.endswith("_kalman_filtered")]
        return mine[::4][:8] + [c for c in fitted if c not in mine[::4][:8]]

    formula = f"{by_series({'AAA'})[1]}__prod__{by_series({'TGT'})[2]}"
    specs = [  # (horizon, séries lues, formules, modèle, début d'univers -- un autre début = d'autres données sous les mêmes noms)
        (1, {"TGT", "AAA"}, [formula], _LinearModel, "2018-09-03"),
        (5, {"TGT", "AAA", "BBB"}, [], _LinearModel, "2018-09-03"),
        (10, {"TGT", "AAA", "CCC"}, [formula], _LinearModel, "2018-12-03"),
        (20, {"TGT", "BBB"}, [], _WindowModel, "2018-09-03"),
    ]
    db_path = str(tmp_path / "template.db")
    conn = trackdb.connect(db_path)
    trackdb.upsert_snapshot(conn, "s", "h", 0, 0, None)
    bundles, candidates = {}, []
    trained_on = str(raw.index[-5].date())                        # 4 barres depuis l'entraînement : 3 de rattrapage + celle du jour
    for i, (h, series, formulas, model_cls, start) in enumerate(specs):
        config = _config(h, start)
        names = by_series(series) + formulas
        own = raw.loc[start:]
        pool = engine.build_full_feature_pool(restrict_to_required_series(own, names, "TGT"), config, "TGT", formulas)
        run_id = f"r{h}"
        trackdb.create_run(conn, run_id, target="^TGT", horizon=h, snapshot_id="s", config_json=config.model_dump_json(),
                           config_hash="h", git_sha="g", seed=42)
        conn.execute("UPDATE run SET status = 'done', finished_at = ? WHERE run_id = ?", (trained_on, run_id))
        tid = trackdb.create_trial(conn, run_id, "GLOBAL", "Fake", "none", len(names), "shap")
        path = str(tmp_path / f"{run_id}.joblib")
        trackdb.mark_best_trial(conn, tid, artifact_path=path)
        bundles[path] = {"model": model_cls(len(names), seed=i), "feature_pool": names, "feature_names": names, "target_col": "TGT",
                         "scaler": RobustScaler().fit(pool[names].to_numpy()), "interaction_formulas": formulas}
        candidates.append(PredictCandidate(target="^TGT", horizon=h, run_id=run_id, trial_id=tid, artifact_path=path))
    conn.commit()
    conn.close()
    monkeypatch.setattr(predict_module, "joblib", SimpleNamespace(load=lambda path: bundles[path]))
    monkeypatch.setattr(predict_module, "ingest", lambda objective, universe, *a, **k: raw.loc[universe.start_date:].copy())
    return SimpleNamespace(tmp=tmp_path, template=db_path, candidates=candidates, store=DataStore(root=str(tmp_path / "store")))


def _run_pass(setup, name: str) -> list[tuple]:
    db = str(setup.tmp / f"{name}.db")
    shutil.copyfile(setup.template, db)
    fn = partial(predict_module.predict_live, raw_cache=predict_module.RawCache(), store=setup.store)
    summary = run_daily_predictions(setup.candidates, predict_live_fn=fn, db_path=db, track_failures=False)
    assert not summary.failures, [o.error for o in summary.failures]
    conn = sqlite3.connect(db)
    rows = conn.execute("SELECT * FROM prediction WHERE split = 'live' ORDER BY trial_id, ts").fetchall()
    conn.close()
    return rows


def test_pass_with_memo_writes_exactly_the_same_rows(pass_setup, monkeypatch):
    seen: list[column_memo.ColumnMemo] = []
    real_activate = column_memo.activate

    def spying_activate(memo=None):
        memo = memo or column_memo.ColumnMemo()
        seen.append(memo)
        return real_activate(memo)

    monkeypatch.setattr(column_memo, "activate", spying_activate)
    with_memo = _run_pass(pass_setup, "with_memo")
    assert seen and seen[0].hits > 0                              # TGT, AAA, BBB lus par plusieurs horizons : relus

    monkeypatch.setattr(column_memo, "active", lambda: None)      # le calcul d'avant : chaque pool en entier
    without = _run_pass(pass_setup, "without_memo")

    assert with_memo == without                                   # toutes les colonnes, valeurs flottantes comprises, au bit près
    backfilled = [r for r in with_memo if r[12] == 1]             # live_backfill
    assert len(backfilled) == 3 * 3                               # 3 barres pour chacun des 3 modèles sans fenêtre
    assert len(with_memo) == 3 * 4 + 1                            # le réseau à fenêtre : la barre du jour seulement


def test_window_model_backfill_bars_skip_the_as_of_pool(pass_setup, monkeypatch):
    calls: list[int] = []
    real = predict_module._pool_as_of

    def counting(model_raw, *a, **k):
        calls.append(model_raw.shape[1])
        return real(model_raw, *a, **k)

    monkeypatch.setattr(predict_module, "_pool_as_of", counting)
    window = [c for c in pass_setup.candidates if c.horizon == 20]
    rows = _run_pass(SimpleNamespace(**{**vars(pass_setup), "candidates": window}), "window_only")
    assert calls == []                                            # avant : un pool complet par barre de rattrapage, jeté aussitôt
    assert len(rows) == 1 and rows[0][12] == 0                    # la barre du jour est bien écrite


def _last_bars(root) -> list[pd.Timestamp]:
    return sorted(pd.read_parquet(p).index[-1] for p in root.rglob("*.parquet"))


def test_pass_stores_the_pools_of_the_day_and_never_those_of_a_backfilled_bar(pass_setup, monkeypatch):
    """22/12/2026 : 73 % des pools qu'une passe écrivait (30,8 Go le 20/12) étaient ceux de barres rattrapées, jamais relus. Les pools du
    jour restent écrits : la passe suivante sur des données inchangées (week-end), une explication ou une mesure de dérive les relisent."""
    today = _raw().index[-1]
    without_cache = _run_pass(pass_setup, "without_cache")

    root = pass_setup.tmp / "pools"
    monkeypatch.setenv("PATRICK_FEATURE_CACHE", "1")
    monkeypatch.setenv("PATRICK_FEATURE_CACHE_ROOT", str(root))
    pool_cache.take_stats()
    first = _run_pass(pass_setup, "first")
    bars = _last_bars(root)
    assert bars == [today] * (2 * len(pass_setup.candidates))     # base + paramétrique du jour, pour chaque modèle

    pool_cache.take_stats()
    second = _run_pass(pass_setup, "second")                      # mêmes données, signaux à refaire : les pools du jour sont relus
    stats = pool_cache.take_stats()
    assert stats["base"]["hits"] == stats["parametric"]["hits"] == len(pass_setup.candidates)
    assert _last_bars(root) == bars

    assert sum(r[12] == 1 for r in first) == 3 * 3                # les barres rattrapées sont bien écrites en base
    assert first == without_cache and second == without_cache     # au bit près, pool écrit, relu ou seulement calculé


def test_raw_cache_is_bounded():
    cache = predict_module.RawCache(max_items=2)
    cache["a"], cache["b"] = 1, 2
    assert cache["a"] == 1                                         # « a » vient de servir
    cache["c"] = 3
    assert "b" not in cache and "a" in cache and "c" in cache
