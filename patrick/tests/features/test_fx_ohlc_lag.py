"""Règle des séances 3 (ADR 0007, complément du 27/12/2026) : les volatilités haut/bas d'une cible `=X` sont retardées d'une barre.

La clôture de la barre `=X` datée d est le cours du début de la journée d ; son plus haut et son plus bas couvrent toute cette journée, donc le
mouvement que prédit la ligne d. Un run enregistré sous la règle 1 ou 2 garde ses variables, son empreinte et sa clé de cache."""
from __future__ import annotations

import re

import numpy as np
import pandas as pd
import pytest

from patrick.config.schema import RunConfig
from patrick.pipeline import engine, identity

DAYS = pd.bdate_range("2022-01-03", periods=300)
AT = 200
OHLC_VOL = re.compile(r"_(?:pk|gk|rs|yz)_\d+d$")


def _config(target: str, rule: int, families=("technical",)) -> RunConfig:
    return RunConfig.model_validate({
        "name": "t", "universe": {"yf_tickers": [target], "fred_series": {}, "start_date": "2022-01-01"},
        "objective": {"target_symbol": target, "horizons": [1], "session_rule": rule},
        "features": {"families": list(families)}, "output": {"dir": "out"}})


@pytest.fixture()
def bars() -> pd.DataFrame:
    rng = np.random.default_rng(1)
    close = pd.Series(np.exp(np.cumsum(rng.normal(0, 0.006, len(DAYS)))), index=DAYS)
    opening = close * np.exp(rng.normal(0, 0.001, len(DAYS)))
    return pd.DataFrame({"Open": opening, "High": np.maximum(opening, close) * 1.004, "Low": np.minimum(opening, close) * 0.996, "Close": close})


def _vols(monkeypatch, bars: pd.DataFrame, target: str, rule: int, families=("technical",)) -> pd.DataFrame:
    monkeypatch.setattr(engine, "download_ohlc", lambda *a, **k: bars)
    col = engine.clean_symbol(target)
    pool = engine._build_base_feature_pool(pd.DataFrame({col: bars["Close"]}), _config(target, rule, families), col)
    return pool[[c for c in pool.columns if OHLC_VOL.search(c) or "_mx_" in c]]


def _wider(bars: pd.DataFrame) -> pd.DataFrame:
    """La même série, avec un plus haut et un plus bas du jour `AT` bien plus écartés."""
    out = bars.copy()
    out.iloc[AT, out.columns.get_loc("High")] *= 1.05
    out.iloc[AT, out.columns.get_loc("Low")] *= 0.95
    return out


def test_the_value_of_a_day_ignores_the_high_and_low_of_that_day(monkeypatch, bars):
    before, after = (_vols(monkeypatch, b, "EURUSD=X", 3) for b in (bars, _wider(bars)))
    assert before.shape[1] == 8 and before.iloc[AT].notna().all()
    pd.testing.assert_frame_equal(before.iloc[:AT + 1], after.iloc[:AT + 1])
    assert (before.iloc[AT + 1] != after.iloc[AT + 1]).all()                       # connue le lendemain


def test_the_check_catches_the_leak_of_rule_two(monkeypatch, bars):
    before, after = (_vols(monkeypatch, b, "EURUSD=X", 2) for b in (bars, _wider(bars)))
    assert (before.iloc[AT] != after.iloc[AT]).all()


def test_rule_three_is_rule_two_one_bar_later(monkeypatch, bars):
    two, three = (_vols(monkeypatch, bars, "EURUSD=X", rule) for rule in (2, 3))
    pd.testing.assert_frame_equal(three, two.shift(1))


def test_the_same_bars_shift_nothing_for_another_target(monkeypatch, bars):
    two, three = (_vols(monkeypatch, bars, "GC=F", rule) for rule in (2, 3))
    pd.testing.assert_frame_equal(three, two)


def test_the_overnight_family_never_reads_the_high_or_the_low(monkeypatch, bars):
    """Ouverture et clôture d'une barre `=X` sont des cours du début de la journée : la famille n'a pas de retard à prendre."""
    before, after = (_vols(monkeypatch, b, "EURUSD=X", 3, ("overnight",)) for b in (bars, _wider(bars)))
    assert before.shape[1] > 0
    pd.testing.assert_frame_equal(before, after)


# Relevées sur `main` (e3a89507) avant la règle 3 : (empreinte, clé de réserve) d'un run de change déjà enregistré. Corriger le code, jamais le littéral.
RECORDED = {1: ("6743ce67f6f5a212", "185878134660b659"), 2: ("39a8d30a97a8f29d", "185878134660b659")}


def _pool_key(config: RunConfig) -> str:
    import hashlib
    import json
    return hashlib.sha256(json.dumps(identity._features_payload(config), sort_keys=True, default=str).encode()).hexdigest()[:16]


@pytest.mark.parametrize("rule", list(RECORDED))
def test_a_recorded_fx_run_keeps_its_hash_and_its_pool_key(rule):
    config = _config("EURUSD=X", rule)
    assert (identity._config_hash(config), _pool_key(config)) == RECORDED[rule]


def test_a_new_fx_run_has_its_own_hash_and_pool_key_and_no_other_target_moves():
    two, three = _config("EURUSD=X", 2), _config("EURUSD=X", 3)
    assert identity._config_hash(three) != identity._config_hash(two) and _pool_key(three) != _pool_key(two)
    assert _pool_key(_config("EURUSD=X", 3, ("overnight",))) == _pool_key(_config("EURUSD=X", 2, ("overnight",)))
    for target in ("^GSPC", "GC=F", "BTC-USD"):
        assert identity._config_hash(_config(target, 3)) == identity._config_hash(_config(target, 2))
        assert _pool_key(_config(target, 3)) == _pool_key(_config(target, 2))
