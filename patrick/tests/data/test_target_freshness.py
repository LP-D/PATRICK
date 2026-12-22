"""Porte de fraîcheur de la cible (suite de l'ADR 0035).

MTF=F, que Yahoo ne cote plus depuis le 2025-12-26, a été entraînée le 2026-10-29 et a produit 6 champions : les portes de qualité se
mesuraient contre la dernière date de la cible elle-même, et le tableau rendu par `ingest()`, joint à l'univers puis reporté, finissait au
dernier jour de l'univers. Désormais `ingest()` note la vraie dernière cotation de la cible (`df.attrs["target_last_obs"]`) ; un nouveau run
la refuse au-delà de `DataQualityConfig.max_gap_bdays` jours ouvrés, une reprise rejoue son instantané tel quel. Faux Yahoo, aucun réseau ;
« aujourd'hui » est figé au 2026-12-04.
"""
from __future__ import annotations

import json
import os
from datetime import UTC, date, datetime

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
from patrick.data import freshness
from patrick.data import ingest as ingest_module
from patrick.data import store as store_module
from patrick.data.freshness import StaleTargetError
from patrick.data.sources import fred_source, yfinance_source
from patrick.data.store import DataStore
from patrick.pipeline import engine as engine_module
from patrick.tracking import data_health

TODAY = date(2026, 12, 4)
IDX = pd.bdate_range("2000-01-03", "2026-11-30")
DEAD_END = pd.Timestamp("2025-12-26")
ATTR = ingest_module.TARGET_LAST_OBS_ATTR


