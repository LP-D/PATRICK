"""Erreurs, reprises et téléchargement unique des fournisseurs (AM16, CO17, AM17, CO18). Aucun accès réseau."""
from __future__ import annotations

import threading
import time
import traceback

import pandas as pd
import pytest
import requests

from patrick.data import alfred
from patrick.data.sources import cftc_source, fred_source, net, yfinance_source
from patrick.storage.cache_manager import LocalCache

KEY = "0123456789abcdef0123456789abcdef"
LONG_URL = f"https://api.stlouisfed.org/fred/series/observations?series_id=DGS10&api_key={KEY}&file_type=json"


class Reply:
    def __init__(self, status=200, payload=None, headers=None):
        self.status_code, self._payload, self.headers = status, payload or {}, headers or {}

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} Client Error for url: {LONG_URL}", response=self)


class Session:
    def __init__(self, *replies):
        self.replies, self.calls = list(replies), 0

    def get(self, url, params=None, timeout=None):
        self.calls += 1
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, Exception):
            raise reply
        return reply


@pytest.fixture(autouse=True)
def waits(monkeypatch):
    out = []
    monkeypatch.setattr(net.time, "sleep", out.append)
    net._waited.clear()
    yield out
    net._waited.clear()


@pytest.mark.parametrize("text", [
    f"400 Client Error for url: {LONG_URL}",
    f"HTTPSConnectionPool(host='api.stlouisfed.org', port=443): Max retries exceeded with url: /fred/series?api_key={KEY}&x=1 (Caused by X)",
    f"{{'api_key': '{KEY}'}}",
])
def test_a_message_never_carries_the_address_nor_the_key(text):
    cleaned = net.safe_text(text, limit=10_000)
    assert KEY not in cleaned and "series_id" not in cleaned and "file_type" not in cleaned


@pytest.mark.parametrize("reply", [requests.ConnectionError(f"Max retries exceeded with url: /x?api_key={KEY}"), Reply(400), Reply(500)])
def test_a_failed_fred_target_leaks_nothing_even_in_the_traceback(monkeypatch, reply):
    """L'erreur d'une cible FRED remonte hors de l'ingestion et finit dans le journal du run."""
    monkeypatch.setattr(fred_source.requests, "get", Session(reply).get)
    monkeypatch.setenv(fred_source.FRED_API_KEY_ENV, KEY)
    with pytest.raises(requests.RequestException) as caught:
        alfred.alfred_series("DGS10", "2020-01-01")
    trace = "".join(traceback.format_exception(caught.value))
    assert KEY not in trace.replace(f'"{KEY}"', "") and "series_id=" not in trace


def test_the_response_stays_on_the_rewritten_error():
    with pytest.raises(requests.HTTPError) as caught:
        net.get_json(LONG_URL, {}, session=Session(Reply(400, {"error_message": "Bad Request."})))
    assert caught.value.response.status_code == 400


def test_a_refused_key_is_not_a_missing_series(monkeypatch):
    refused = Reply(400, {"error_message": "Bad Request.  The value for variable api_key is not registered."})
    gone = Reply(400, {"error_message": "Bad Request.  The series does not exist."})
    monkeypatch.setenv(fred_source.FRED_API_KEY_ENV, KEY)
    for reply, reason in ((gone, "fred_absent_ou_discontinue"), (refused, "fred_panne_reseau"),
                          (requests.ConnectionError("down"), "fred_panne_reseau")):
        for first_release in (True, False):
            monkeypatch.setattr(fred_source.requests, "get", Session(reply).get)
            issues: list = []
            fred_source.download_fred_universe({"X": "XX"}, "2020-01-01", issues=issues, first_release=first_release)
            assert [i.reason for i in issues] == [reason], (reply, first_release)


def test_a_missing_series_is_recognised_without_a_key(monkeypatch):
    monkeypatch.delenv(fred_source.FRED_API_KEY_ENV, raising=False)
    for message, reason in (("Unable to read URL: https://fred.stlouisfed.org/graph/fredgraph.csv?id=XX\nResponse Text:\n404 - Not Found",
                             "fred_absent_ou_discontinue"), ("Read timed out", "fred_panne_reseau")):
        def broken(*args, message=message, **kwargs):
            raise OSError(message)
        monkeypatch.setattr(fred_source.web, "DataReader", broken)
        issues: list = []
        fred_source.download_fred_universe({"X": "XX"}, "2020-01-01", issues=issues)
        assert [i.reason for i in issues] == [reason]


