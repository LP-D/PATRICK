"""Lot Yahoo limité aux barres récentes, avec recouvrement (OP10) : le tableau est celui d'un téléchargement complet."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.data.sources import yfinance_source as yfs

START = "2000-01-01"
TICKERS = ["^VIX", "SPY", "BTC-USD"]


class Yahoo:
    """Fournisseur simulé : `prices` est ce qu'il sert aujourd'hui ; `calls` garde (séries, début)."""

    def __init__(self):
        rng, end = np.random.default_rng(0), pd.Timestamp.today().normalize()
        self.calls = []
        self.prices = {t: pd.Series(100 * np.cumprod(1 + rng.normal(0, 0.01, len(d))), index=d) for t, d in (
            ("^VIX", pd.bdate_range("2015-01-01", end)), ("SPY", pd.bdate_range("2015-01-01", end)), ("BTC-USD", pd.date_range("2015-01-01", end)))}

    def __call__(self, tickers, start):
        self.calls.append((sorted(tickers), start))
        close = pd.concat({t: self.prices[t].loc[start:] for t in sorted(tickers)}, axis=1)
        return pd.concat({"Close": close}, axis=1)

    def full(self):
        return yfs._full_batch(TICKERS, START)


@pytest.fixture
def yahoo(monkeypatch, tmp_path):
    monkeypatch.setenv("PATRICK_CACHE_ROOT", str(tmp_path / "cache"))
    y = Yahoo()
    monkeypatch.setattr(yfs, "_yahoo", y)
    yfs.download_batch(TICKERS, START)
    y.calls.clear()
    return y


def _same(yahoo):
    got = yfs.download_batch(TICKERS, START)
    calls = list(yahoo.calls)
    pd.testing.assert_frame_equal(got, yahoo.full(), check_freq=False, check_names=False, rtol=0, atol=0)
    return calls


def test_only_recent_bars_are_asked_and_the_table_is_the_full_one(yahoo):
    [(asked, start)] = _same(yahoo)
    assert asked == sorted(TICKERS) and pd.Timestamp(start) > pd.Timestamp.today() - pd.Timedelta(days=60)


def test_a_new_bar_and_a_revised_last_bar_are_taken(yahoo):
    s = yahoo.prices["SPY"]
    s.iloc[-1] *= 1.01
    yahoo.prices["SPY"] = pd.concat([s, pd.Series([123.0], index=[s.index[-1] + pd.Timedelta(days=1)])])
    assert len(_same(yahoo)) == 1


def test_a_dividend_downloads_that_series_again_in_full(yahoo):
    yahoo.prices["SPY"].iloc[:-5] *= 0.99
    assert _same(yahoo)[1:] == [(["SPY"], START)]
    yahoo.calls.clear()
    assert len(_same(yahoo)) == 1                                            # la nouvelle copie sert ensuite


def test_a_removed_bar_or_a_truncated_series_is_downloaded_in_full(yahoo):
    yahoo.prices["SPY"] = yahoo.prices["SPY"].drop(yahoo.prices["SPY"].index[-8])
    yahoo.prices["^VIX"] = yahoo.prices["^VIX"].iloc[-1:]
    assert _same(yahoo)[1:] == [(["SPY", "^VIX"], START)]


def test_an_old_copy_is_not_used(yahoo, monkeypatch):
    monkeypatch.setattr(yfs, "COPY_MAX_AGE_DAYS", 0)
    assert _same(yahoo) == [(sorted(TICKERS), START)]


def test_a_short_request_goes_straight_to_the_provider(yahoo):
    recent = str((pd.Timestamp.today() - pd.Timedelta(days=30)).date())
    yfs.download_batch(["SPY"], recent)
    assert yahoo.calls == [(["SPY"], recent)]
