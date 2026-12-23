"""Passe de prédictions accélérée (01/12/2026) : les lignes écrites sont EXACTEMENT celles d'avant, au bit près.

Une vraie passe (`run_daily_predictions` -> `predict_live` -> `build_full_feature_pool`, rattrapage compris) sur quatre champions
d'une même cible qui lisent des jeux de séries différents, une fois avec la mémoire des variables par série
(`features/column_memo.py`) et une fois sans : toutes les colonnes de toutes les lignes `prediction` doivent être égales. Les
modèles sont des faux déterministes (aucun entraînement) dont la sortie dépend de chaque bit des variables lues.
"""
from __future__ import annotations

import copy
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


class _WindowValueModel(_WindowModel):
    """Réseau à fenêtre « valeur exacte » : ses probabilités de classes dépendent des bornes (`bounds_`) réglées par `predict_live`."""

    is_value_model = True
    TRAINING_BOUNDS = (-0.5, 0.5)

    def __init__(self, n_features: int, seed: int):
        super().__init__(n_features, seed)
        self.bounds_ = self.TRAINING_BOUNDS

    def predict_value(self, X, context=None):
        return np.tanh(np.asarray(X, dtype=float) @ self.w[:, 0]) / 100

    def predict_proba(self, X, context=None):
        lo, hi = self.bounds_
        r = self.predict_value(X)
        z = np.exp(np.column_stack([lo - r, r - lo, hi - r, r - hi]))
        return z / z.sum(axis=1, keepdims=True)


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
    monkeypatch.setattr(predict_module, "joblib", SimpleNamespace(load=lambda path: copy.deepcopy(bundles[path])))   # comme un fichier relu
    monkeypatch.setattr(predict_module, "ingest", lambda objective, universe, *a, **k: raw.loc[universe.start_date:].copy())
    return SimpleNamespace(tmp=tmp_path, template=db_path, candidates=candidates, bundles=bundles, raw=raw,
                           store=DataStore(root=str(tmp_path / "store")))


def _run_pass(setup, name: str, **predict_options) -> list[tuple]:
    db = str(setup.tmp / f"{name}.db")
    shutil.copyfile(setup.template, db)
    fn = partial(predict_module.predict_live, raw_cache=predict_module.RawCache(), store=setup.store, **predict_options)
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


@pytest.fixture
def window_value_pass(pass_setup):
    """La même passe, réduite au réseau à fenêtre, devenu un modèle « valeur exacte » (GRU sur une cible `__val`)."""
    window = [c for c in pass_setup.candidates if c.horizon == 20]
    bundle = pass_setup.bundles[window[0].artifact_path]
    bundle["model"] = _WindowValueModel(len(bundle["feature_names"]), seed=3)
    return SimpleNamespace(**{**vars(pass_setup), "candidates": window})


def _spy_as_of(monkeypatch) -> list[pd.Timestamp]:
    bars: list[pd.Timestamp] = []
    real = predict_module._pool_as_of

    def spying(model_raw, config, target_col, formulas, t, *a):
        bars.append(t)
        return real(model_raw, config, target_col, formulas, t, *a)

    monkeypatch.setattr(predict_module, "_pool_as_of", spying)
    return bars


def _spy_bounds(monkeypatch) -> list[tuple[float, float]]:
    """Bornes avec lesquelles le modèle a vraiment prédit."""
    used: list[tuple[float, float]] = []
    real = _WindowValueModel.predict_proba

    def spying(self, X, context=None):
        used.append(self.bounds_)
        return real(self, X, context)

    monkeypatch.setattr(_WindowValueModel, "predict_proba", spying)
    return used


def _thresholds_fail_on(monkeypatch, bars) -> None:
    """Le calcul des seuils lève une erreur aux barres `bars`, et seulement là."""
    real = predict_module.live_class_thresholds

    def failing(series, *a, **k):
        if series.index[-1] in bars:
            raise RuntimeError("seuils impossibles à cette barre")
        return real(series, *a, **k)

    monkeypatch.setattr(predict_module, "live_class_thresholds", failing)


