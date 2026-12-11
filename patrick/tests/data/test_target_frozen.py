"""Porte « cours figés » sur la cible d'un nouveau run (suite de l'ADR 0035).

La porte des variables (`quality.check_frozen_prices_adaptive`) ne contrôlait pas la cible : STLAP.PA (1 600 clôtures identiques de 2014
à 2021), ALI=F (96 % de séances inchangées en 2018) et HRC=F ont été entraînées sur des cours largement figés et retirées à la main.
`quality.check_frozen_target` juge les mêmes gels sur ce qu'ils font aux labels : la cible est refusée si un gel la termine ou si les gels
cumulés dépassent 1 % de la fenêtre, jamais pour un accroc isolé (CNY=X, 10 clôtures identiques en mai-juin 2025, cible conservée).
Faux Yahoo, aucun réseau ; « aujourd'hui » est figé au 2026-12-04.
"""
from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from patrick.config.defaults import CURRENT_INGEST_VERSION
from patrick.config.schema import (
    DataQualityConfig,
    ObjectiveConfig,
    RunConfig,
    UniverseConfig,
)
from patrick.data import freshness, quality
from patrick.data import ingest as ingest_module
from patrick.data.quality import FrozenTargetError
from patrick.data.sources import fred_source, yfinance_source
from patrick.data.store import DataStore
from patrick.pipeline import engine as engine_module
from patrick.storage.cache_manager import LocalCache
from patrick.tracking import data_health

TODAY = date(2026, 12, 4)
IDX = pd.bdate_range("2000-01-03", "2026-11-30")
N10 = 2520                                                                 # 10 ans de séances
ATTR = ingest_module.TARGET_FROZEN_ATTR
DQ10 = DataQualityConfig(window_years=10, ingest_version=CURRENT_INGEST_VERSION)   # celle d'un run neuf


def _clean(seed: int, n: int) -> np.ndarray:
    """Cours propre arrondi au centime (cf. la mesure qui a fixé DEFAULT_MAX_FROZEN_RUN)."""
    rng = np.random.default_rng(seed)
    t = rng.standard_t(df=5, size=n) / np.sqrt(5 / 3) * 0.015
    return np.round(100 * np.cumprod(1 + t), 2)


def _freeze(vals: np.ndarray, at: int, k: int) -> np.ndarray:
    out = vals.copy()
    out[at:at + k] = out[at]
    return out


def _series(vals: np.ndarray, name: str = "S") -> pd.Series:
    return pd.Series(vals, index=pd.bdate_range("2016-12-01", periods=len(vals)), name=name)


# --------------------------------------------------------------------------- la règle


def test_clean_targets_pass():
    assert [s for s in range(60) if quality.check_frozen_target(_series(_clean(3000 + s, N10))) is not None] == []


def test_a_single_long_glitch_keeps_the_target_but_excludes_the_feature():
    s = _series(_freeze(_clean(1, N10), 2000, 10))                         # CNY=X : 10 clôtures identiques, 0,4 % de la fenêtre
    assert quality.check_frozen_prices_adaptive(s) is not None
    assert quality.check_frozen_target(s) is None


def test_a_target_ending_on_a_freeze_is_refused():
    vals = _clean(2, N10)
    vals[-5:] = vals[-6]                                                   # 6 dernières clôtures identiques : cotation arrêtée, encore publiée
    issue = quality.check_frozen_target(_series(vals))
    assert issue is not None and issue.reason == "prix_figes" and "ends on 6" in issue.detail


def test_a_long_frozen_stretch_is_refused():
    issue = quality.check_frozen_target(_series(_freeze(_clean(3, N10), 0, 1600)))   # STLAP.PA : 1 600 clôtures avant Stellantis
    assert issue is not None and "1600 frozen closes in total" in issue.detail


