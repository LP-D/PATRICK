"""ADR 0035 : fenêtre récente des portes de qualité (`DataQualityConfig.window_years`).

Mesurées sur tout l'historique depuis 2000, la couverture et les trous de cotation écartaient du pool de variables toute série
commencée après ~2004 (BTC, ETH, GLD, HYG...) et toute série avec un vieux trou (USD/JPY en 2008). Avec la fenêtre, elles se
mesurent sur les `window_years` dernières années ; les rendements aberrants restent cherchés sur tout l'historique.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from conftest import OLD_ENOUGH_START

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
    glitch = _walk(6)
    at = int(np.searchsorted(IDX, pd.Timestamp("2020-06-01")))
    glitch[at:at + 5] = glitch[at]                                       # 5 clôtures identiques en 2020 : un accroc du fournisseur
    return {"QWTARGET": _walk(1), "QWOLD": _walk(5), "QWLATE": late, "QWGAP": gap, "QWSPIKE": spike, "QWGLITCH": glitch}


DAILY = pd.date_range(IDX[0], IDX[-1])


def _coin() -> pd.Series:
    """Une crypto : cotée tous les jours, week-ends compris, depuis 2014 (comme BTC-USD chez Yahoo)."""
    rng = np.random.default_rng(9)
    s = pd.Series(100 * np.exp(np.cumsum(rng.normal(0, 0.03, len(DAILY)))), index=DAILY)
    return s.where(DAILY >= pd.Timestamp("2014-09-17"))


def _fake_download(tickers, start=None, auto_adjust=True, progress=False):
    closes = {name: pd.Series(values, index=IDX) for name, values in _closes().items()}
    closes["QWCOIN"] = _coin()
    syms = tickers if isinstance(tickers, list) else [tickers]
    cols = {(field, s): closes[s].reindex(DAILY) for field in ("Open", "High", "Low", "Close") for s in syms}
    df = pd.DataFrame(cols, index=DAILY).dropna(how="all")        # Yahoo ne sert que les jours où au moins une série cote
    df.columns = pd.MultiIndex.from_tuples(df.columns)
    if not isinstance(tickers, list):
        df.columns = [c[0] for c in df.columns]
    return df


def _ingest(tmp_path, monkeypatch, window_years, target="QWTARGET", tickers=("QWOLD", "QWLATE", "QWGAP", "QWSPIKE"), download=_fake_download):
    monkeypatch.setattr(yfinance_source.yf, "download", download)
    monkeypatch.delenv(fred_source.FRED_API_KEY_ENV, raising=False)
    objective = ObjectiveConfig(target_symbol=target, target_source="yfinance", disable_session_lag=True)
    universe = UniverseConfig(yf_tickers=list(tickers), start_date="2000-01-01")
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


def test_a_weekend_trading_feature_adds_no_weekend_row_to_a_weekday_target(tmp_path, monkeypatch):
    # BTC passe désormais la porte de couverture : sans ce filtre, ^GSPC recevait des samedis et dimanches où son cours est reporté
    df = _ingest(tmp_path, monkeypatch, 10, tickers=("QWOLD", "QWCOIN"))
    assert "QWCOIN" in df.columns
    assert not (df.index.dayofweek >= 5).any()
    # le mouvement du week-end de la crypto n'est pas perdu : il apparaît sur la ligne du lundi
    monday = df.index[(df.index.dayofweek == 0) & (df.index > pd.Timestamp("2020-01-01"))][0]
    assert df.loc[monday, "QWCOIN"] == pytest.approx(_coin().loc[monday])


def test_a_crypto_target_keeps_its_weekends(tmp_path, monkeypatch):
    df = _ingest(tmp_path, monkeypatch, 10, target="QWCOIN", tickers=("QWOLD",))
    assert (df.index.dayofweek >= 5).sum() > 1000 and df.index.min() == pd.Timestamp("2014-09-17")


def test_runs_before_the_field_keep_their_weekend_rows(tmp_path, monkeypatch):
    # comportement inchangé pour un run d'avant le champ (ses modèles ont été entraînés ainsi) : la crypto y est écartée par la couverture
    df = _ingest(tmp_path, monkeypatch, None, tickers=("QWOLD", "QWCOIN"))
    assert "QWCOIN" not in df.columns


def test_coverage_is_measured_on_business_days_of_the_window_only():
    s = pd.Series(np.where(IDX >= pd.Timestamp("2016-01-04"), 1.0, np.nan), index=IDX)
    assert yfinance_source._business_day_coverage(s) < 0.5
    assert yfinance_source._business_day_coverage(s, pd.Timestamp("2016-11-30")) == 1.0
    assert yfinance_source._business_day_coverage(s, pd.Timestamp("2030-01-01")) == 0.0          # fenêtre vide : 0, jamais gardée
    frame = s.to_frame("A").assign(B=1.0)
    assert yfinance_source._business_day_coverage(frame, pd.Timestamp("2016-11-30")).to_dict() == {"A": 1.0, "B": 1.0}


def test_a_snapshot_built_under_another_window_is_never_served():
    assert ingest_module.quality_window_tag(DataQualityConfig()) == ""             # snapshots d'avant le champ : inchangés
    assert ingest_module.quality_window_tag(DataQualityConfig(window_years=10)) == ":qw10f"   # f : porte adaptative des cours figés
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


def test_a_short_provider_glitch_excludes_a_series_only_before_the_field(tmp_path, monkeypatch):
    # règle fixe (runs d'avant le champ) : 4 clôtures identiques suffisent ; porte adaptative : un accroc isolé est toléré
    legacy = _ingest(tmp_path / "a", monkeypatch, None, tickers=("QWOLD", "QWGLITCH"))
    assert {i["series"]: i["reason"] for i in legacy.attrs["quality_issues"]}.get("QWGLITCH") == "prix_figes"
    recent = _ingest(tmp_path / "b", monkeypatch, 10, tickers=("QWOLD", "QWGLITCH"))
    assert "QWGLITCH" in recent.columns and not recent.attrs["quality_issues"]


def test_a_holiday_of_the_target_adds_no_row_when_only_target_days_are_kept(tmp_path, monkeypatch):
    """A39 (200 idées, 2026-12-09) : un jour où seule une variable cote (férié de la cible) n'ajoute plus de ligne au cours recopié ;
    la valeur de la variable ce jour-là passe à la séance suivante de la cible. Sans l'option (runs d'avant), la ligne reste."""
    holidays = [pd.Timestamp("2024-07-04"), pd.Timestamp("2024-11-28")]
    base = _closes()

    def download(tickers, start=None, auto_adjust=True, progress=False):
        closes = {name: pd.Series(values, index=IDX) for name, values in base.items()}
        closes["QWTARGET"] = closes["QWTARGET"].drop(holidays, errors="ignore")
        syms = tickers if isinstance(tickers, list) else [tickers]
        cols = {(field, s): closes[s].reindex(DAILY) for field in ("Open", "High", "Low", "Close") for s in syms}
        df = pd.DataFrame(cols, index=DAILY).dropna(how="all")
        df.columns = pd.MultiIndex.from_tuples(df.columns)
        if not isinstance(tickers, list):
            df.columns = [c[0] for c in df.columns]
        return df

    monkeypatch.setattr(yfinance_source.yf, "download", download)
    monkeypatch.delenv(fred_source.FRED_API_KEY_ENV, raising=False)
    objective = ObjectiveConfig(target_symbol="QWTARGET", target_source="yfinance", disable_session_lag=True)
    universe = UniverseConfig(yf_tickers=["QWOLD"], start_date=OLD_ENOUGH_START)
    old = ingest_module.ingest(objective, universe, store=DataStore(root=str(tmp_path / "a")), force=True,
                               data_quality=DataQualityConfig(window_years=10))
    assert all(h in old.index for h in holidays)                                       # avant : ligne au cours recopié
    assert old.loc[holidays[0], "QWTARGET"] == old.loc[holidays[0] - pd.Timedelta(days=1), "QWTARGET"]
    new = ingest_module.ingest(objective, universe, store=DataStore(root=str(tmp_path / "b")), force=True,
                               data_quality=DataQualityConfig(window_years=10, ingest_version=1))
    assert not any(h in new.index for h in holidays) and len(new) == len(old) - len(holidays)
    after = new.index[new.index > holidays[0]][0]
    assert new.loc[after, "QWOLD"] == old.loc[after, "QWOLD"]                          # rien d'autre ne bouge


def test_the_ingest_version_is_out_of_the_hash_until_set():
    from patrick.pipeline.engine import _config_hash

    def cfg(flag):
        return RunConfig.model_validate({"name": "x", "objective": {"target_symbol": "^GSPC", "horizons": [1]},
                                         "universe": {"yf_tickers": ["^VIX"]}, "data_quality": {"ingest_version": flag},
                                         "output": {"dir": "runs/x"}})

    legacy = RunConfig.model_validate({"name": "x", "objective": {"target_symbol": "^GSPC", "horizons": [1]},
                                       "universe": {"yf_tickers": ["^VIX"]}, "output": {"dir": "runs/x"}})
    assert _config_hash(cfg(0)) == _config_hash(legacy) != _config_hash(cfg(1))


def test_a_quoted_series_starts_after_its_last_non_positive_price_in_version_one(tmp_path, monkeypatch):
    """A32 (200 idées, 2026-12-11) : cours ajustés négatifs au début de la série (AF.PA 2004-2005, 000660.KS 2000-2002 chez Yahoo) :
    la série commence après le dernier, cible comprise ; un contrat à terme garde ses cours négatifs (pétrole, avril 2020)."""
    base = _closes()
    early = IDX < pd.Timestamp("2003-01-01")
    base["QWTARGET"] = np.where(early, -base["QWTARGET"], base["QWTARGET"])
    base["QWOLD"] = np.where(IDX < pd.Timestamp("2002-01-01"), -base["QWOLD"], base["QWOLD"])

    def download(tickers, start=None, auto_adjust=True, progress=False):
        closes = {name: pd.Series(values, index=IDX) for name, values in base.items()}
        syms = tickers if isinstance(tickers, list) else [tickers]
        cols = {(field, s): closes[s].reindex(DAILY) for field in ("Open", "High", "Low", "Close") for s in syms}
        df = pd.DataFrame(cols, index=DAILY).dropna(how="all")
        df.columns = pd.MultiIndex.from_tuples(df.columns)
        if not isinstance(tickers, list):
            df.columns = [c[0] for c in df.columns]
        return df

    monkeypatch.setattr(yfinance_source.yf, "download", download)
    monkeypatch.delenv(fred_source.FRED_API_KEY_ENV, raising=False)
    objective = ObjectiveConfig(target_symbol="QWTARGET", target_source="yfinance", disable_session_lag=True)
    universe = UniverseConfig(yf_tickers=["QWOLD"], start_date=OLD_ENOUGH_START)
    df = ingest_module.ingest(objective, universe, store=DataStore(root=str(tmp_path / "s")), force=True,
                              data_quality=DataQualityConfig(window_years=10, ingest_version=1, min_history_years=5))
    assert df.index.min() >= pd.Timestamp("2003-01-01") and (df["QWTARGET"] > 0).all()
    assert (df["QWOLD"].dropna() > 0).all()
    assert ingest_module.is_futures("CL=F") and not ingest_module.is_futures("AF.PA")   # contrat à terme : jamais coupé
    reasons = {(i["series"], i["reason"]) for i in df.attrs["quality_issues"]}
    assert {("QWTARGET", "prix_non_positif"), ("QWOLD", "prix_non_positif")} <= reasons


def test_a_second_download_that_differs_only_by_noise_keeps_the_first_version(tmp_path, monkeypatch):
    """Le run lit exactement la version que cite son `snapshot_id` : sinon `patrick resume` et `patrick reproduce` rejoueraient d'autres
    nombres que ceux de l'entraînement."""
    first = _ingest(tmp_path, monkeypatch, 10)
    rng = np.random.default_rng(0)

    def noisy(tickers, **kw):
        out = _fake_download(tickers, **kw)
        return out * (1 + 1e-6 * rng.uniform(-1, 1, out.shape))
    again = _ingest(tmp_path, monkeypatch, 10, download=noisy)
    store = DataStore(root=str(tmp_path / "store"))
    assert len(store.list_snapshots("raw_QWTARGET")) == 1
    assert again.attrs["snapshot_id"] == first.attrs["snapshot_id"] and again.attrs["data_hash"] == first.attrs["data_hash"]
    assert again.attrs["quality_issues"] and again.attrs["target_last_obs"] == first.attrs["target_last_obs"]        # le contexte du jour suit
    pd.testing.assert_frame_equal(again, store.load("raw_QWTARGET"), check_exact=True)