def _bounds_at(setup, t) -> tuple[float, float]:
    config = _config(20)
    return predict_module.live_class_thresholds(setup.raw["TGT"].loc[:t], 20, config.objective.flat_thr,
                                                spec=predict_module.spec_for(config))


def test_window_value_model_backfill_bars_skip_the_as_of_pool(window_value_pass, monkeypatch):
    """22/12/2026 : un GRU « valeur exacte » reconstruisait à chaque passe le pool de chacune de ses barres de rattrapage (jusqu'à 30),
    réglait ses bornes, puis sautait la barre sans rien écrire."""
    today = window_value_pass.raw.index[-1]
    expected = _bounds_at(window_value_pass, today)
    built, used = _spy_as_of(monkeypatch), _spy_bounds(monkeypatch)
    rows = _run_pass(window_value_pass, "window_value")
    assert built == []
    assert [r[1] for r in rows] == [str(today)] and rows[0][12] == 0          # la barre du jour, seule
    assert used == [expected]                                                 # lue avec les bornes du jour


@pytest.mark.parametrize("n_failing", [1, 2, 4])
def test_window_value_model_keeps_the_bounds_of_the_last_good_bar(window_value_pass, monkeypatch, n_failing):
    """Seuils en échec à la dernière barre (et à la précédente) : le modèle lit ses probabilités avec les bornes de la dernière barre de
    rattrapage qui les donne, comme quand toutes étaient parcourues ; aucune ne les donne : les bornes de l'entraînement."""
    index = window_value_pass.raw.index
    training = _WindowValueModel.TRAINING_BOUNDS
    expected = training if n_failing == 4 else _bounds_at(window_value_pass, index[-1 - n_failing])
    assert n_failing == 4 or expected != training
    used = _spy_bounds(monkeypatch)
    _thresholds_fail_on(monkeypatch, set(index[-n_failing:]))
    rows = _run_pass(window_value_pass, f"failing_{n_failing}")
    assert len(rows) == 1
    assert used == [expected]


def test_window_value_model_ignores_the_bounds_of_an_incomplete_bar(window_value_pass, monkeypatch):
    """Une barre de rattrapage où une variable manque n'a jamais réglé les bornes : le repli remonte à la précédente."""
    index = window_value_pass.raw.index
    expected = _bounds_at(window_value_pass, index[-3])
    real = predict_module._pool_as_of

    def holed(model_raw, config, target_col, formulas, t, *a):
        pool = real(model_raw, config, target_col, formulas, t, *a)
        if t == index[-2]:
            pool = pool.copy()
            pool.loc[t] = np.nan
        return pool

    monkeypatch.setattr(predict_module, "_pool_as_of", holed)
    used = _spy_bounds(monkeypatch)
    _thresholds_fail_on(monkeypatch, {index[-1]})
    _run_pass(window_value_pass, "incomplete")
    assert used == [expected]


@pytest.fixture
def hollow_pass(pass_setup, monkeypatch):
    """Un seul champion, dont les variables sont choisies par le test, sur des données où `AAA` a deux accidents :
    - un zéro à la 9e barre avant la fin : son rendement sur 5 jours est une division par zéro, donc absent, à la 4e (et à elle seule
      parmi les barres de rattrapage, qui sont les 4e, 3e et 2e avant la fin) ;
    - un cours inchangé à la 3e : le rendement du jour y vaut exactement 0, et un rapport divisé par lui est absent."""
    raw = pass_setup.raw
    aaa = raw.columns.get_loc("AAA")
    raw.iloc[-9, aaa] = 0.0
    raw.iloc[-3, aaa] = raw.iloc[-4, aaa]
    fitted: list[pd.Timestamp] = []                                # dernière barre de chaque pool paramétrique construit
    real = engine.build_parametric_pool

    def spying(cut, *a, **k):
        fitted.append(cut.index[-1])
        return real(cut, *a, **k)

    monkeypatch.setattr(engine, "build_parametric_pool", spying)

    def run(name: str, names: list[str], formulas: tuple[str, ...] = (), max_backfill: int = 30):
        candidate = pass_setup.candidates[0]
        bundle = pass_setup.bundles[candidate.artifact_path]
        bundle.update(model=_LinearModel(len(names), seed=9), feature_pool=names, feature_names=names, interaction_formulas=list(formulas),
                      scaler=RobustScaler().fit(np.random.default_rng(3).normal(0, 1, (50, len(names)))))
        fitted.clear()
        rows = _run_pass(SimpleNamespace(**{**vars(pass_setup), "candidates": [candidate]}), name, max_backfill=max_backfill)
        return [r[1] for r in rows], list(fitted), rows

    return SimpleNamespace(run=run, bars=list(raw.index[-4:]), monkeypatch=monkeypatch)