def test_accumulated_long_glitches_are_refused():
    vals = _clean(4, N10)
    for at in (300, 900, 1500):                                            # 3 × 12 = 36 clôtures figées > 1 % de 2 520
        vals = _freeze(vals, at, 12)
    issue = quality.check_frozen_target(_series(vals))
    assert issue is not None and "36 frozen closes in total" in issue.detail


def test_accumulated_short_improbable_glitches_are_refused():
    vals = _clean(5, N10)
    for at in range(100, 2500, 300):                                       # 8 accrocs de 5 séances = 40 > 1 % de 2 520
        vals = _freeze(vals, at, 5)
    assert quality.check_frozen_target(_series(vals)) is not None


def test_it_only_refuses_what_the_feature_gate_already_excludes():
    rng = np.random.default_rng(6)
    for seed in range(60):
        vals = _clean(200 + seed, N10)
        for _ in range(rng.integers(0, 8)):
            vals = _freeze(vals, int(rng.integers(0, N10 - 2)), int(rng.integers(2, 40)))
        s = _series(vals)
        if quality.check_frozen_target(s) is not None:
            assert quality.check_frozen_prices_adaptive(s) is not None


def test_the_error_names_the_target_the_window_and_is_classified_on_the_todo_page():
    error = FrozenTargetError("ALI=F", "450 frozen closes in total (17.9%, threshold 1%)", "2016-11-30")
    assert str(error).startswith("[QUALITÉ] Cible ALI=F aux cours figés depuis le 2016-11-30 (450 frozen closes")
    assert data_health.classify_error(str(error))[0] == "frozen_target"
    assert "sur tout l'historique" in str(FrozenTargetError("X", "d", None))


# --------------------------------------------------------------------------- ingestion et nouveau run (faux Yahoo)


def _closes() -> dict[str, pd.Series]:
    frozen = _clean(11, len(IDX))
    frozen[-N10 + 200:-N10 + 1400] = frozen[-N10 + 200]                    # 1 200 clôtures identiques dans la fenêtre de 10 ans
    old_glitch = _freeze(_clean(12, len(IDX)), 1000, 300)                  # gel ancien (2003), hors de la fenêtre
    return {"TZLIVE": pd.Series(_clean(10, len(IDX)), index=IDX), "TZFEAT": pd.Series(_clean(13, len(IDX)), index=IDX),
            "TZFROZ": pd.Series(frozen, index=IDX), "TZOLD": pd.Series(old_glitch, index=IDX)}


def _yahoo(monkeypatch) -> list:
    calls = []

    def fake_download(tickers, start=None, auto_adjust=True, progress=False):
        calls.append(tickers)
        closes = _closes()
        syms = tickers if isinstance(tickers, list) else [tickers]
        df = pd.DataFrame({(field, s): closes[s] for field in ("Open", "High", "Low", "Close") for s in syms}).dropna(how="all")
        df.columns = pd.MultiIndex.from_tuples(df.columns)
        if not isinstance(tickers, list):
            df.columns = [c[0] for c in df.columns]
        return df

    monkeypatch.setattr(yfinance_source.yf, "download", fake_download)
    return calls


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(freshness, "utc_today", lambda: TODAY)
    monkeypatch.delenv(fred_source.FRED_API_KEY_ENV, raising=False)
    monkeypatch.setenv("PATRICK_CACHE_ROOT", str(tmp_path / "cache"))     # cache local et séries Yahoo propres à chaque essai
    yfinance_source._download_one_cached.cache_clear()
    yield
    yfinance_source._download_one_cached.cache_clear()


def _objective(symbol: str, source: str = "yfinance") -> ObjectiveConfig:
    return ObjectiveConfig(target_symbol=symbol, target_source=source, disable_session_lag=True)


def _ingest(store: DataStore, symbol: str, force: bool = True, dq: DataQualityConfig = DQ10) -> pd.DataFrame:
    universe = UniverseConfig(yf_tickers=["TZFEAT"], start_date="2000-01-01")
    return ingest_module.ingest(_objective(symbol), universe, store=store, force=force, data_quality=dq)


