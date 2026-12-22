"""« Calculer une fois » -- costly feature pools cached on disk, keyed by
(data vintage, fold): the base pool (fold-independent) and the parametric
pool per fit cut (`fit_end_idx`/`test_end_idx`).

Before: every run recomputed the base pool from scratch (~50-90 s on the real
^GSPC universe), and every `/targets` SHAP explanation, drift check and live
prediction rebuilt the FULL pool, parametric models included (~33 s measured
on BTC-USD), even for a snapshot already processed a minute earlier.

The key covers everything the result depends on: the raw frame's CONTENT
(its vintage -- a revised snapshot is a different key), the feature
configuration, the fit cut, and a hash of the feature source code (a fix
to a feature function invalidates every cached pool automatically).
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.config.schema import RunConfig
from patrick.features import pool_cache
from patrick.pipeline import engine as engine_module


def _raw(n=400, seed=0, bump=0.0):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2015-01-01", periods=n)
    df = pd.DataFrame({"IDX_T": 100 + np.cumsum(rng.normal(0, 1, n))}, index=idx)
    df["SPX_LIKE"] = 3000 + np.cumsum(rng.normal(0, 5, n)) + bump
    return df


def _config(**features):
    return RunConfig.model_validate({
        "objective": {"target_symbol": "^T", "horizons": [5]},
        "features": {"families": ["technical", "spike", "vol_models"], "vol_models": ["kalman"], **features},
    })


@pytest.fixture
def counting(monkeypatch):
    calls = {"technical": 0, "spike_param": 0}
    real_tech = engine_module.technical.build_technical_features
    real_spike = engine_module.spike.build_spike_features_parametric

    def tech(*a, **k):
        calls["technical"] += 1
        return real_tech(*a, **k)

    def spike_param(*a, **k):
        calls["spike_param"] += 1
        return real_spike(*a, **k)

    monkeypatch.setattr(engine_module.technical, "build_technical_features", tech)
    monkeypatch.setattr(engine_module.spike, "build_spike_features_parametric", spike_param)
    monkeypatch.setattr(engine_module, "download_ohlc", lambda *a, **k: None)
    return calls


def test_base_pool_is_computed_once_per_vintage_and_config(counting):
    raw, config = _raw(), _config()
    first = engine_module.build_base_feature_pool(raw, config, "IDX_T")
    n_calls = counting["technical"]
    second = engine_module.build_base_feature_pool(raw, config, "IDX_T")
    assert counting["technical"] == n_calls
    pd.testing.assert_frame_equal(first, second)


def test_a_revised_vintage_or_another_config_is_recomputed(counting):
    engine_module.build_base_feature_pool(_raw(), _config(), "IDX_T")
    n_calls = counting["technical"]
    engine_module.build_base_feature_pool(_raw(bump=1e-6), _config(), "IDX_T")
    assert counting["technical"] > n_calls
    n_calls = counting["technical"]
    engine_module.build_base_feature_pool(_raw(), _config(technical_lookbacks={"returns_windows": [1, 2]}), "IDX_T")
    assert counting["technical"] > n_calls


def test_parametric_pool_is_cached_per_fit_cut(counting):
    raw, config = _raw(), _config()
    a = engine_module.build_parametric_pool(raw, config, fit_end_idx=200, test_end_idx=300)
    n_calls = counting["spike_param"]
    b = engine_module.build_parametric_pool(raw, config, fit_end_idx=200, test_end_idx=300)
    assert counting["spike_param"] == n_calls
    pd.testing.assert_frame_equal(a, b)
    engine_module.build_parametric_pool(raw, config, fit_end_idx=250, test_end_idx=300)
    assert counting["spike_param"] > n_calls


def test_feature_code_change_invalidates_the_cache(counting, monkeypatch):
    raw, config = _raw(), _config()
    engine_module.build_base_feature_pool(raw, config, "IDX_T")
    n_calls = counting["technical"]
    monkeypatch.setattr(pool_cache, "FEATURE_CODE_HASH", "different-code")
    engine_module.build_base_feature_pool(raw, config, "IDX_T")
    assert counting["technical"] > n_calls


def test_cache_can_be_disabled(counting, monkeypatch):
    monkeypatch.setenv("PATRICK_FEATURE_CACHE", "0")
    raw, config = _raw(), _config()
    engine_module.build_base_feature_pool(raw, config, "IDX_T")
    n_calls = counting["technical"]
    engine_module.build_base_feature_pool(raw, config, "IDX_T")
    assert counting["technical"] == 2 * n_calls


def test_a_key_written_at_the_same_moment_by_another_process_is_not_an_error(monkeypatch):
    """17/12/2026 : WinError 5 sur `os.replace` (la passe du jour et le worker écrivaient la même clé) a fait échouer une prédiction."""
    df = pd.DataFrame({"a": [1.0, 2.0]})
    pool_cache.save("ab" + "0" * 62, df)                                  # la copie de l'autre processus est déjà en place
    target = pool_cache._path("ab" + "0" * 62)

    def busy(src, dst):
        raise PermissionError(5, "Accès refusé", str(dst))
    monkeypatch.setattr(pool_cache.os, "replace", busy)

    pool_cache.save("ab" + "0" * 62, df)                                  # aucune exception
    assert target.exists() and not list(target.parent.glob(".*.tmp"))     # le fichier temporaire est jeté

    with pytest.raises(PermissionError):                                  # sans fichier en place, l'erreur est réelle
        pool_cache.save("cd" + "0" * 62, df)
    assert not list(pool_cache._path("cd" + "0" * 62).parent.glob(".*.tmp"))


# --- Lecture seule (22/12/2026) : un pool consommé une seule fois (barre rattrapée d'une passe) n'est plus écrit -------------------------

def _stored() -> list[str]:
    return sorted(p.stem for p in pool_cache._root().rglob("*.parquet"))


def _frame() -> pd.DataFrame:
    return pd.DataFrame({"x": [0.1, 1 / 3, 2e-9]}, index=pd.bdate_range("2020-01-01", periods=3))


def test_read_only_returns_the_computed_pool_without_storing_it():
    raw, pool = _frame(), _frame() * 7
    with pool_cache.read_only():
        out = pool_cache.cached("base", raw, {}, lambda: pool)
    pd.testing.assert_frame_equal(out, pool, check_exact=True)
    assert _stored() == [] and not list(pool_cache._root().rglob("*.cost"))


def test_read_only_still_serves_a_stored_pool():
    raw, pool = _frame(), _frame() * 7
    pool_cache.cached("base", raw, {}, lambda: pool)
    with pool_cache.read_only():
        out = pool_cache.cached("base", raw, {}, lambda: pytest.fail("déjà en cache : jamais recalculé"))
    pd.testing.assert_frame_equal(out, pool, check_exact=True)


def test_writing_resumes_after_a_read_only_block_even_on_error():
    raw = _frame()
    with pytest.raises(RuntimeError), pool_cache.read_only():
        raise RuntimeError
    pool_cache.cached("base", raw, {}, lambda: raw)
    assert len(_stored()) == 1


def test_read_only_compact_mode_returns_what_a_stored_pool_would_give(monkeypatch):
    """Mode float32 : la valeur rendue est arrondie, que le pool soit écrit ou non (sinon le résultat dépendrait de l'état du cache)."""
    monkeypatch.setenv("PATRICK_FEATURE_CACHE_FLOAT32", "1")
    raw, pool = _frame(), _frame() * 7
    with pool_cache.read_only():
        unsaved = pool_cache.cached("base", raw, {}, lambda: pool)
    assert _stored() == []
    pool_cache.cached("base", raw, {}, lambda: pool)
    reread = pool_cache.cached("base", raw, {}, lambda: pytest.fail("déjà en cache"))
    pd.testing.assert_frame_equal(unsaved, reread, check_exact=True)
    assert not unsaved.equals(pool)                                       # l'arrondi a bien eu lieu
