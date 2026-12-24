"""Empreintes écrites en dur, relevées le 23/12/2026 AVANT les options du lot « variables et modèles ».

Les autres tests d'identité comparent deux configurations construites par le code d'aujourd'hui : un champ ajouté des deux côtés leur échappe.
Ici la valeur attendue est un littéral. Un échec veut dire qu'un run déjà enregistré ne se reconnaît plus lui-même (reprise, études Optuna,
points de reprise du scan, cache de variables de plus de 100 Go) : corriger le code, jamais le littéral."""
from __future__ import annotations

import hashlib
import json

import pytest

from patrick.config.schema import RunConfig
from patrick.pipeline import identity

BASE = {"name": "ident", "output": {"dir": "runs"}}
CONFIGS = {
    "ml": {"objective": {"target_symbol": "^GSPC"}},
    "valeur": {"objective": {"target_symbol": "^GSPC", "task": "value"}, "selection": {"criterion": "IC"}},
    "reseaux": {"objective": {"target_symbol": "^GSPC"}, "models": {"algos": ["MLP", "GRU"], "deep": {}}, "sampler": {"candidates": ["none"]}},
    "alpha": {"objective": {"target_symbol": "AAPL", "target_kind": "alpha", "benchmark": "^GSPC"}},
    "calibre": {"objective": {"target_symbol": "^GSPC"}, "models": {"calibration": True, "calibration_method": "temperature",
                                                                     "calibration_min_class_rows": 10, "stacking": True}},
    "action": {"objective": {"target_symbol": "AAPL"}, "features": {"enable_equity_context_features": True, "enable_calendar_features": True,
                                                                     "families": ["technical", "long_cycle"]}},
    "cpcv": {"objective": {"target_symbol": "BTC-USD"}, "validation": {"scheme": "cpcv", "method_version": 2, "metric_digits": None},
             "tuning": {"pruner": "hyperband"}, "universe": {"reduction_corr_threshold": 0.9}},
}
EXPECTED: dict[str, tuple[str, str, str]] = {
    "ml": ("816810051cc9d9ce", "9ce4335104550c8a", "8f6c580c9c69ba5e"),
    "valeur": ("198ce2e5fb8fc973", "6eb4b800893c63a2", "8f6c580c9c69ba5e"),
    "reseaux": ("c1347abd80fe348e", "4da7f74180668d0d", "8f6c580c9c69ba5e"),
    "alpha": ("4eff0becab438062", "927cc1461bd04224", "d4a1f4c345655a13"),
    "calibre": ("2734a75c7cf914ed", "efc32001d50bea48", "8f6c580c9c69ba5e"),
    "action": ("4147f6058b129f24", "971937db729dd685", "36458b681a694927"),
    "cpcv": ("d228e5f98b144998", "ae3d79d62f2232ca", "61fd558b4e2222a5"),
}


def identity_of(name: str) -> tuple[str, str, str]:
    config = RunConfig.model_validate({**BASE, **CONFIGS[name]})
    stored = hashlib.sha256(config.model_dump_json().encode()).hexdigest()[:16]
    pool = hashlib.sha256(json.dumps(identity._features_payload(config), sort_keys=True, default=str).encode()).hexdigest()[:16]
    return identity._config_hash(config), stored, pool


@pytest.mark.parametrize("name", list(CONFIGS))
def test_a_stored_run_keeps_its_hash_its_json_and_its_pool_key(name):
    assert identity_of(name) == EXPECTED[name]