def _config(tmp_path, symbol: str, **dq) -> RunConfig:
    return RunConfig.model_validate({
        "name": "tz_gate",
        "objective": {"target_symbol": symbol, "target_source": "yfinance", "horizons": [1], "disable_session_lag": True},
        "universe": {"yf_tickers": ["TZFEAT"], "fred_series": {}, "start_date": "2000-01-01"},
        "data_quality": {"window_years": 10, **dq},
        "output": {"dir": str(tmp_path / "runs"), "seed": 1},
    })


class _Registered(Exception):
    """Le run est arrivé à son enregistrement en base : la porte l'a laissé passer."""


def _stop_at_registration(monkeypatch) -> list:
    seen = []

    def spy(conn, config, raw, *args, **kwargs):
        seen.append(raw)
        raise _Registered

    monkeypatch.setattr(engine_module, "_register_runs", spy)
    return seen


def _run(tmp_path, store: DataStore, symbol: str, **dq):
    return engine_module.run_pipeline(_config(tmp_path, symbol, **dq), store=store, db_path=str(tmp_path / "p.db"))


def test_ingestion_notes_the_verdict_on_the_frame_and_on_the_snapshot(tmp_path, monkeypatch):
    _yahoo(monkeypatch)
    store = DataStore(root=str(tmp_path / "store"))
    raw = _ingest(store, "TZFROZ")
    assert "1200 frozen closes in total" in raw.attrs[ATTR]["issue"]["detail"]
    assert raw.attrs[ATTR]["window_start"] == "2016-11-30"
    assert store.latest_entry(_objective("TZFROZ").raw_cache_key())[ATTR] == raw.attrs[ATTR]
    assert _ingest(store, "TZLIVE").attrs[ATTR] == {"issue": None, "window_start": "2016-11-30"}


def test_a_new_run_on_a_frozen_target_is_refused_before_registration(tmp_path, monkeypatch):
    _yahoo(monkeypatch)
    _stop_at_registration(monkeypatch)
    with pytest.raises(FrozenTargetError, match=r"Cible TZFROZ aux cours figés depuis le 2016-11-30 \(1200 frozen closes"):
        _run(tmp_path, DataStore(root=str(tmp_path / "store")), "TZFROZ")


def test_a_healthy_target_and_a_freeze_older_than_the_window_pass(tmp_path, monkeypatch):
    _yahoo(monkeypatch)
    seen = _stop_at_registration(monkeypatch)
    store = DataStore(root=str(tmp_path / "store"))
    for symbol in ("TZLIVE", "TZOLD"):
        with pytest.raises(_Registered):
            _run(tmp_path, store, symbol)
    assert len(seen) == 2


def test_without_a_window_the_whole_history_is_judged(tmp_path, monkeypatch):
    _yahoo(monkeypatch)
    raw = _ingest(DataStore(root=str(tmp_path / "store")), "TZOLD", dq=DataQualityConfig())
    assert raw.attrs[ATTR]["window_start"] is None and raw.attrs[ATTR]["issue"] is not None


def test_the_cached_snapshot_carries_its_verdict_without_downloading_again(tmp_path, monkeypatch):
    store = DataStore(root=str(tmp_path / "store"))
    _yahoo(monkeypatch)
    _ingest(store, "TZFROZ")
    calls = _yahoo(monkeypatch)
    _stop_at_registration(monkeypatch)
    with pytest.raises(FrozenTargetError):
        _run(tmp_path, store, "TZFROZ")
    assert calls == []