def test_a_short_outage_is_retried_with_growing_waits(waits):
    session = Session(requests.ReadTimeout("slow"), Reply(503), Reply(200, {"ok": 1}))
    assert net.get_json(LONG_URL, {}, session=session) == {"ok": 1}
    assert session.calls == 3 and len(waits) == 2 and waits[1] > waits[0] >= net.BASE_DELAY_S


def test_a_definitive_refusal_is_not_retried(waits):
    session = Session(Reply(400))
    with pytest.raises(requests.HTTPError):
        net.get_json(LONG_URL, {}, session=session)
    assert session.calls == 1 and waits == []


def test_the_wait_asked_by_the_provider_is_followed_up_to_a_cap(waits):
    net.get_json(LONG_URL, {}, session=Session(Reply(429, headers={"Retry-After": "7"}), Reply(200)))
    net.get_json(LONG_URL, {}, session=Session(Reply(429, headers={"Retry-After": "3600"}), Reply(200)))
    assert waits == [7.0, net.MAX_DELAY_S]


def test_a_long_outage_does_not_make_every_series_wait(waits):
    """100 séries pendant une panne : le total des attentes est borné, chaque série est quand même essayée."""
    session = Session(Reply(503))
    for _ in range(100):
        with pytest.raises(requests.HTTPError):
            net.get_json(LONG_URL, {}, session=session)
    assert sum(waits) <= net.WAIT_BUDGET_S and session.calls >= 100


def test_the_cftc_report_uses_the_same_retries(waits):
    row = {"report_date_as_yyyy_mm_dd": "2026-12-15", "open_interest_all": "10", "noncomm_positions_long_all": "4", "noncomm_positions_short_all": "3"}
    df = cftc_source.cot_report("088691", session=Session(Reply(503), Reply(200, [row])))
    assert len(df) == 1 and len(waits) == 1


# ------------------------------------------------------------------------------------------------ un seul téléchargement
def _together(work, n=4):
    out, barrier = [None] * n, threading.Barrier(n)

    def run(i):
        barrier.wait()
        out[i] = work()
    threads = [threading.Thread(target=run, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    return out


@pytest.fixture
def slow_yahoo(monkeypatch):
    real_sleep, calls = threading.Event().wait, []

    def download(ticker, start=None, **kwargs):
        calls.append(ticker)
        real_sleep(0.4)
        idx = pd.bdate_range("2020-01-01", periods=300)
        return pd.DataFrame({c: 1.0 + len(calls) for c in ("Open", "High", "Low", "Close")}, index=idx)
    monkeypatch.setattr(yfinance_source.yf, "download", download)
    monkeypatch.setattr(net.time, "sleep", lambda s: real_sleep(s))
    return calls


@pytest.mark.parametrize("fresh", [False, True])
@pytest.mark.parametrize("name", ["download_one", "download_ohlc"])
def test_passes_asking_for_the_same_series_together_download_it_once(slow_yahoo, name, fresh):
    got = _together(lambda: getattr(yfinance_source, name)("AAA", "2020-01-01", fresh=fresh))
    assert slow_yahoo == ["AAA"] and all(len(g) == 300 for g in got)


def test_a_fresh_request_never_takes_a_copy_written_before_it(slow_yahoo):
    yfinance_source.download_one("AAA", "2020-01-01")
    time.sleep(0.05)
    s = yfinance_source.download_one("AAA", "2020-01-01", fresh=True)
    assert len(slow_yahoo) == 2 and s.iloc[-1] == 3.0


def test_a_stuck_download_does_not_block_the_others(slow_yahoo, monkeypatch):
    monkeypatch.setattr(net, "FLIGHT_TIMEOUT_S", 0.0)
    with net.single_flight("series_AAA_2020-01-01"):
        assert yfinance_source.download_one("AAA", "2020-01-01") is not None


def test_a_torn_alfred_copy_is_downloaded_again(tmp_path):
    cache = LocalCache(str(tmp_path / "c"))
    cache.save_json("alfred_M", {"start": "2020-01-01"})
    cache._file("alfred_M", ".json").write_text('{"start": "20', encoding="utf-8")
    ok = Reply(200, {"vintage_dates": [], "observations": [{"date": "2020-01-01", "value": "1"}]})
    _, current, _ = alfred.load_series_data("M", "2020-01-01", KEY, cache=cache, session=Session(ok))
    assert len(current) == 1
