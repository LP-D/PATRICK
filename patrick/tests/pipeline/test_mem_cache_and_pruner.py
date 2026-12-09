"""Paquet 13 des 200 idées (2026-12-09) : caches bornés en octets d'un run (A3/A30) et choix de l'élagueur Optuna (A37)."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import optuna
import pandas as pd
import pytest
from pydantic import ValidationError

from patrick.config.schema import RunConfig
from patrick.pipeline import mem_cache
from patrick.tuning.optuna_runner import make_pruner


def test_nbytes_counts_arrays_frames_and_dataclass_fields():
    arr = np.zeros(1000)
    frame = pd.DataFrame({"a": np.zeros(500), "b": np.zeros(500)})

    @dataclass
    class Fold:
        X: np.ndarray
        y: pd.Series
        meta: dict

    assert mem_cache.nbytes(arr) == 8000
    assert mem_cache.nbytes(frame) >= 8000
    fold = Fold(arr, pd.Series(np.zeros(100)), {"k": np.zeros(10)})
    assert mem_cache.nbytes(fold) >= 8000 + 800 + 80


def test_the_lru_evicts_the_least_recently_read_entry_once_over_budget():
    cache = mem_cache.ByteLRU(30, sizeof=lambda v: v)
    cache.put("a", 10)
    cache.put("b", 10)
    cache.put("c", 10)
    assert cache.get("a") == 10                                 # « a » redevient le plus récent
    cache.put("d", 10)                                          # 40 > 30 : « b » sort
    assert "b" not in cache and all(k in cache for k in ("a", "c", "d"))
    assert cache.stats()["evictions"] == 1 and cache.bytes == 30
    cache.put("huge", 31)                                       # plus gros que le plafond : pas gardé, rien d'autre ne sort
    assert "huge" not in cache and len(cache) == 3


def test_get_or_compute_computes_once_and_counts_hits():
    cache = mem_cache.ByteLRU(10**6)
    calls = []

    def compute():
        calls.append(1)
        return np.ones(10)

    first = cache.get_or_compute("k", compute)
    again = cache.get_or_compute("k", compute)
    assert again is first and len(calls) == 1
    assert cache.stats()["hits"] == 1 and cache.stats()["misses"] == 1


def test_the_run_budget_follows_free_memory_within_bounds_and_the_environment(monkeypatch):
    monkeypatch.delenv(mem_cache.ENV_MB, raising=False)
    assert mem_cache.run_budget_bytes(available_bytes=1024**3) == mem_cache.MIN_BYTES          # 15 % de 1 Go < plancher
    assert mem_cache.run_budget_bytes(available_bytes=64 * 1024**3) == mem_cache.MAX_BYTES     # plafonné
    assert mem_cache.MIN_BYTES < mem_cache.run_budget_bytes(available_bytes=8 * 1024**3) < mem_cache.MAX_BYTES
    monkeypatch.setenv(mem_cache.ENV_MB, "0")
    assert mem_cache.run_budget_bytes(available_bytes=64 * 1024**3) == 0                       # 0 : caches coupés
    monkeypatch.setenv(mem_cache.ENV_MB, "n'importe quoi")
    assert mem_cache.run_budget_bytes(available_bytes=64 * 1024**3) == mem_cache.MAX_BYTES


def test_make_pruner_knows_median_and_hyperband_only():
    assert isinstance(make_pruner("median", 5), optuna.pruners.MedianPruner)
    assert isinstance(make_pruner("hyperband", 5), optuna.pruners.HyperbandPruner)
    with pytest.raises(ValueError):
        make_pruner("sha", 5)


def _cfg(**tuning):
    return RunConfig.model_validate({"name": "x", "objective": {"target_symbol": "^GSPC", "horizons": [1]},
                                     "universe": {"yf_tickers": ["^VIX"]}, "tuning": tuning, "output": {"dir": "runs/x"}})


def test_the_pruner_is_validated_and_the_default_keeps_the_old_config_hash():
    from patrick.pipeline.engine import _config_hash

    with pytest.raises(ValidationError):
        _cfg(pruner="inconnu")
    assert _config_hash(_cfg(pruner="median")) == _config_hash(_cfg())                         # runs existants : même hachage
    assert _config_hash(_cfg(pruner="hyperband")) != _config_hash(_cfg())
