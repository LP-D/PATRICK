"""Un univers modifié ne ressert plus l'ancien instantané (AM15, CO15, CO16 des 300 idées).

La clé d'un instantané ne contient que la cible (`raw_<cible>`) et le contrôle ne comparait que `pit_version` : ajouter ou retirer une série
rendait l'ancien tableau, dans le magasin comme dans le cache local de 30 jours. Les séries DEMANDÉES sont maintenant notées avec
l'instantané, jamais ses colonnes : une série demandée peut être légitimement écartée par une porte de qualité."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import OLD_ENOUGH_START
from test_history_repair import GOODS, LOST, Provider

from patrick.config.schema import DataQualityConfig, ObjectiveConfig, UniverseConfig
from patrick.data import ingest as ingest_module
from patrick.data import requested_series
from patrick.data.sources import fred_source, yfinance_source
from patrick.data.store import DataStore
from patrick.storage.cache_manager import LocalCache

KEY = "raw_GOOD1"
SMALL, LARGE = ["GOOD2", "GOOD3"], ["GOOD2", "GOOD3", "GOOD4"]


@pytest.fixture
def market(tmp_path, monkeypatch):
    provider = Provider()
    calls = []

    def download(tickers, *args, **kwargs):
        calls.append(tickers)
        return provider.download(tickers, *args, **kwargs)

    monkeypatch.setattr(yfinance_source.yf, "download", download)
    monkeypatch.delenv(fred_source.FRED_API_KEY_ENV, raising=False)
    store = DataStore(root=str(tmp_path / "store"))

    def ingest(tickers, *, store=store, force=False, **kwargs):
        calls.clear()
        return ingest_module.ingest(ObjectiveConfig(target_symbol="GOOD1"), UniverseConfig(yf_tickers=tickers, start_date=OLD_ENOUGH_START),
                                    store=store, force=force, data_quality=DataQualityConfig(), **kwargs)
    return SimpleNamespace(ingest=ingest, store=store, calls=calls, provider=provider, tmp=tmp_path)


def _forget(store: DataStore) -> None:
    """L'entrée du magasin telle qu'écrite avant ce contrôle."""
    path = Path(store.root, "_index.json")
    index = json.loads(path.read_text(encoding="utf-8"))
    for entry in index[KEY]["snapshots"]:
        entry.pop(requested_series.META, None)
    path.write_text(json.dumps(index), encoding="utf-8")


def _drop_local_mark() -> None:
    path = LocalCache()._meta_path(f"{KEY}_local")
    meta = json.loads(path.read_text(encoding="utf-8"))
    meta.pop(requested_series.META, None)
    path.write_text(json.dumps(meta), encoding="utf-8")


@pytest.mark.parametrize(("before", "after"), [(SMALL, LARGE), (LARGE, SMALL)], ids=["ajout", "retrait"])
def test_a_changed_universe_is_downloaded_again(market, before, after):
    market.ingest(before)
    df = market.ingest(after)
    assert set(df.columns) == {"GOOD1", *after}


@pytest.mark.parametrize(("before", "after"), [(SMALL, LARGE), (LARGE, SMALL)], ids=["ajout", "retrait"])
def test_the_local_cache_checks_the_universe_too(market, before, after):
    """Magasin neuf (autre PC, purge) : seul le cache local de 30 jours répond."""
    market.ingest(before)
    df = market.ingest(after, store=DataStore(root=str(market.tmp / "autre")))
    assert set(df.columns) == {"GOOD1", *after}


def test_the_same_series_in_another_order_stay_in_cache(market):
    market.ingest(LARGE)
    market.ingest([*reversed(LARGE), LARGE[0]])
    assert market.calls == []


def test_a_requested_series_left_out_by_a_gate_is_still_a_cache_hit(market):
    market.provider.keep_last = 1                                       # LOST=F n'a qu'une barre : écartée
    df = market.ingest([*SMALL, LOST])
    assert LOST not in df.columns
    market.ingest([*SMALL, LOST])
    assert market.calls == []


def test_two_universes_on_one_target_do_not_download_in_turn(market):
    market.ingest(SMALL)
    market.ingest(LARGE)
    small = market.ingest(SMALL)
    assert market.calls == [] and set(small.columns) == {"GOOD1", *SMALL}
    assert small.attrs["snapshot_id"] == market.store.list_snapshots(KEY)[0]["snapshot_id"]


def test_an_older_table_of_the_right_universe_is_not_served(market):
    market.ingest(SMALL)
    market.provider.days += 3
    fresh = market.ingest(LARGE, force=True)
    small = market.ingest(SMALL)
    assert small.index[-1] == fresh.index[-1]


def test_the_same_content_remembers_every_universe_that_gave_it(market):
    """Une série demandée puis écartée : deux univers, un seul contenu. Sans mémoire des deux, chacun retéléchargerait après l'autre."""
    market.provider.keep_last = 1
    a = market.ingest(SMALL)
    b = market.ingest([*SMALL, LOST])
    assert a.attrs["snapshot_id"] == b.attrs["snapshot_id"]
    market.ingest(SMALL)
    assert market.calls == []


def test_an_entry_from_before_the_check_is_still_served(market):
    market.ingest(SMALL)
    _forget(market.store)
    df = market.ingest(LARGE)
    assert market.calls == [] and set(df.columns) == {"GOOD1", *SMALL}


def test_an_old_local_copy_is_served_but_never_marked_with_the_new_universe(market):
    market.ingest(SMALL)
    _drop_local_mark()
    other = DataStore(root=str(market.tmp / "autre"))
    market.ingest(LARGE, store=other)
    assert market.calls == []
    assert requested_series.META not in other.latest_entry(KEY)


def test_an_old_local_copy_does_not_replace_a_table_known_to_differ(market):
    market.ingest(SMALL)
    _drop_local_mark()
    df = market.ingest(LARGE)
    assert set(df.columns) == {"GOOD1", *LARGE}


def test_the_list_itself_can_be_read_back(market):
    market.ingest(LARGE)
    assert requested_series.of_entry(market.store, market.store.latest_entry(KEY)) == [{"yf": sorted(LARGE), "fred": {}}]


def test_a_replayed_snapshot_does_not_change(market):
    before = market.ingest(SMALL)
    market.ingest(LARGE)
    replay = ingest_module.load_snapshot(ObjectiveConfig(target_symbol="GOOD1"), UniverseConfig(yf_tickers=LARGE),
                                         before.attrs["snapshot_id"], store=market.store)
    assert list(replay.columns) == list(before.columns)


def test_a_page_never_downloads_because_the_universe_differs(market):
    market.ingest(SMALL)
    df = market.ingest(LARGE, any_universe=True)
    assert market.calls == [] and set(df.columns) == {"GOOD1", *SMALL}


def test_the_digest_covers_fred_identifiers():
    a = UniverseConfig(fred_series={"Rate": "DGS10"})
    b = UniverseConfig(fred_series={"Rate": "DGS2"})
    assert requested_series.digest(a) != requested_series.digest(b)
    assert GOODS