def test_the_local_cache_path_carries_the_verdict_too(tmp_path, monkeypatch):
    store = DataStore(root=str(tmp_path / "store"))
    _yahoo(monkeypatch)
    _ingest(store, "TZFROZ")
    key = _objective("TZFROZ").raw_cache_key()
    other = DataStore(root=str(tmp_path / "other"))                         # magasin vide : seul le cache local répond
    other.record_series_observations({"TZFROZ": "2026-11-30"}, source="yfinance")
    raw = _ingest(other, "TZFROZ", force=False)
    assert LocalCache().read_meta(f"{key}_local")[ATTR]["issue"] is not None
    assert raw.attrs[ATTR]["issue"] is not None and other.latest_entry(key)[ATTR] == raw.attrs[ATTR]


def test_a_snapshot_built_before_the_check_is_downloaded_again_once(tmp_path, monkeypatch):
    store = DataStore(root=str(tmp_path / "store"))
    _yahoo(monkeypatch)
    _ingest(store, "TZFROZ")
    key = _objective("TZFROZ").raw_cache_key()
    idx = store._read_index()
    for entry in idx[key]["snapshots"]:
        entry.pop(ATTR, None)                                              # instantané d'avant le contrôle
    store._write_index(idx)
    LocalCache().save_dataframe(f"{key}_local", store.load(key), max_age_days=30,
                                extra_meta={"pit_version": store.latest_entry(key)["pit_version"]})
    calls = _yahoo(monkeypatch)
    _stop_at_registration(monkeypatch)
    with pytest.raises(FrozenTargetError):
        _run(tmp_path, store, "TZFROZ")
    assert calls                                                           # retéléchargée pour obtenir un verdict
    assert store.latest_entry(key)[ATTR]["issue"] is not None              # noté : la prochaine fois, plus de téléchargement


def test_a_synthetic_snapshot_without_a_recorded_quote_is_served_as_before(tmp_path, monkeypatch):
    import os

    store = DataStore(root=str(tmp_path / "store"))
    _yahoo(monkeypatch)
    _ingest(store, "TZLIVE")
    key = _objective("TZLIVE").raw_cache_key()
    idx = store._read_index()
    for entry in idx[key]["snapshots"]:
        entry.pop(ATTR, None)
    store._write_index(idx)
    os.remove(store._series_index_path())
    calls = _yahoo(monkeypatch)
    seen = _stop_at_registration(monkeypatch)
    with pytest.raises(_Registered):
        _run(tmp_path, store, "TZLIVE")
    assert calls == [] and ATTR not in seen[0].attrs


def test_disabled_quality_gates_do_not_refuse_the_target(tmp_path, monkeypatch):
    store = DataStore(root=str(tmp_path / "store"))
    _yahoo(monkeypatch)
    _ingest(store, "TZFROZ")                                               # verdict noté par un run aux portes actives
    seen = _stop_at_registration(monkeypatch)
    with pytest.raises(_Registered):
        _run(tmp_path, store, "TZFROZ", enabled=False)
    assert len(seen) == 1


def test_a_resumed_run_replays_its_snapshot_even_on_a_frozen_target(tmp_path, monkeypatch):
    store = DataStore(root=str(tmp_path / "store"))
    _yahoo(monkeypatch)
    _ingest(store, "TZFROZ")
    snapshot_id = store.latest_entry(_objective("TZFROZ").raw_cache_key())["snapshot_id"]
    seen = _stop_at_registration(monkeypatch)
    with pytest.raises(_Registered):
        engine_module.run_pipeline(_config(tmp_path, "TZFROZ"), store=store, db_path=str(tmp_path / "p.db"),
                                   snapshot_id=snapshot_id)
    assert len(seen) == 1


def test_fred_targets_get_no_verdict():
    s = pd.Series(np.full(100, 1.0), index=pd.bdate_range("2020-01-01", periods=100))
    assert ingest_module._target_frozen_verdict(s, _objective("NFCI", source="fred"), DQ10, s.index.max()) is None
    assert ingest_module._target_frozen_verdict(s, _objective("X"), DataQualityConfig(enabled=False), s.index.max()) is None
