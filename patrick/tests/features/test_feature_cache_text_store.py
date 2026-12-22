"""L'état du magasin de nouvelles n'entre dans la clé du cache de variables que pour un run à variables texte (A4).

Régression du 04/12/2026 (a582195a) : en ajoutant les drapeaux de l'ADR 0035, le `else:` qui gardait `text_store` dans
`identity._features_payload` a disparu. Chaque collecte de nouvelles (toutes les quatre heures) changeait alors la clé de TOUS les pools,
et un pool déjà calculé était refait. Le magasin est ici un vrai magasin (base isolée du test), pas une empreinte simulée."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.config.schema import RunConfig
from patrick.features import pool_cache, text_features
from patrick.pipeline import engine
from patrick.pipeline.identity import _features_payload
from patrick.text import service, store
from patrick.tracking import db as trackdb


@pytest.fixture(autouse=True)
def _isolated_stores(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "patrick.db"))
    monkeypatch.setenv("PATRICK_FEATURE_CACHE_ROOT", str(tmp_path / "feature_cache"))


def _config(**features) -> RunConfig:
    return RunConfig.model_validate({
        "objective": {"target_symbol": "^T", "horizons": [5]},
        "features": {"families": ["technical", "spike", "vol_models"], "vol_models": ["kalman_mm"], **features},
    })


def _raw(n=300) -> pd.DataFrame:
    rng = np.random.default_rng(0)
    return pd.DataFrame({"IDX_T": 100 + np.cumsum(rng.normal(0, 1, n)), "SPX_LIKE": 3000 + np.cumsum(rng.normal(0, 5, n))},
                        index=pd.bdate_range("2015-01-01", periods=n))


def _collect(tag: str) -> None:
    """Une collecte : une nouvelle de plus dans le magasin, avec sa note."""
    when = pd.Timestamp("2026-12-20 14:00", tz="UTC")
    conn = trackdb.connect()
    try:
        store.add_items(conn, [store.NewsItem("press", "news", tag, when, f"Update {tag}", first_seen_at=when)])
        item_id = conn.execute("SELECT MAX(item_id) FROM news_item").fetchone()[0]
        store.save_scores(conn, service.LEXICON, service.lexicon_version(), {item_id: (0.5, None)})
    finally:
        conn.close()


def test_a_news_collection_leaves_the_key_of_a_run_without_text_unchanged():
    raw, config = _raw(), _config()
    _collect("a")
    payload, stamp = _features_payload(config), text_features.store_fingerprint()
    keys = [pool_cache.cache_key(stage, raw, payload) for stage in ("base", "parametric")]
    _collect("b")
    assert text_features.store_fingerprint() != stamp                                # la collecte a bien changé le magasin
    assert _features_payload(config) == payload
    assert [pool_cache.cache_key(stage, raw, _features_payload(config)) for stage in ("base", "parametric")] == keys
    assert "text_store" not in payload


def test_a_news_collection_changes_the_key_of_a_run_with_text():
    raw, config = _raw(), _config(enable_text_features=True)
    _collect("a")
    before = pool_cache.cache_key("base", raw, _features_payload(config))
    assert _features_payload(config)["text_store"] == text_features.store_fingerprint()
    _collect("b")
    assert pool_cache.cache_key("base", raw, _features_payload(config)) != before


def test_the_key_of_a_run_without_text_does_not_read_the_news_store(monkeypatch):
    def refuse():
        raise AssertionError("le magasin de nouvelles n'a pas à être lu pour un run sans variables texte")

    monkeypatch.setattr(text_features, "store_fingerprint", refuse)
    _features_payload(_config())


def test_pools_of_a_run_without_text_are_read_back_after_a_news_collection(monkeypatch):
    monkeypatch.setattr(engine, "download_ohlc", lambda *a, **k: None)
    raw, config = _raw(), _config()

    def build():
        return (engine.build_base_feature_pool(raw, config, "IDX_T"), engine.build_parametric_pool(raw, config, fit_end_idx=200))

    _collect("a")
    pool_cache.take_stats()
    first = build()
    assert {stage: (s["hits"], s["misses"]) for stage, s in pool_cache.take_stats().items()} == {"base": (0, 1), "parametric": (0, 1)}
    _collect("b")
    second = build()
    assert {stage: (s["hits"], s["misses"]) for stage, s in pool_cache.take_stats().items()} == {"base": (1, 0), "parametric": (1, 0)}
    for a, b in zip(first, second, strict=True):
        pd.testing.assert_frame_equal(a, b)
