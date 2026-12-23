"""Une série dont le fournisseur tronque l'historique (Yahoo, `OJ=F`, 2026-11-12) est reprise depuis le magasin : les modèles qui la
lisent continuent de prédire. Une série morte depuis trop longtemps, ou écartée par une porte de qualité, reste exclue.

La reprise suit les séances (22/12/2026) : `CT=F`, dont Yahoo ne sert que la barre du jour, restait figée depuis le 10/12 pour toute
cible qui la lit avec une séance de retard."""
from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from conftest import OLD_ENOUGH_START

from patrick.config.schema import ObjectiveConfig, UniverseConfig
from patrick.core.clock import utc_now
from patrick.data import history_repair
from patrick.data import ingest as ingest_module
from patrick.data.sources import fred_source, yfinance_source
from patrick.data.store import DataStore
from patrick.storage.cache_manager import LocalCache

N = 800
GOODS = ["GOOD1", "GOOD2", "GOOD3"]
LOST = "LOST=F"


class Provider:
    """Faux Yahoo : `days` séances servies ; `LOST=F` ne garde que ses `keep_last` dernières barres une fois tronquée, et sa barre du
    jour manque encore quand `lost_is_late` (sa place n'a pas ouvert)."""

    def __init__(self):
        self.days, self.keep_last, self.lost_is_late = N, None, False

    def closes(self, symbol: str) -> np.ndarray:
        """Les vraies clôtures, séance par séance, y compris celles à venir."""
        rng = np.random.default_rng(sum(map(ord, "Close" + symbol)))
        return 100 + np.cumsum(rng.normal(0, 1, N + 50))

    def download(self, tickers, start=None, auto_adjust=True, progress=False):
        idx = pd.bdate_range(OLD_ENOUGH_START, periods=self.days)
        syms = tickers if isinstance(tickers, list) else [tickers]
        cols = {}
        for field in ("Open", "High", "Low", "Close"):
            for s in syms:
                rng = np.random.default_rng(sum(map(ord, field + s)))
                values = 100 + np.cumsum(rng.normal(0, 1, N + 50))[: self.days]
                if s == LOST and self.keep_last is not None:
                    end = self.days - self.lost_is_late
                    day = np.arange(self.days)
                    values = np.where((day >= end - self.keep_last) & (day < end), values, np.nan)
                cols[(field, s)] = values
        df = pd.DataFrame(cols, index=idx)
        df.columns = pd.MultiIndex.from_tuples(df.columns)
        if not isinstance(tickers, list):
            df.columns = [c[0] for c in df.columns]
            df = df.dropna(how="all")
        return df


@pytest.fixture
def world(tmp_path, monkeypatch):
    provider = Provider()
    monkeypatch.setattr(yfinance_source.yf, "download", provider.download)
    monkeypatch.delenv(fred_source.FRED_API_KEY_ENV, raising=False)
    # pas de cache disque de 7 jours entre deux ingestions du test : chacune est « un autre jour » (cible comprise)
    monkeypatch.setattr(yfinance_source.LocalCache, "load_dataframe", lambda *args, **kwargs: None)
    objective =ObjectiveConfig(target_symbol="^TEST", target_source="yfinance", disable_session_lag=True)
    universe = UniverseConfig(yf_tickers=[*GOODS, LOST], start_date=OLD_ENOUGH_START)
    store = DataStore(root=str(tmp_path / "store"))

    def ingest():
        return ingest_module.ingest(objective, universe, store=store, force=True)
    return provider, store, ingest


def test_a_series_truncated_by_the_provider_keeps_its_history_from_the_data_lake(world):
    provider, store, ingest = world
    before = ingest()
    assert before.attrs["history_repaired"] == [] and before[LOST].notna().all()

    provider.days, provider.keep_last = N + 2, 1               # deux séances plus tard, le fournisseur ne sert plus que la dernière barre
    after = ingest()

    assert after.attrs["history_repaired"] == [LOST] and LOST in after.columns
    assert not any(i["series"] == LOST for i in after.attrs["quality_issues"])
    pd.testing.assert_series_equal(after[LOST].iloc[:N], before[LOST], check_freq=False)     # l'historique d'avant, intact
    fresh = provider.download(LOST)["Close"]
    assert after[LOST].iloc[-1] == fresh.iloc[-1]                                           # la barre du jour est la vraie
    assert after[LOST].iloc[-2] == before[LOST].iloc[-1]                                    # le jour manquant reporte la dernière valeur
    assert store.series_observation(LOST)["date_max"] == str(after.index[-1].date())

    provider.days, provider.keep_last = N + 3, 2               # le lendemain : la reprise repart de l'instantané déjà réparé
    later = ingest()
    assert later.attrs["history_repaired"] == [LOST] and later[LOST].iloc[-1] == provider.download(LOST)["Close"].iloc[-1]
    pd.testing.assert_series_equal(later[LOST].iloc[: N + 2], after[LOST], check_freq=False)