def _days(bars) -> list[str]:
    return [str(b) for b in bars]


def test_a_bar_with_a_missing_rolling_feature_is_dropped_before_the_fits(hollow_pass):
    """22/12/2026 : une barre rattrapée où une variable manque n'a jamais de ligne, et la passe suivante la reprend. Ses modèles de
    volatilité (l'essentiel du coût d'un pool) étaient pourtant ajustés à chaque passe avant de s'en apercevoir."""
    _, b3, b2, today = hollow_pass.bars
    written, fitted, _ = hollow_pass.run("rolling", ["TGT_ret_5d", "AAA_ret_5d", "TGT_kalman_filtered"])
    assert written == _days([b3, b2, today])
    assert fitted == [today, b3, b2]                               # avant : la 4e barre avant la fin aussi, pour rien


def test_a_bar_with_a_missing_interaction_is_dropped_before_the_fits(hollow_pass):
    b4, _, b2, today = hollow_pass.bars
    formula = "TGT_ret_5d__ratio__AAA_ret_1d"                      # deux opérandes présentes, un dénominateur nul à la 3e barre
    written, fitted, _ = hollow_pass.run("interaction", ["TGT_ret_5d", formula, "TGT_kalman_filtered"], (formula,))
    assert written == _days([b4, b2, today])
    assert fitted == [today, b4, b2]


def test_a_fitted_feature_missing_still_drops_the_bar_after_its_fit(hollow_pass):
    """La partie glissante ne dit rien d'une variable ajustée : la barre suit l'ancien chemin, et reste sans ligne."""
    b4, b3, b2, today = hollow_pass.bars
    spied = engine.build_parametric_pool

    def holed(cut, *a, **k):
        pool = spied(cut, *a, **k)
        if cut.index[-1] == b2:
            pool.loc[b2, "TGT_kalman_filtered"] = np.nan
        return pool

    hollow_pass.monkeypatch.setattr(engine, "build_parametric_pool", holed)
    written, fitted, _ = hollow_pass.run("fitted", ["TGT_ret_5d", "TGT_kalman_filtered"])
    assert written == _days([b4, b3, today])
    assert fitted == [today, b4, b3, b2]


def test_a_dropped_bar_keeps_its_place_in_the_backfill_limit(hollow_pass):
    """La barre abandonnée compte toujours parmi les `max_backfill` : sinon une plus ancienne remonterait et recevrait une ligne."""
    _, _, b2, today = hollow_pass.bars
    formula = "TGT_ret_5d__ratio__AAA_ret_1d"
    written, fitted, _ = hollow_pass.run("limit", ["TGT_ret_5d", formula], (formula,), max_backfill=2)
    assert written == _days([b2, today])                           # la 3e est abandonnée, la 4e hors des deux dernières
    assert fitted == [today, b2]


def test_dropping_a_bar_early_changes_no_row(hollow_pass):
    formula = "TGT_ret_5d__ratio__AAA_ret_1d"
    names = ["TGT_ret_5d", "AAA_ret_5d", formula, "TGT_kalman_filtered", "AAA_kalman_filtered", "AAA_heston_theta"]
    _, fitted, early = hollow_pass.run("early", names, (formula,))
    hollow_pass.monkeypatch.setattr(predict_module, "rolling_row_complete", lambda *a, **k: True)
    _, fitted_before, before = hollow_pass.run("before", names, (formula,))
    assert early == before                                         # toutes les colonnes, au bit près
    assert (len(fitted), len(fitted_before)) == (2, 4)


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
