"""Une CIBLE dont le fournisseur ne sert plus que la barre du jour retrouve son historique (23/12/2026).

`CT=F` depuis le 10/12/2026, `CC=F` depuis le 18/12 : `data/history_repair.py` recollait déjà ces séries pour les cibles qui les LISENT, pas
quand elles sont la cible. Le tableau d'entraînement tombait à 1 à 3 lignes, et leurs modèles restaient muets. L'historique est pris dans
le dernier instantané complet de la cible, la suite dans les barres enregistrées (`DataStore.record_provider_bars`)."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from conftest import OLD_ENOUGH_START
from test_history_repair import GOODS, LOST, N, Provider

from patrick.config.schema import DataQualityConfig, ObjectiveConfig, UniverseConfig
from patrick.data import history_repair
from patrick.data import ingest as ingest_module
from patrick.data.sources import fred_source, yfinance_source
from patrick.data.store import DataStore, _content_hash
from patrick.storage.cache_manager import LocalCache

BEFORE_WINDOW = DataQualityConfig(window_years=None, ingest_version=0)       # la configuration des modèles de CT=F
TODAY = DataQualityConfig(window_years=10, ingest_version=1)                 # celle d'un nouveau run


@pytest.fixture
def market(tmp_path, monkeypatch):
    """La cible est `LOST=F`, la série que le faux Yahoo sait tronquer. `ingest(magasin)` : une ingestion forcée, comme la passe live."""
    provider = Provider()
    monkeypatch.setattr(yfinance_source.yf, "download", provider.download)
    monkeypatch.delenv(fred_source.FRED_API_KEY_ENV, raising=False)
    monkeypatch.setattr(yfinance_source.LocalCache, "load_dataframe", lambda *args, **kwargs: None)

    def ingest(store: DataStore, dq: DataQualityConfig = BEFORE_WINDOW, *, force: bool = True, start: str = OLD_ENOUGH_START) -> pd.DataFrame:
        return ingest_module.ingest(ObjectiveConfig(target_symbol=LOST, target_source="yfinance"),
                                    UniverseConfig(yf_tickers=GOODS, start_date=start), store=store, force=force, data_quality=dq)
    return SimpleNamespace(provider=provider, ingest=ingest, store=DataStore(root=str(tmp_path / "store")),
                           healthy=DataStore(root=str(tmp_path / "healthy")))


def _truncate(market, days: int, dq: DataQualityConfig = BEFORE_WINDOW) -> pd.DataFrame:
    """`days` séances de suite, une seule barre servie à chaque fois ; le tableau de la dernière."""
    market.provider.keep_last = 1
    for day in range(1, days + 1):
        market.provider.days = N + day
        frame = market.ingest(market.store, dq)
    return frame


def _never_truncated(market, days: int, dq: DataQualityConfig = BEFORE_WINDOW) -> pd.DataFrame:
    market.provider.days, market.provider.keep_last = N + days, None
    return market.ingest(market.healthy, dq)


@pytest.mark.parametrize("dq", [BEFORE_WINDOW, TODAY], ids=["avant-la-fenetre", "nouveau-run"])
def test_a_truncated_target_gives_the_table_it_would_have_given(market, dq):
    market.ingest(market.store, dq)

    after = _truncate(market, 4, dq)

    assert after.attrs[ingest_module.TARGET_REPAIRED_ATTR] is True
    pd.testing.assert_frame_equal(after, _never_truncated(market, 4, dq), check_freq=False)
    assert after.attrs[ingest_module.TARGET_LAST_OBS_ATTR] == str(after.index[-1].date())


def test_the_truncated_snapshots_already_stored_do_not_hide_the_full_one(market):
    """Le vrai magasin au 23/12/2026 : une trentaine d'instantanés de 1 à 3 lignes écrits par-dessus le dernier complet de CT=F."""
    full = market.ingest(market.store)
    pit = market.store.latest_entry(f"raw_{LOST}")["pit_version"]
    for i in range(history_repair.MAX_SNAPSHOTS + 5):
        market.store.save(f"raw_{LOST}", full.iloc[-1:].assign(GOOD1=float(i)), meta={"pit_version": pit})      # le cours de la cible est vrai

    after = _truncate(market, 1)

    pd.testing.assert_frame_equal(after, _never_truncated(market, 1), check_freq=False)