def test_a_series_dead_for_too_long_stays_excluded(world):
    provider, _, ingest = world
    ingest()

    provider.days, provider.keep_last = N + 15, 0              # trois semaines sans une seule barre : ce n'est plus une panne passagère
    after = ingest()

    assert LOST not in after.columns and after.attrs["history_repaired"] == []
    assert any(i["series"] == LOST for i in after.attrs["quality_issues"])


def test_a_short_outage_carries_the_last_value_until_the_limit(world):
    provider, _, ingest = world
    before = ingest()

    provider.days, provider.keep_last = N + 3, 0               # trois séances sans barre : la dernière valeur connue est reportée
    after = ingest()

    assert after.attrs["history_repaired"] == [LOST] and (after[LOST].iloc[-3:] == before[LOST].iloc[-1]).all()


def test_a_series_never_seen_in_the_data_lake_is_not_invented(world):
    provider, _, ingest = world
    provider.keep_last = 1                                     # tronquée dès la première ingestion : aucun instantané ne la contient

    df = ingest()

    assert LOST not in df.columns and df.attrs["history_repaired"] == []


@pytest.fixture
def two_targets(world):
    """Un magasin, deux cibles : `TEST` (action américaine, close avant `LOST=F` : la lit avec une séance de retard) et `BTC-USD`
    (jamais de retard). Rend `(fournisseur, magasin, ingestion d'une cible)`."""
    provider, store, _ = world
    universe = UniverseConfig(yf_tickers=[*GOODS, LOST], start_date=OLD_ENOUGH_START)

    def ingest(target: str) -> pd.Series:
        return ingest_module.ingest(ObjectiveConfig(target_symbol=target, target_source="yfinance"), universe, store=store, force=True)[LOST]
    return provider, store, ingest


def test_a_truncated_series_read_with_a_session_lag_follows_the_market(two_targets):
    """Le défaut mesuré : une seule barre servie, décalée d'une séance, ne laissait rien ; la valeur restait celle d'avant la panne."""
    provider, _, ingest = two_targets
    true = provider.closes(LOST)
    before = ingest("TEST")
    assert before.iloc[-1] == true[N - 2]                                            # la séance d'avant : le décalage habituel

    provider.keep_last = 1
    for day in range(1, 5):                                                          # quatre séances de suite, une barre à chaque fois
        provider.days = N + day
        after = ingest("TEST")

    np.testing.assert_array_equal(after.iloc[N + 1:], true[N: N + 3])                # chaque ligne porte la clôture de la veille
    pd.testing.assert_series_equal(after.iloc[:N], before, check_freq=False)


def test_the_bar_of_the_day_replaces_the_value_carried_by_an_earlier_ingestion(world):
    """Deux ingestions le même jour : la première, avant l'ouverture de la place, reporte la veille sur la ligne du jour."""
    provider, _, ingest = world
    true = provider.closes(LOST)
    ingest()
    provider.days, provider.keep_last, provider.lost_is_late = N + 1, 1, True
    assert ingest()[LOST].iloc[-1] == true[N - 1]

    provider.lost_is_late = False

    assert ingest()[LOST].iloc[-1] == true[N]


def test_a_target_not_ingested_for_days_gets_the_bars_the_other_targets_saw(two_targets):
    provider, _, ingest = two_targets
    true = provider.closes(LOST)
    ingest("TEST")
    for day in range(1, 6):                                                          # tronquée à partir du deuxième jour
        provider.days, provider.keep_last = N + day, None if day == 1 else 1
        ingest("BTC-USD")

    after = ingest("TEST")

    np.testing.assert_array_equal(after.iloc[N:], true[N - 1: N + 4])


def test_sessions_frozen_before_the_bars_were_recorded_are_rebuilt_from_the_other_targets(two_targets):
    """Les instantanés d'avant le 22/12/2026 portent déjà la valeur figée, et aucune barre n'était enregistrée."""
    provider, store, ingest = two_targets
    true = provider.closes(LOST)
    ingest("TEST")
    ingest("BTC-USD")
    provider.keep_last = 1
    for day in range(1, 5):
        provider.days = N + day
        ingest("BTC-USD")
    Path(store.root, "_provider_bars.json").unlink()

    after = ingest("TEST")

    np.testing.assert_array_equal(after.iloc[N:], true[N - 1: N + 3])


