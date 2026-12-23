"""Journal des révisions (IM19) et quarantaine des barres aberrantes (IM20)."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from conftest import OLD_ENOUGH_START
from test_history_repair import GOODS, Provider

from patrick.config.schema import DataQualityConfig, ObjectiveConfig, UniverseConfig
from patrick.data import ingest as ingest_module
from patrick.data import quarantine, revisions
from patrick.data.sources import fred_source, yfinance_source
from patrick.data.store import DataStore, _content_hash

DAYS = pd.bdate_range("2024-01-01", periods=300)


def _closes(n=300):
    return pd.Series(100 * np.cumprod(1 + np.random.default_rng(3).normal(0, 0.01, n)), index=DAYS[:n], name="TEST")


def _journal(tmp_path, before, after, key="raw_TEST"):
    store = DataStore(root=str(tmp_path / "s"))
    store.save(key, before.to_frame())
    store.save(key, after.to_frame())
    return revisions.journal(store)


# ------------------------------------------------------------------------------------------------ révisions
def test_a_rewritten_bar_is_dated_and_measured(tmp_path):
    after = _closes()
    after.iloc[50] *= 1.05
    [event] = _journal(tmp_path, _closes(299), after)
    assert (event["kind"], event["n"], event["first"]) == ("barres", 1, str(DAYS[50].date()))
    assert event["max_rel"] == pytest.approx(0.05) and event["bars"][0][0] == str(DAYS[50].date())


def test_a_dividend_is_one_event_not_thousands_of_bars(tmp_path):
    after = _closes()
    after.iloc[:280] *= 0.99
    [event] = _journal(tmp_path, _closes(299), after)
    assert event["kind"] == "reajustement" and event["factor"] == pytest.approx(0.99) and event["last"] == str(DAYS[279].date())
    assert "bars" not in event


def test_new_bars_noise_and_the_provisional_last_bar_are_not_revisions(tmp_path):
    after = _closes() * (1 + 1e-6)
    after.iloc[298] *= 1.02                                 # dernière barre de l'ancienne version, prise en séance
    assert _journal(tmp_path, _closes(299), after) == []


def test_an_index_is_followed_under_its_column_name(tmp_path):
    after = _closes().rename("IDX_GSPC")
    after.iloc[50] *= 1.05
    assert len(_journal(tmp_path, _closes(299).rename("IDX_GSPC"), after, key="raw_^GSPC")) == 1


def test_the_journal_never_breaks_a_save(tmp_path, monkeypatch):
    monkeypatch.setattr(revisions, "record", lambda *a, **k: (_ for _ in ()).throw(OSError("disque plein")))
    after = _closes()
    after.iloc[50] *= 1.05
    assert _journal(tmp_path, _closes(299), after) == []


# ------------------------------------------------------------------------------------------------ quarantaine
def test_a_spike_is_one_bar_and_a_split_is_a_break():
    spike = _closes()
    spike.iloc[100] *= 10
    split = _closes()
    split.iloc[100:] /= 10
    assert [(b["date"], b["kind"]) for b in quarantine.find(spike, 40)] == [(str(DAYS[100].date()), quarantine.SPIKE)]
    assert [(b["date"], b["kind"]) for b in quarantine.find(split, 40)] == [(str(DAYS[100].date()), quarantine.BREAK)]
    assert quarantine.find(_closes(), 40) == []


@pytest.fixture
def market(tmp_path, monkeypatch):
    provider = Provider()
    bad = {"day": 400, "factor": 50.0, "symbols": ["GOOD2"]}

    def download(tickers, *args, **kwargs):
        df = provider.download(tickers, *args, **kwargs)
        for symbol in bad["symbols"]:
            column = ("Close", symbol) if isinstance(tickers, list) else "Close"
            if (isinstance(tickers, list) and symbol in tickers) or tickers == symbol:
                df.iloc[bad["day"], df.columns.get_loc(column)] *= bad["factor"]
        return df
    monkeypatch.setattr(yfinance_source.yf, "download", download)
    monkeypatch.setattr(yfinance_source.LocalCache, "load_dataframe", lambda *a, **k: None)
    monkeypatch.delenv(fred_source.FRED_API_KEY_ENV, raising=False)

    def ingest(name="s"):
        store = DataStore(root=str(tmp_path / name))
        return store, ingest_module.ingest(ObjectiveConfig(target_symbol="GOOD1"), UniverseConfig(yf_tickers=GOODS[1:], start_date=OLD_ENOUGH_START),
                                           store=store, force=True, data_quality=DataQualityConfig())
    return ingest, bad


def test_a_reported_bar_changes_nothing_until_someone_decides(market, monkeypatch):
    ingest, _ = market
    store, first = ingest()
    [bar] = quarantine.bars(store)
    assert (bar["symbol"], bar["status"], bar["kind"]) == ("GOOD2", quarantine.PENDING, quarantine.SPIKE)
    assert "GOOD2" not in first.columns                      # déjà écartée par la porte de qualité, comme avant
    monkeypatch.setattr(quarantine, "report", lambda *a: None)
    _, without = ingest("autre")
    assert _content_hash(first) == _content_hash(without)
    quarantine.decide(store, "GOOD2", bar["date"], quarantine.KEPT)
    assert _content_hash(ingest()[1]) == _content_hash(first)


def test_a_rejected_bar_brings_the_series_back_without_it(market):
    ingest, bad = market
    store, _ = ingest()
    [bar] = quarantine.bars(store)
    quarantine.decide(store, "GOOD2", bar["date"], quarantine.REJECTED)
    _, df = ingest()
    day = pd.Timestamp(bar["date"])
    assert df["GOOD2"].loc[day] == df["GOOD2"].shift().loc[day]
    bad["factor"] = 1.0                                      # le fournisseur a corrigé : son cours est repris
    _, fixed = ingest()
    assert fixed["GOOD2"].loc[day] != fixed["GOOD2"].shift().loc[day]


def test_a_rejected_target_bar_is_not_a_session_any_more(market):
    ingest, bad = market
    bad["symbols"] = ["GOOD1"]
    store, before = ingest()
    [bar] = quarantine.bars(store)
    assert bar["symbol"] == "GOOD1"
    quarantine.decide(store, "GOOD1", bar["date"], quarantine.REJECTED)
    _, after = ingest()
    day = pd.Timestamp(bar["date"])
    assert before["GOOD1"].loc[day] > 1000 and after["GOOD1"].loc[day] < 1000


def test_a_decision_survives_the_next_detection_and_a_break_cannot_be_rejected(tmp_path):
    store = DataStore(root=str(tmp_path / "s"))
    s = _closes()
    s.iloc[100:] /= 10
    quarantine.report(store, {"TEST": quarantine.find(s, 40)})
    day = quarantine.bars(store)[0]["date"]
    with pytest.raises(ValueError):
        quarantine.decide(store, "TEST", day, quarantine.REJECTED)
    quarantine.decide(store, "TEST", day, quarantine.KEPT)
    quarantine.report(store, {"TEST": quarantine.find(s, 40)})
    assert quarantine.bars(store)[0]["status"] == quarantine.KEPT
    with pytest.raises(KeyError):
        quarantine.decide(store, "TEST", "2020-01-01", quarantine.KEPT)