def test_a_snapshot_built_under_another_rule_is_never_used(market):
    market.ingest(market.store, BEFORE_WINDOW)

    after = _truncate(market, 1, TODAY)

    assert len(after) == 1 and after.attrs[ingest_module.TARGET_REPAIRED_ATTR] is False


def test_a_target_without_a_real_bar_for_too_long_is_not_restored(market):
    """Personne n'a ingéré la cible pendant la panne : relier deux cours à trois semaines d'écart inventerait un rendement."""
    market.ingest(market.store)
    market.provider.days, market.provider.keep_last = N + 15, 1

    after = market.ingest(market.store)

    assert len(after) == 1 and after.attrs[ingest_module.TARGET_REPAIRED_ATTR] is False


def test_a_weekend_bar_is_not_a_session(market):
    """Yahoo a daté du dimanche 13/12/2026 un cours de `CT=F` pris à la réouverture du soir : c'est la séance du lundi."""
    before = market.ingest(market.store)
    sunday = pd.bdate_range(before.index[-1], periods=7)
    sunday = next(d for d in pd.date_range(sunday[0], sunday[-1]) if d.dayofweek == 6)
    market.store.record_provider_bars(LOST, pd.Series([999.0], index=[sunday]))

    after = _truncate(market, 6)

    assert sunday not in after.index
    pd.testing.assert_frame_equal(after, _never_truncated(market, 6), check_freq=False)


def test_an_unforced_ingestion_does_not_replace_a_later_capture(market):
    """Un nouveau run relit la cible dans le cache de 7 jours : son cours du jour a pu être pris en séance, la barre enregistrée depuis est
    plus proche de la clôture."""
    market.ingest(market.store)
    after = _truncate(market, 1)
    day, close = after.index[-1], after[LOST].iloc[-1]
    market.store.record_provider_bars(LOST, pd.Series([close + 5], index=[day]))
    pit = market.store.latest_entry(f"raw_{LOST}")["pit_version"]

    rebuilt = history_repair.restore_target(market.store, f"raw_{LOST}", pit, LOST, pd.Series([close], index=[day], name=LOST), OLD_ENOUGH_START,
                                            own_days=False, just_served=False)

    assert rebuilt.iloc[-1] == close + 5
    assert market.store.provider_bars(LOST).loc[day] == close + 5


def test_the_history_starts_where_the_run_starts(market):
    full = market.ingest(market.store)
    start = str(full.index[100].date())
    market.provider.days, market.provider.keep_last = N + 1, 1

    rebuilt = history_repair.restore_target(market.store, f"raw_{LOST}", market.store.latest_entry(f"raw_{LOST}")["pit_version"], LOST,
                                            market.provider.download(LOST)["Close"].rename(LOST), start, own_days=False, just_served=True)

    assert rebuilt.index[0] == full.index[100] and len(rebuilt) == N + 1 - 100


def test_a_flat_session_of_the_target_is_kept(market, monkeypatch):
    """Deux clôtures égales de suite : une vraie séance. Un instantané récent n'a que les jours de la cible, aucun n'est à retirer."""
    closes = market.provider.closes
    flat = closes(LOST)
    flat[500] = flat[499]
    download = market.provider.download

    def served(tickers, **kwargs):
        frame = download(tickers, **kwargs)
        if tickers == LOST:
            frame["Close"] = np.where(frame["Close"].notna(), flat[: market.provider.days][-len(frame):], np.nan)
        return frame

    monkeypatch.setattr(yfinance_source.yf, "download", served)
    market.ingest(market.store, TODAY)

    after = _truncate(market, 2, TODAY)

    assert len(after) == N + 2 and after[LOST].iloc[500] == after[LOST].iloc[499]


def test_a_healthy_target_is_untouched_and_the_store_is_not_read(market, monkeypatch):
    def never(*args, **kwargs):
        raise AssertionError("reprise appelée pour une cible servie en entier")

    market.ingest(market.store)
    monkeypatch.setattr(history_repair, "restore_target", never)
    market.provider.days = N + 1

    after = market.ingest(market.store)

    assert after.attrs[ingest_module.TARGET_REPAIRED_ATTR] is False
    assert not Path(market.store.root, "_provider_bars.json").exists()
    np.testing.assert_array_equal(after[LOST].to_numpy(), market.provider.closes(LOST)[: N + 1])
    assert _content_hash(after) == _content_hash(_never_truncated(market, 1))