def test_past_bars_are_the_agreed_close_then_the_last_bar_captured_that_day(tmp_path):
    """Ce que portent les instantanés d'avant l'enregistrement des barres. Avant la troncature, presque toutes les cibles ont la même
    clôture, la définitive (`CT=F` le 07/12/2026 : 87,73 pour 30 cibles sur 35, 89,66 captée le soir même). Après, chacune recopie le cours
    qu'elle a capté, à l'heure de son passage : le plus tardif est le plus proche de la clôture (le 11/12 : 88,87 à 5 h, 92,23 à 1 h)."""
    store = DataStore(root=str(tmp_path / "store"))
    days = pd.bdate_range("2026-12-03", periods=6)

    def snapshot(target: str, closes: list[float]) -> None:
        store.save(f"raw_{target}", pd.DataFrame({"S=F": closes}, index=days[: len(closes)]))

    snapshot("BTC-USD", [10.0, 11.0, 12.5])                                          # 3e séance, captée le soir même
    for target in ("ETH-USD", "SOL-USD", "XRP-USD"):
        snapshot(target, [10.0, 11.0, 12.0])                                         # sa clôture définitive
    snapshot("ETH-USD", [10.0, 11.0, 12.0, 20.5])                                    # tronquée : la 4e, captée à midi...
    snapshot("SOL-USD", [10.0, 11.0, 12.0, 21.0])                                    # ... et après la clôture
    snapshot("XRP-USD", [10.0, 11.0, 12.0, 12.0])                                    # place pas encore ouverte : valeur reportée
    snapshot("ETH-USD", [10.0, 11.0, 12.0, 20.5, 30.0])                              # recopie midi, plus récente que la bonne
    snapshot("AAPL", [1.0, 2.0, 3.0, 4.0, 5.0])                                      # cible décalée : jamais lue

    bars = history_repair.known_bars(store, "S=F", "S=F", pd.Series([40.0], index=days[5:]))

    assert bars.tolist() == [10.0, 11.0, 12.0, 21.0, 30.0, 40.0] and list(bars.index) == list(days)
    pd.testing.assert_series_equal(store.provider_bars("S=F"), bars, check_freq=False, check_index_type=False)


def test_a_series_served_in_full_never_rewrites_the_flat_days_of_the_history():
    """`GLD` ou `DBC`, reprises alors que Yahoo sert encore des milliers de barres : ajustées des dividendes depuis, elles ne sont plus à
    l'échelle de l'historique en magasin, et un vrai jour sans variation n'est pas un trou."""
    days = pd.bdate_range("2025-01-06", periods=history_repair.KEEP_BARS + 10)
    history = pd.Series(np.arange(1.0, len(days)), index=days[:-1])
    history.iloc[100] = history.iloc[99]

    rebuilt = history_repair.follow_bars(history, pd.Series(np.arange(1.0, len(days) + 1), index=days) * 0.95, days, lagged=False)

    pd.testing.assert_series_equal(rebuilt.iloc[:-2], history.iloc[:-1], check_freq=False)
    assert rebuilt.iloc[-1] == len(days) * 0.95


def test_a_recorded_bar_never_replaces_a_real_close_of_the_history():
    """La barre du jour est captée en séance : l'historique complet, servi plus tard, donne la clôture définitive (2 % d'écart le 07/12)."""
    days = pd.bdate_range("2026-01-05", periods=6)
    history = pd.Series([1.0, 2.0, 3.0, 3.0, 3.0, 4.0], index=days)                  # figée les 4e et 5e jours, la dernière ligne est récente
    bars = pd.Series([20.0, 31.0, 32.0, 41.0], index=days[[1, 3, 4, 5]])

    rebuilt = history_repair.follow_bars(history, bars, days, lagged=False)

    assert rebuilt.tolist() == [1.0, 2.0, 3.0, 31.0, 32.0, 41.0]


