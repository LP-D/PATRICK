"""L'OHLC de la cible suit l'ingestion forcée. Avant (22/12/2026), `download_ohlc` ignorait `request_fresh` et servait jusqu'à 7 jours une
copie arrêtée plusieurs séances plus tôt : `engine` la prolongeait par report, et les volatilités gk/yz/pk/rs du jour, entrées des modèles,
étaient fausses alors que le cours de la cible, lui, était à jour."""
from __future__ import annotations

import json
from datetime import timedelta

import numpy as np
import pandas as pd
import pytest

from patrick.config.schema import ObjectiveConfig, RunConfig, UniverseConfig
from patrick.core.clock import utc_now
from patrick.data import ingest as ingest_module
from patrick.data.sources import fred_source, yfinance_source
from patrick.data.store import DataStore
from patrick.features import technical
from patrick.pipeline import engine
from patrick.storage.cache_manager import LocalCache

START = "2000-01-03"


class Provider:
    """Yahoo simulé : `days` séances disponibles, panne par exception (`raise`) ou par cadre vide (`empty`, ce que rend yfinance)."""

    def __init__(self, days: int = 800):
        self.days, self.down, self.calls = days, None, []

    def bars(self, symbol: str) -> pd.DataFrame:
        rng = np.random.default_rng(sum(map(ord, symbol)))
        close = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, 1000)))
        open_ = close * np.exp(rng.normal(0, 0.004, 1000))
        spread = np.abs(rng.normal(0, 0.008, 1000))
        frame = pd.DataFrame({"Open": open_, "High": np.maximum(open_, close) * (1 + spread),
                              "Low": np.minimum(open_, close) * (1 - spread), "Close": close},
                             index=pd.bdate_range(START, periods=1000))
        return frame.iloc[:self.days]

    def download(self, tickers, start=None, auto_adjust=True, progress=False):
        self.calls.append(tickers)
        if self.down == "raise":
            raise RuntimeError("fournisseur en panne")
        symbols = tickers if isinstance(tickers, list) else [tickers]
        frame = pd.concat({s: self.bars(s) for s in symbols}, axis=1).swaplevel(axis=1)
        return frame.iloc[:0] if self.down == "empty" else frame


@pytest.fixture
def provider(monkeypatch) -> Provider:
    fake = Provider()
    monkeypatch.setattr(yfinance_source.yf, "download", fake.download)
    monkeypatch.delenv(fred_source.FRED_API_KEY_ENV, raising=False)
    yfinance_source._download_one_cached.cache_clear()
    yield fake
    yfinance_source._download_one_cached.cache_clear()


def _forced_ingestion_then_ohlc(symbol: str) -> pd.DataFrame:
    """L'ordre de la production : `ingest(force=True)` demande une cible fraîche, télécharge la cible, et le pool lit l'OHLC ensuite."""
    yfinance_source.request_fresh(symbol, START)
    yfinance_source.download_target(symbol, START)
    return yfinance_source.download_ohlc(symbol, START)


def test_a_forced_ingestion_refreshes_the_ohlc_once(provider):
    assert len(yfinance_source.download_ohlc("^FRESH", START)) == 800
    provider.days = 803                                                              # trois séances plus tard
    assert len(yfinance_source.download_ohlc("^FRESH", START)) == 800                # rien de demandé : la copie en cache, comme avant

    fresh = _forced_ingestion_then_ohlc("^FRESH")

    assert fresh.index[-1] == provider.bars("^FRESH").index[-1]
    n_calls = len(provider.calls)
    assert len(yfinance_source.download_ohlc("^FRESH", START)) == 803                # demande consommée : le disque a été réécrit
    assert len(provider.calls) == n_calls


@pytest.mark.parametrize("failure", ["raise", "empty"])
def test_an_outage_serves_the_cached_ohlc_and_leaves_it_untouched(provider, failure):
    before = yfinance_source.download_ohlc("^DOWN", START)
    key = f"ohlc_IDX_DOWN_{START}"
    meta = LocalCache().read_meta(key)
    provider.days, provider.down = 803, failure

    yfinance_source.request_fresh("^DOWN", START)
    served = yfinance_source.download_ohlc("^DOWN", START)

    assert len(provider.calls) == 2                                                  # le fournisseur a bien été interrogé
    pd.testing.assert_frame_equal(served, before, check_freq=False)
    assert LocalCache().read_meta(key) == meta                                       # date de la copie inchangée : elle expirera à l'heure
    pd.testing.assert_frame_equal(LocalCache().load_dataframe(key), before, check_freq=False)


def test_a_long_process_does_not_store_its_old_ohlc_again_once_the_copy_has_expired(provider):
    """`serve` et le worker vivent des jours. Un cache de processus sans expiration rendait l'ancien cadre à l'expiration de la copie sur
    disque, réenregistré avec une date neuve : l'OHLC ne se mettait plus jamais à jour."""
    yfinance_source.download_ohlc("^LONG", START)
    provider.days = 806
    path = LocalCache()._meta_path(f"ohlc_IDX_LONG_{START}")
    path.write_text(json.dumps({**json.loads(path.read_text()), "updated_at": (utc_now() - timedelta(days=8)).isoformat()}))

    assert len(yfinance_source.download_ohlc("^LONG", START)) == 806


def test_the_live_pool_reads_the_ohlc_of_the_day_after_a_forced_ingestion(provider, tmp_path):
    """De bout en bout : l'ingestion forcée de `predict_live`, puis le pool. Les vols OHLC de la dernière barre sont celles du vrai OHLC."""
    objective = {"target_symbol": "^LIVE", "target_source": "yfinance", "horizons": [1], "disable_session_lag": True}
    universe = {"yf_tickers": ["PEER"], "fred_series": {}, "start_date": START}
    config = RunConfig.model_validate({"objective": objective, "universe": universe, "features": {"families": ["technical"]}})
    store = DataStore(root=str(tmp_path / "store"))

    def live_pool() -> pd.DataFrame:
        raw = ingest_module.ingest(ObjectiveConfig(**objective), UniverseConfig(**universe), store=store, force=True)
        return engine.build_base_feature_pool(raw, config, "IDX_LIVE")

    live_pool()                                                                      # la passe d'il y a cinq séances
    provider.days = 805
    pool = live_pool()

    expected = technical.ohlc_vol_features(provider.bars("^LIVE"), prefix="IDX_LIVE")
    columns = [f"IDX_LIVE_{estimator}_10d" for estimator in ("pk", "gk", "rs", "yz")]
    assert pool.index[-1] == expected.index[-1]
    np.testing.assert_allclose(pool[columns].iloc[-1].to_numpy(), expected[columns].iloc[-1].to_numpy(), rtol=1e-12)
