"""Mémoire des variables par série (`features/column_memo.py`) : un pool construit pendant une passe de prédictions, avec des
morceaux relus d'un autre horizon, est EXACTEMENT celui d'un calcul complet (comparaison au bit près, sans tolérance)."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.config.schema import RunConfig
from patrick.features import column_memo, parametric_parallel, pool_cache
from patrick.pipeline import engine
from patrick.selection.universe_reduction import restrict_to_required_series


@pytest.fixture(autouse=True)
def _no_disk_cache(tmp_path, monkeypatch):
    # Sans cache disque : chaque pool est vraiment calculé, avec ou sans la mémoire.
    monkeypatch.setenv("PATRICK_FEATURE_CACHE", "0")
    monkeypatch.setenv("PATRICK_SETTINGS_PATH", str(tmp_path / "settings.json"))
    monkeypatch.delenv(parametric_parallel.ENV_JOBS, raising=False)
    monkeypatch.setattr(engine, "download_ohlc", lambda *a, **k: None)   # pas de réseau pour la cible fictive


def _raw(n=300, seed=5) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2019-01-01", periods=n)
    cols = {"TGT": 100 * np.exp(np.cumsum(rng.normal(0, 0.01, n)))}
    for name in ("AAA", "BBB", "CCC", "DDD"):
        cols[name] = 50 * np.exp(np.cumsum(rng.normal(0, 0.012, n)))
    raw = pd.DataFrame(cols, index=idx)
    raw.iloc[::37, 3] = np.nan          # des trous : le calcul et l'empreinte doivent les traiter tels quels
    return raw


def _config() -> RunConfig:
    return RunConfig.model_validate({
        "name": "memo", "objective": {"target_symbol": "^TGT", "horizons": [1]},
        "features": {"families": ["technical", "spike", "vol_models", "long_cycle"],
                     "vol_models": ["kalman", "heston_proxy"]}})


def _models(raw: pd.DataFrame, config: RunConfig) -> list[list[str]]:
    """Trois « horizons » qui lisent des jeux de séries différents qui se recouvrent (comme les vrais champions d'une cible)."""
    full = engine.build_full_feature_pool(raw, config, "TGT")
    pick = lambda prefixes: [c for c in full.columns if c.split("_")[0] in prefixes][::7]
    return [pick({"TGT", "AAA"}), pick({"TGT", "AAA", "BBB"}), pick({"TGT", "CCC", "DDD"})]


def _pools(raw, config, feature_sets, cut=None):
    out = []
    for names in feature_sets:
        model_raw = restrict_to_required_series(raw, names, "TGT")
        out.append(engine.build_full_feature_pool(model_raw.loc[:cut] if cut is not None else model_raw, config, "TGT"))
    return out


def test_series_digest_follows_exact_content():
    raw = _raw()
    s = raw["AAA"]
    assert column_memo.series_digest(s) == column_memo.series_digest(raw[["AAA", "BBB"]]["AAA"])   # même série, autre cadre
    other = s.copy()
    other.iloc[-1] = np.nextafter(other.iloc[-1], np.inf)                                            # un seul bit
    assert column_memo.series_digest(other) != column_memo.series_digest(s)
    assert column_memo.series_digest(s.iloc[:-1]) != column_memo.series_digest(s)                   # tronquée
    assert column_memo.series_digest(s.rename("ZZZ")) != column_memo.series_digest(s)               # autre nom
    shifted = s.copy()
    shifted.index = shifted.index + pd.Timedelta(days=1)
    assert column_memo.series_digest(shifted) != column_memo.series_digest(s)                       # autre index
    assert column_memo.series_digest(s.astype("float32")) != column_memo.series_digest(s)           # autre type


def test_memo_is_bounded_and_forgets_least_recently_used():
    part = pd.DataFrame({"x": np.zeros(1000)})                 # 8 000 octets de valeurs + l'index
    size = column_memo._nbytes([part])
    memo = column_memo.ColumnMemo(max_bytes=2 * size)
    memo.put(("a",), [part])
    memo.put(("b",), [part])
    assert memo.get(("a",)) is not None                        # « a » vient de servir
    memo.put(("c",), [part])
    assert memo.get(("b",)) is None and memo.get(("a",)) is not None and memo.get(("c",)) is not None
    assert memo.bytes <= memo.max_bytes
    memo.put(("big",), [pd.DataFrame({"x": np.zeros(10_000)})])
    assert memo.get(("big",)) is None                          # plus gros que toute la mémoire : jamais gardé


def test_memo_is_inactive_outside_a_pass():
    assert column_memo.active() is None
    with column_memo.activate() as memo:
        assert column_memo.active() is memo
    assert column_memo.active() is None


def test_pools_with_memo_are_bit_identical_to_full_computation():
    raw, config = _raw(), _config()
    feature_sets = _models(raw, config)
    cut = raw.index[-5]                        # une barre de rattrapage : pool « à la date t » sur les séries coupées
    expected = _pools(raw, config, feature_sets) + _pools(raw, config, feature_sets, cut)
    with column_memo.activate() as memo:
        got = _pools(raw, config, feature_sets) + _pools(raw, config, feature_sets, cut)
    for e, g in zip(expected, got, strict=True):
        pd.testing.assert_frame_equal(e, g, check_exact=True)
        assert list(e.columns) == list(g.columns)
    assert memo.hits > 0                       # TGT et AAA servent à plusieurs « horizons » : relus, pas recalculés
    assert memo.misses > 0


def test_memo_never_crosses_feature_settings():
    raw, config = _raw(), _config()
    other = config.model_copy(update={"features": config.features.model_copy(update={"vol_models": ["kalman"]})})
    with column_memo.activate():
        first = engine.build_full_feature_pool(raw, config, "TGT")
        second = engine.build_full_feature_pool(raw, other, "TGT")
    pd.testing.assert_frame_equal(second, engine.build_full_feature_pool(raw, other, "TGT"), check_exact=True)
    assert set(first.columns) != set(second.columns)


def test_disk_cache_key_is_unchanged_by_the_memo(monkeypatch):
    raw, config = _raw(), _config()
    keys: list[str] = []
    real_key = pool_cache.cache_key
    monkeypatch.setattr(pool_cache, "cache_key", lambda *a, **k: keys.append(real_key(*a, **k)) or keys[-1])
    monkeypatch.setenv("PATRICK_FEATURE_CACHE", "1")
    engine.build_full_feature_pool(raw, config, "TGT")
    without = list(keys)
    keys.clear()
    pool_cache.take_stats()
    monkeypatch.setenv("PATRICK_FEATURE_CACHE_ROOT", str(pool_cache._root().parent / "other_feature_cache"))
    with column_memo.activate():
        engine.build_full_feature_pool(raw, config, "TGT")
    assert keys == without


@pytest.mark.slow  # processus loky : quelques secondes de démarrage
def test_parallel_parametric_pools_with_memo_are_bit_identical(monkeypatch):
    monkeypatch.setenv(parametric_parallel.ENV_JOBS, "2")
    raw, config = _raw(), _config()
    feature_sets = _models(raw, config)
    expected = _pools(raw, config, feature_sets)
    with column_memo.activate() as memo:
        got = _pools(raw, config, feature_sets)
    for e, g in zip(expected, got, strict=True):
        pd.testing.assert_frame_equal(e, g, check_exact=True)
    assert memo.hits > 0