def test_a_cached_copy_kept_by_the_fallback_ends_with_the_bars_the_provider_serves(tmp_path, monkeypatch):
    """Le lot tronque la série, le repli garde la copie du cache (7 jours au plus) : elle s'arrêtait à la date de la copie."""
    provider = Provider()
    monkeypatch.setattr(yfinance_source.yf, "download", provider.download)
    monkeypatch.delenv(fred_source.FRED_API_KEY_ENV, raising=False)
    store = DataStore(root=str(tmp_path / "store"))
    universe = UniverseConfig(yf_tickers=[*GOODS, LOST], start_date=OLD_ENOUGH_START)
    true = provider.closes(LOST)

    def ingest(target: str) -> pd.DataFrame:
        return ingest_module.ingest(ObjectiveConfig(target_symbol=target, target_source="yfinance"), universe, store=store, force=True)

    yfinance_source.download_one(LOST, OLD_ENOUGH_START)                             # copie du jour N
    provider.keep_last = 1
    for day in range(1, 4):
        provider.days = N + day
        unlagged, lagged = ingest("BTC-USD"), ingest("TEST")
        assert unlagged.attrs["history_repaired"] == lagged.attrs["history_repaired"] == []      # c'est bien le repli qui la garde

    np.testing.assert_array_equal(unlagged[LOST].iloc[N - 1:], true[N - 1: N + 3])
    np.testing.assert_array_equal(lagged[LOST].iloc[N:], true[N - 1: N + 2])
    assert store.series_observation(LOST)["date_max"] == str(unlagged.index[-1].date())
    assert len(LocalCache().load_dataframe(f"series_{LOST}_{OLD_ENOUGH_START}")) == N             # l'historique en cache n'est pas écrasé


def test_a_long_process_does_not_store_its_old_series_again_once_the_copy_has_expired(monkeypatch):
    """`serve` vit des jours : son cache de processus, sans expiration, rendait l'ancienne série, réenregistrée avec une date neuve."""
    provider = Provider()
    monkeypatch.setattr(yfinance_source.yf, "download", provider.download)
    yfinance_source.download_one("LONG", OLD_ENOUGH_START)
    provider.days = N + 6
    path = LocalCache()._meta_path(f"series_LONG_{OLD_ENOUGH_START}")
    path.write_text(json.dumps({**json.loads(path.read_text()), "updated_at": (utc_now() - timedelta(days=8)).isoformat()}))

    assert len(yfinance_source.download_one("LONG", OLD_ENOUGH_START)) == N + 6


class _Store:
    def __init__(self, tmp_path, column: pd.Series, last_real: str | None, pit: str = "v"):
        self.path = str(tmp_path / "snap.parquet")
        column.to_frame().to_parquet(self.path)
        self.last_real, self.pit, self.bars = last_real, pit, pd.Series(dtype=float)

    def list_snapshots(self, key=None):
        return [] if key is None else [{"path": "absent.parquet", "pit_version": self.pit}, {"path": self.path, "pit_version": self.pit}]

    def provider_bars(self, symbol):
        return self.bars

    def record_provider_bars(self, symbol, bars):
        self.bars = bars

    def series_observation(self, symbol):
        return {"date_max": self.last_real} if self.last_real else None


def _restore(store, fresh: pd.Series, *, lagged=False, pit="v", end="2026-01-09"):
    return history_repair.restore(store, "raw_x", pit, {"S": "S=F"}, {"S": fresh}, {"S"} if lagged else set(), pd.Timestamp(end),
                                  pd.bdate_range("2026-01-05", end))


def test_restore_applies_the_session_lag_to_the_fresh_bars_and_skips_unreadable_snapshots(tmp_path):
    stored = pd.Series([1.0, 2.0, 3.0], index=pd.to_datetime(["2026-01-05", "2026-01-06", "2026-01-07"]), name="S")
    fresh = pd.Series([30.0, 40.0, 50.0], index=pd.to_datetime(["2026-01-07", "2026-01-08", "2026-01-09"]), name="S")
    store = _Store(tmp_path, stored, "2026-01-07")

    plain, observed = _restore(store, fresh)
    shifted, _ = _restore(store, fresh, lagged=True)

    assert plain["S"].tolist() == [1.0, 2.0, 30.0, 40.0, 50.0] and observed == {"S=F": "2026-01-09"}
    assert shifted["S"].tolist() == [1.0, 2.0, 3.0, 30.0, 40.0]              # décalées d'une barre, comme l'historique repris


def test_restore_refuses_another_point_in_time_rule_an_unknown_last_observation_and_a_long_gap(tmp_path):
    stored = pd.Series([1.0, 2.0], index=pd.to_datetime(["2026-01-05", "2026-01-06"]), name="S")
    fresh = pd.Series([9.0], index=pd.to_datetime(["2026-01-09"]), name="S")

    assert _restore(_Store(tmp_path, stored, "2026-01-06"), fresh, pit="autre") == ({}, {})
    assert _restore(_Store(tmp_path, stored, None), fresh) == ({}, {})
    assert _restore(_Store(tmp_path, stored, "2026-01-06"), fresh.rename(index={fresh.index[0]: pd.Timestamp("2026-01-30")}),
                    end="2026-01-30") == ({}, {})
    assert "S" in _restore(_Store(tmp_path, stored, "2026-01-06"), fresh)[0]