def _walk(seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return 100 * np.exp(np.cumsum(rng.normal(0, 0.01, len(IDX))))


def _closes(cut: str | None) -> dict[str, pd.Series]:
    closes = {"TFLIVE": pd.Series(_walk(1), index=IDX), "TFFEAT": pd.Series(_walk(2), index=IDX),
              "TFDEAD": pd.Series(_walk(3), index=IDX).where(IDX <= DEAD_END)}
    if cut is not None:                                                    # Yahoo tel qu'il était à la date `cut`
        closes = {k: v.where(IDX <= pd.Timestamp(cut)) for k, v in closes.items()}
    return closes


def _yahoo(monkeypatch, cut: str | None = None) -> list:
    calls = []

    def fake_download(tickers, start=None, auto_adjust=True, progress=False):
        calls.append(tickers)
        closes = _closes(cut)
        syms = tickers if isinstance(tickers, list) else [tickers]
        df = pd.DataFrame({(field, s): closes[s] for field in ("Open", "High", "Low", "Close") for s in syms}).dropna(how="all")
        df.columns = pd.MultiIndex.from_tuples(df.columns)
        if not isinstance(tickers, list):
            df.columns = [c[0] for c in df.columns]
        return df

    monkeypatch.setattr(yfinance_source.yf, "download", fake_download)
    return calls


@pytest.fixture(autouse=True)
def _frozen_today(monkeypatch):
    monkeypatch.setattr(freshness, "utc_today", lambda: TODAY)
    monkeypatch.delenv(fred_source.FRED_API_KEY_ENV, raising=False)
    yield


def _objective(symbol: str, source: str = "yfinance") -> ObjectiveConfig:
    return ObjectiveConfig(target_symbol=symbol, target_source=source, disable_session_lag=True)


def _universe() -> UniverseConfig:
    return UniverseConfig(yf_tickers=["TFFEAT"], start_date="2000-01-01")


def _ingest(store: DataStore, symbol: str, force: bool = True) -> pd.DataFrame:
    return ingest_module.ingest(_objective(symbol), _universe(), store=store, force=force, data_quality=DataQualityConfig(ingest_version=CURRENT_INGEST_VERSION))


def _config(tmp_path, symbol: str) -> RunConfig:
    return RunConfig.model_validate({
        "name": "tf_gate",
        "objective": {"target_symbol": symbol, "target_source": "yfinance", "horizons": [1], "disable_session_lag": True},
        "universe": {"yf_tickers": ["TFFEAT"], "fred_series": {}, "start_date": "2000-01-01"},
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


# --------------------------------------------------------------------------- ce que l'ingestion note


def test_the_frame_reaches_the_universe_end_but_carries_the_real_last_quote_of_the_target(tmp_path, monkeypatch):
    _yahoo(monkeypatch)
    raw = _ingest(DataStore(root=str(tmp_path / "store")), "TFDEAD")
    assert raw.index.max() == pd.Timestamp("2026-11-30")             # reporté jusqu'au dernier jour de l'univers : le piège de MTF=F
    assert raw.attrs[ATTR] == "2025-12-26"
    with pytest.raises(StaleTargetError, match=r"Cible TFDEAD sans cotation depuis le 2025-12-26 \(\d+ jours ouvrés avant le 2026-12-04, seuil 10\)"):
        ingest_module.check_target_fresh(raw, _objective("TFDEAD"), DataQualityConfig())


def test_a_quoted_target_passes(tmp_path, monkeypatch):
    _yahoo(monkeypatch)
    raw = _ingest(DataStore(root=str(tmp_path / "store")), "TFLIVE")
    assert raw.attrs[ATTR] == "2026-11-30"
    ingest_module.check_target_fresh(raw, _objective("TFLIVE"), DataQualityConfig())


def test_the_threshold_is_the_data_quality_gap_in_business_days():
    # du vendredi 20/11 au vendredi 04/12 : 10 jours ouvrés, soit le seuil (deux fois le plus long pont de fêtes connu)
    assert freshness.stale_target_error("X", "2026-11-20", 10, as_of=TODAY) is None
    assert freshness.stale_target_error("X", "2026-11-19", 10, as_of=TODAY).late_bdays == 11
    assert freshness.stale_target_error("X", "2026-11-19", 20, as_of=TODAY) is None


def test_fred_targets_and_frames_without_the_date_are_never_gated():
    raw = pd.DataFrame({"x": [1.0]}, index=[pd.Timestamp("2020-01-02")])
    raw.attrs[ATTR] = "2020-01-02"
    assert ingest_module.stale_target(raw, _objective("NFCI", source="fred"), DataQualityConfig()) is None
    assert ingest_module.stale_target(raw, _objective("TFDEAD"), DataQualityConfig()) is not None
    assert ingest_module.stale_target(pd.DataFrame({"x": [1.0]}), _objective("TFDEAD"), DataQualityConfig()) is None   # doublure d'essai


# --------------------------------------------------------------------------- nouveau run, reprise


def test_a_new_run_on_a_target_yahoo_no_longer_quotes_is_refused_before_registration(tmp_path, monkeypatch):
    _yahoo(monkeypatch)
    _stop_at_registration(monkeypatch)
    with pytest.raises(StaleTargetError, match="TFDEAD sans cotation depuis le 2025-12-26"):
        engine_module.run_pipeline(_config(tmp_path, "TFDEAD"), store=DataStore(root=str(tmp_path / "store")),
                                   db_path=str(tmp_path / "p.db"))


def test_a_quoted_target_last_downloaded_long_ago_is_downloaded_again_not_refused(tmp_path, monkeypatch):
    store = DataStore(root=str(tmp_path / "store"))
    _yahoo(monkeypatch, cut="2026-10-01")
    _ingest(store, "TFLIVE")                         # dernier téléchargement il y a deux mois : instantané et cotation enregistrée au 01/10
    calls = _yahoo(monkeypatch)
    seen = _stop_at_registration(monkeypatch)
    with pytest.raises(_Registered):
        engine_module.run_pipeline(_config(tmp_path, "TFLIVE"), store=store, db_path=str(tmp_path / "p.db"))
    assert calls                                                         # le cache a été écarté : Yahoo a été rappelé
    assert seen[0].attrs[ATTR] == "2026-11-30" and seen[0].index.max() == pd.Timestamp("2026-11-30")


def test_a_snapshot_without_a_recorded_quote_is_served_as_before(tmp_path, monkeypatch):
    """Instantanés synthétiques des essais du worker et du serveur (relus dans un autre processus) : aucune cotation enregistrée, rien
    n'est jugé. Un retéléchargement y irait chercher le vrai marché."""
    store = DataStore(root=str(tmp_path / "store"))
    _yahoo(monkeypatch, cut="2020-06-30")
    _ingest(store, "TFLIVE")
    os.remove(store._series_index_path())
    calls = _yahoo(monkeypatch)
    seen = _stop_at_registration(monkeypatch)
    with pytest.raises(_Registered):
        engine_module.run_pipeline(_config(tmp_path, "TFLIVE"), store=store, db_path=str(tmp_path / "p.db"))
    assert calls == [] and seen[0].index.max() == pd.Timestamp("2020-06-30")


def test_a_resumed_run_replays_its_snapshot_even_on_a_stopped_target(tmp_path, monkeypatch):
    store = DataStore(root=str(tmp_path / "store"))
    _yahoo(monkeypatch)
    _ingest(store, "TFDEAD")
    snapshot_id = store.latest_entry(_objective("TFDEAD").raw_cache_key())["snapshot_id"]
    seen = _stop_at_registration(monkeypatch)
    with pytest.raises(_Registered):                                     # pas de StaleTargetError : on ne change pas un run enregistré
        engine_module.run_pipeline(_config(tmp_path, "TFDEAD"), store=store, db_path=str(tmp_path / "p.db"), snapshot_id=snapshot_id)
    assert len(seen) == 1


# --------------------------------------------------------------------------- magasin : dernière vérification, cibles arrêtées


class _Clock:
    now_value = datetime(2026, 11, 1, tzinfo=UTC)

    @classmethod
    def now(cls, tz=None):
        return cls.now_value


def test_each_download_moves_the_check_date_not_the_record_date(tmp_path, monkeypatch):
    monkeypatch.setattr(store_module, "datetime", _Clock)
    _Clock.now_value = datetime(2026, 11, 1, tzinfo=UTC)
    store = DataStore(root=str(tmp_path))
    store.record_series_observations({"TFDEAD": "2025-12-26"}, source="yfinance")
    _Clock.now_value = datetime(2026, 12, 3, tzinfo=UTC)
    store.record_series_observations({"TFDEAD": "2025-12-26"}, source="yfinance")
    obs = store.series_observation("TFDEAD")
    assert obs["date_max"] == "2025-12-26"
    assert obs["recorded_at"].startswith("2026-11-01") and obs["checked_at"].startswith("2026-12-03")


def _write_series_index(store: DataStore, entries: dict) -> None:
    with open(store._series_index_path(), "w", encoding="utf-8") as f:
        json.dump(entries, f)


def test_a_series_is_stopped_when_its_last_quote_is_far_before_its_last_download(tmp_path):
    store = DataStore(root=str(tmp_path))
    _write_series_index(store, {
        "TFDEAD": {"date_max": "2025-12-26", "source": "yfinance", "recorded_at": "2025-12-29T02:00:00+00:00",
                   "checked_at": "2026-12-03T02:00:00+00:00"},
        # pas retéléchargée depuis un mois (TRI.PA le 2026-12-04) : rien ne dit qu'elle est arrêtée
        "TFIDLE": {"date_max": "2026-11-06", "source": "yfinance", "recorded_at": "2026-11-08T02:00:00+00:00"},
        # entrée d'avant `checked_at`, enregistrée pour la première fois bien après sa dernière cotation : le cas réel de MTF=F
        "TFLEGACY": {"date_max": "2025-12-26", "source": "yfinance", "recorded_at": "2026-10-11T02:37:47+00:00"},
        "NFCI": {"date_max": "2020-01-03", "source": "fred", "recorded_at": "2026-12-03T02:00:00+00:00"},
    })
    stale = data_health.stale_targets(store)
    assert set(stale) == {"TFDEAD", "TFLEGACY"}
    assert stale["TFDEAD"]["last"] == "2025-12-26" and stale["TFDEAD"]["checked"] == "2026-12-03" and stale["TFDEAD"]["late"] > 10


def test_the_freshness_board_reads_the_last_quote_not_the_snapshot_end(tmp_path):
    store = DataStore(root=str(tmp_path))
    store.save("raw_TFDEAD", pd.DataFrame({"TFDEAD": 1.0}, index=pd.bdate_range("2026-01-01", "2026-12-02")))
    store.record_series_observations({"TFDEAD": "2025-12-26"}, source="yfinance")
    result = freshness.compute_freshness("TFDEAD", "Dead", "yfinance", store=store, as_of=TODAY)
    assert result.date_max == "2025-12-26" and result.state == "warning"


def test_the_refusal_has_its_own_failure_cause_with_nothing_to_relaunch():
    from patrick.webapp import todo_actions

    message = str(StaleTargetError("MTF=F", "2025-12-26", 245, 10, "2026-12-04"))
    assert data_health.classify_error(f"RuntimeError: {message}")[0] == "stale_target"
    assert "stale_target" not in todo_actions.FAILURE_PATCH


def test_a_forced_ingestion_says_on_which_days_the_target_really_quoted(tmp_path, monkeypatch):
    """ADR 0049 : le tableau joint a une ligne par jour où UNE série cote ; `predict_live` n'écrit un signal que sur un jour de la cible."""
    _yahoo(monkeypatch)
    raw = _ingest(DataStore(root=str(tmp_path / "store")), "TFDEAD")
    days = raw.attrs[ingest_module.TARGET_DAYS_ATTR]
    assert days[-1] == raw.attrs[ATTR] == "2025-12-26" and raw.index[-1] > DEAD_END          # la cible s'arrête, le tableau continue
    assert days == [str(d.date()) for d in IDX[IDX <= DEAD_END][-ingest_module.TARGET_DAYS_KEPT:]]