# --- ouverture, plus haut, plus bas, clôture de la cible -------------------------------------------------------------------------------------

@pytest.fixture
def ohlc_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_CACHE_ROOT", str(tmp_path / "cache"))
    provider = Provider()
    monkeypatch.setattr(yfinance_source.yf, "download", provider.download)
    return provider


def test_a_truncated_answer_never_overwrites_the_cached_ohlc(ohlc_cache):
    """L'OHLC n'est dans aucun instantané : la copie en cache est le seul historique. Celle de CT=F a été écrasée par une barre le 18/12."""
    before = yfinance_source.download_ohlc(LOST, OLD_ENOUGH_START)
    assert len(before) == N
    ohlc_cache.keep_last = 1
    for day in (1, 2, 4):                                                  # la troisième séance n'a été captée par personne
        ohlc_cache.days = N + day
        after = yfinance_source.download_ohlc(LOST, OLD_ENOUGH_START, fresh=True)

    pd.testing.assert_frame_equal(after.iloc[:N], before, check_freq=False)
    ohlc_cache.keep_last = None
    truth = ohlc_cache.download(LOST)[["Open", "High", "Low", "Close"]]
    pd.testing.assert_frame_equal(after, truth.drop(index=truth.index[N + 2]), check_freq=False)
    pd.testing.assert_frame_equal(yfinance_source.download_ohlc(LOST, OLD_ENOUGH_START), after, check_freq=False)   # relu du disque


def test_the_cached_ohlc_is_kept_even_past_its_seven_days(ohlc_cache, monkeypatch):
    before = yfinance_source.download_ohlc(LOST, OLD_ENOUGH_START)
    cache = LocalCache()
    key = f"ohlc_{LOST}_{OLD_ENOUGH_START}"
    cache._write_meta(key, {**cache.read_meta(key), "updated_at": "2020-01-01T00:00:00+00:00"})
    ohlc_cache.days, ohlc_cache.keep_last = N + 1, 1

    after = yfinance_source.download_ohlc(LOST, OLD_ENOUGH_START)

    assert len(after) == N + 1 and after.iloc[:N].equals(before)


def test_a_full_answer_replaces_the_cached_ohlc(ohlc_cache):
    yfinance_source.download_ohlc(LOST, OLD_ENOUGH_START)
    ohlc_cache.days = N + 1
    after = yfinance_source.download_ohlc(LOST, OLD_ENOUGH_START, fresh=True)
    pd.testing.assert_frame_equal(after, ohlc_cache.download(LOST)[["Open", "High", "Low", "Close"]], check_freq=False)


def test_the_sessions_an_ohlc_volatility_misses():
    days = pd.bdate_range("2026-11-02", periods=40)
    closes = pd.Series(np.arange(40.0), index=days)
    closes.iloc[30] = closes.iloc[29]                                      # jour férié reporté : pas une séance, son absence est normale
    ohlc = pd.DataFrame({"Close": closes}).drop(index=[days[25], days[30]])

    def missing(names, at, **kwargs):
        return list(history_repair.missing_ohlc_sessions(ohlc, closes.loc[:at], names, "CT=F", **kwargs))

    assert missing(["CT=F_ret_5d", "KC=F_yz_10d"], days[27]) == []         # aucune volatilité OHLC de la cible
    assert missing(["CT=F_yz_10d"], days[27]) == [days[25]]
    assert missing(["CT=F_yz_10d"], days[35]) == [days[25]]                # 10 séances et la clôture d'avant
    assert missing(["CT=F_yz_10d"], days[36]) == []
    assert missing(["CT=F_yz_10d"], days[36], extra_rows=1) == [days[25]]  # réseau à fenêtre : les lignes d'avant comptent aussi
    assert missing(["X__ratio__CT=F_pk_20d"], days[39]) == [days[25]]      # interaction
    assert missing(["CT=F_yz_10d"], days[25], lag=1) == []                 # volatilité retardée : la barre du jour n'est pas lue
    assert missing(["CT=F_yz_10d"], days[36], lag=1) == [days[25]] and missing(["CT=F_yz_10d"], days[37], lag=1) == []
    assert list(history_repair.missing_ohlc_sessions(None, closes, ["CT=F_pk_10d"], "CT=F")) == [days[29], *days[31:]]
