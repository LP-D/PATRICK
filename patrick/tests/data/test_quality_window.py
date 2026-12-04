"""ADR 0035 : fenêtre récente des portes de qualité (`DataQualityConfig.window_years`).

Mesurées sur tout l'historique depuis 2000, la couverture et les trous de cotation écartaient du pool de variables toute série
commencée après ~2004 (BTC, ETH, GLD, HYG...) et toute série avec un vieux trou (USD/JPY en 2008). Avec la fenêtre, elles se
mesurent sur les `window_years` dernières années ; les rendements aberrants restent cherchés sur tout l'historique.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.config import defaults as D
from patrick.config.schema import (
    DataQualityConfig,
    ObjectiveConfig,
    RunConfig,
    UniverseConfig,
)
from patrick.data import ingest as ingest_module
from patrick.data.sources import fred_source, yfinance_source
from patrick.data.store import DataStore

IDX = pd.bdate_range("2000-01-03", "2026-11-30")


def _walk(seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return 100 * np.exp(np.cumsum(rng.normal(0, 0.01, len(IDX))))


def _closes() -> dict[str, np.ndarray]:
    late = _walk(2)
    late[IDX < pd.Timestamp("2016-01-04")] = np.nan                       # commence en 2016 (comme une crypto, un ETF récent)
    gap = _walk(3)
    gap[(IDX >= pd.Timestamp("2003-03-03")) & (IDX < pd.Timestamp("2003-03-25"))] = np.nan   # 16 séances sans cotation en 2003
    spike = _walk(4)
    spike[IDX == pd.Timestamp("2003-06-02")] *= 100                     # rendement aberrant en 2003
    return {"QWTARGET": _walk(1), "QWOLD": _walk(5), "QWLATE": late, "QWGAP": gap, "QWSPIKE": spike}


def _fake_download(tickers, start=None, auto_adjust=True, progress=False):
    closes = _closes()
    syms = tickers if isinstance(tickers, list) else [tickers]
    cols = {(field, s): closes[s] for field in ("Open", "High", "Low", "Close") for s in syms}
    df = pd.DataFrame(cols, index=IDX)
    df.columns = pd.MultiIndex.from_tuples(df.columns)
    if not isinstance(tickers, list):
        df.columns = [c[0] for c in df.columns]
    return df


def _ingest(tmp_path, monkeypatch, window_years):
    monkeypatch.setattr(yfinance_source.yf, "download", _fake_download)
    monkeypatch.delenv(fred_source.FRED_API_KEY_ENV, raising=False)
    objective = ObjectiveConfig(target_symbol="QWTARGET", target_source="yfinance", disable_session_lag=True)
    universe = UniverseConfig(yf_tickers=["QWOLD", "QWLATE", "QWGAP", "QWSPIKE"], start_date="2000-01-01")
    dq = DataQualityConfig(window_years=window_years)
    return ingest_module.ingest(objective, universe, store=DataStore(root=str(tmp_path / "store")), force=True, data_quality=dq)


def test_without_window_a_late_series_and_an_old_gap_are_excluded(tmp_path, monkeypatch):
    df = _ingest(tmp_path, monkeypatch, None)
    reasons = {i["series"]: i["reason"] for i in df.attrs["quality_issues"]}
    assert "QWOLD" in df.columns
    assert reasons["QWLATE"] == "couverture_insuffisante" and "QWLATE" not in df.columns
    assert reasons["QWGAP"] == "trou_de_cotation" and "QWGAP" not in df.columns
    assert reasons["QWSPIKE"] == "rendement_aberrant"


def test_with_a_ten_year_window_they_are_kept_and_an_aberrant_return_still_is_not(tmp_path, monkeypatch):
    df = _ingest(tmp_path, monkeypatch, 10)
    reasons = {i["series"]: i["reason"] for i in df.attrs["quality_issues"]}
    assert {"QWOLD", "QWLATE", "QWGAP"} <= set(df.columns)
    assert reasons == {"QWSPIKE": "rendement_aberrant"}
    # avant son début, la série est absente (jamais inventée) ; aucune ligne de la cible n'est retirée
    assert df.loc[:"2015-12-31", "QWLATE"].isna().all() and df["QWLATE"].iloc[-1] == pytest.approx(_closes()["QWLATE"][-1])
    assert df.index.min() == IDX[0]


def test_coverage_is_measured_on_business_days_of_the_window_only():
    s = pd.Series(np.where(IDX >= pd.Timestamp("2016-01-04"), 1.0, np.nan), index=IDX)
    assert yfinance_source._business_day_coverage(s) < 0.5
    assert yfinance_source._business_day_coverage(s, pd.Timestamp("2016-11-30")) == 1.0
    assert yfinance_source._business_day_coverage(s, pd.Timestamp("2030-01-01")) == 0.0          # fenêtre vide : 0, jamais gardée
    frame = s.to_frame("A").assign(B=1.0)
    assert yfinance_source._business_day_coverage(frame, pd.Timestamp("2016-11-30")).to_dict() == {"A": 1.0, "B": 1.0}


def test_a_snapshot_built_under_another_window_is_never_served():
    assert ingest_module.quality_window_tag(DataQualityConfig()) == ""             # snapshots d'avant le champ : inchangés
    assert ingest_module.quality_window_tag(DataQualityConfig(window_years=10)) == ":qw10"
    end = pd.Timestamp("2026-11-30")
    assert ingest_module.quality_window_start(DataQualityConfig(), end) is None
    assert ingest_module.quality_window_start(DataQualityConfig(window_years=10), end) == pd.Timestamp("2016-11-30")


def test_the_config_hash_of_a_run_before_the_field_does_not_move():
    from patrick.pipeline.engine import _config_hash

    def cfg(window):
        return RunConfig.model_validate({"name": "x", "objective": {"target_symbol": "^GSPC", "horizons": [1]},
                                         "universe": {"yf_tickers": ["^VIX"]}, "data_quality": {"window_years": window},
                                         "output": {"dir": "runs/x"}})

    legacy = RunConfig.model_validate({"name": "x", "objective": {"target_symbol": "^GSPC", "horizons": [1]},
                                       "universe": {"yf_tickers": ["^VIX"]}, "output": {"dir": "runs/x"}})
    assert _config_hash(cfg(None)) == _config_hash(legacy)
    assert _config_hash(cfg(10)) != _config_hash(legacy)


def test_every_new_run_of_the_form_uses_the_window():
    from patrick.webapp import forms

    assert forms.default_config_dict()["data_quality"]["window_years"] == D.DEFAULT_QUALITY_WINDOW_YEARS
    assert forms.default_config_dict("dl")["data_quality"]["window_years"] == D.DEFAULT_QUALITY_WINDOW_YEARS
