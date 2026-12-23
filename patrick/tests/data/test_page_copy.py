"""RA9 : une page affiche tout de suite sa copie de moins de 7 jours et l'actualise en arrière-plan ; l'ingestion n'y passe jamais."""
from __future__ import annotations

import json
import threading
from datetime import timedelta

import pandas as pd
import pytest

from patrick.core.clock import utc_now
from patrick.data.sources import page_copy, yfinance_source
from patrick.storage.cache_manager import LocalCache
from patrick.webapp import market_data

START = "2020-01-01"


def _frame(n=300, value=1.0):
    return pd.DataFrame({c: value for c in ("Open", "High", "Low", "Close")}, index=pd.bdate_range(START, periods=n))


def _age(key: str, days: float) -> None:
    path = LocalCache()._meta_path(key)
    meta = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({**meta, "updated_at": (utc_now() - timedelta(days=days)).isoformat()}), encoding="utf-8")


def _join() -> None:
    for t in threading.enumerate():
        if t.name.startswith("page-refresh-"):
            t.join(20)


@pytest.fixture
def yahoo(monkeypatch):
    monkeypatch.setenv(page_copy.ENV_SWITCH, "1")
    state = {"frame": _frame(), "calls": 0, "gate": threading.Event()}
    state["gate"].set()

    def download(ticker, start=None, **kwargs):
        state["gate"].wait(20)
        state["calls"] += 1
        return state["frame"]
    monkeypatch.setattr(yfinance_source.yf, "download", download)
    yield state
    state["gate"].set()
    _join()


@pytest.mark.parametrize(("read", "key"), [(page_copy.yahoo_series, f"series_AAA_{START}"), (page_copy.yahoo_ohlc, f"ohlc_AAA_{START}")])
def test_an_old_copy_is_served_at_once_then_refreshed(yahoo, read, key):
    read("AAA", START)
    _age(key, 3)
    yahoo["frame"] = _frame(301, 2.0)
    yahoo["gate"].clear()                                            # le fournisseur ne répond pas encore
    assert len(read("AAA", START)) == 300
    yahoo["gate"].set()
    _join()
    assert len(read("AAA", START)) == 301 and yahoo["calls"] == 2


def test_a_recent_copy_starts_nothing(yahoo):
    page_copy.yahoo_series("AAA", START)
    page_copy.yahoo_series("AAA", START)
    _join()
    assert yahoo["calls"] == 1


def test_a_truncated_answer_never_replaces_the_history(yahoo):
    page_copy.yahoo_series("AAA", START)
    _age(f"series_AAA_{START}", 3)
    yahoo["frame"] = _frame(1)
    page_copy.yahoo_series("AAA", START)
    _join()
    assert len(LocalCache().load_dataframe(f"series_AAA_{START}")) == 300


def test_a_copy_older_than_a_week_is_downloaded_first(yahoo):
    page_copy.yahoo_series("AAA", START)
    _age(f"series_AAA_{START}", 8)
    yahoo["frame"] = _frame(301)
    assert len(page_copy.yahoo_series("AAA", START)) == 301


def test_a_forced_target_never_comes_from_the_copy(yahoo):
    page_copy.yahoo_series("AAA", START)
    yahoo["frame"] = _frame(301, 2.0)
    yfinance_source.request_fresh("AAA", START)
    assert len(yfinance_source.download_target("AAA", START)) == 301


def test_the_macro_page_does_not_wait_for_fred(monkeypatch):
    monkeypatch.setenv(page_copy.ENV_SWITCH, "1")
    monkeypatch.delenv(market_data.FRED_API_KEY_ENV, raising=False)
    answers = [[1.0, 2.0], [1.0, 2.0, 3.0]]

    def reader(symbol, source, start, end):
        values = answers.pop(0)
        return pd.DataFrame({symbol: values}, index=pd.date_range("2026-12-01", periods=len(values)))
    monkeypatch.setattr(market_data.web, "DataReader", reader)
    market_data._fred_cache.clear()
    market_data.price_history("DGS10", "fred", "1y")
    market_data._fred_cache.clear()
    _age("fred_hist_DGS10_1y", 3)
    assert market_data.price_history("DGS10", "fred", "1y")["closes"] == [1.0, 2.0]
    _join()
    # une copie ancienne n'est pas retenue 30 minutes en mémoire : la suivante est la neuve
    assert market_data.price_history("DGS10", "fred", "1y")["closes"] == [1.0, 2.0, 3.0]


def test_the_asset_page_reads_its_yahoo_copy(monkeypatch):
    monkeypatch.setenv(page_copy.ENV_SWITCH, "1")
    frames = [_frame(5).assign(Volume=10), _frame(6).assign(Volume=10)]

    class Ticker:
        def __init__(self, symbol):
            pass

        def history(self, period=None, interval=None):
            return frames.pop(0)
    monkeypatch.setattr(market_data.yf, "Ticker", Ticker)
    market_data.price_history("^ZZZ", "yfinance", "1mo")
    _age(market_data.yahoo_copy_key("^ZZZ", "1mo"), 2)
    out = market_data.price_history("^ZZZ", "yfinance", "1mo")
    assert len(out["closes"]) == 5 and out["volumes"] == [10] * 5
    _join()
    assert len(market_data.price_history("^ZZZ", "yfinance", "1mo")["closes"]) == 6
