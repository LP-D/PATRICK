"""Description d'un instrument sur sa fiche (`webapp/instrument_profile.py`, `/fragments/instrument-profile/{symbole}`)."""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from patrick.webapp import instrument_profile as ip
from patrick.webapp import instruments
from patrick.webapp.app import app


@pytest.fixture
def store(tmp_path, monkeypatch):
    path = tmp_path / "instrument_profiles.json"
    monkeypatch.setattr(ip, "_path", lambda: path)
    return path


@pytest.fixture
def client(store):
    return TestClient(app, base_url="http://127.0.0.1:8000")


def test_a_london_market_cap_is_in_pounds_although_the_quote_is_in_pence():
    assert ip.compact_amount(213_527_298_048, "GBp", "fr") == "214 Md GBP"
    assert ip.compact_amount(3_520e9, "USD", "en") == "3,520 bn USD"
    assert ip.compact_amount(45e6, "EUR", "fr") == "45,0 M EUR"
    assert ip.compact_amount(None, "USD", "fr") is None and ip.compact_amount(-1, "USD", "fr") is None


def test_facts_are_kept_and_an_old_answer_survives_a_silent_provider(store, monkeypatch):
    monkeypatch.setattr(instruments, "lookup_enabled", lambda: True)
    calls = []

    def fetch(symbol):
        calls.append(symbol)
        return {"sector": "Technology", "country": "", "secret": "x"}

    first = ip.facts("AAPL", fetch=fetch)
    assert first["sector"] == "Technology" and "secret" not in first and "country" not in first
    assert ip.facts("AAPL", fetch=fetch) == first and calls == ["AAPL"]            # relu sur disque
    store.write_text(json.dumps({"AAPL": {**first, "fetched": "2020-01-01"}}), encoding="utf-8")
    assert ip.facts("AAPL", fetch=lambda s: {})["sector"] == "Technology"          # périmé, mais Yahoo ne répond pas


def test_no_request_leaves_when_lookups_are_off(store, monkeypatch):
    monkeypatch.setattr(instruments, "lookup_enabled", lambda: False)
    assert ip.facts("AAPL", fetch=lambda s: pytest.fail("appel réseau")) == {}


def test_the_summary_is_cut_between_sentences():
    text = "Apple makes phones. " * 40
    lead, rest = ip.split_summary(text)
    assert len(lead) <= ip.LEAD_CHARS and lead.endswith(".") and f"{lead} {rest}" == text.strip()
    assert ip.split_summary(None) == ("", "")


def test_the_fragment_escapes_what_yahoo_says_and_refuses_unknown_symbols(client, store):
    store.write_text(json.dumps({"AAPL": {
        "fetched": ip.utc_today().isoformat(), "sector": "Technology", "industry": "<script>alert(1)</script>", "website": "javascript:alert(1)",
        "longBusinessSummary": "Makes <b>phones</b>."}}), encoding="utf-8")
    html = client.get("/fragments/instrument-profile/AAPL").text
    assert "Technologie" in html and "<script>alert" not in html and "<b>phones" not in html and "javascript:" not in html
    assert client.get("/fragments/instrument-profile/NIMPORTE").status_code == 404


@pytest.mark.parametrize("symbol", ["^GSPC", "^VIX", "GC=F", "EURUSD=X", "BTC-USD", "XLK"])
def test_every_kind_has_its_label(client, symbol):
    response = client.get(f"/fragments/instrument-profile/{symbol}")
    assert response.status_code == 200 and "ip_" not in response.text


def test_the_asset_page_loads_the_description_apart(client):
    assert "/fragments/instrument-profile/AAPL" in client.get("/targets/AAPL").text


def test_derived_labels_describe_their_asset_and_macro_series_have_no_block():
    assert ip.profile_symbol("AAPL__val") == "AAPL" and ip.profile_symbol("AAPL") == "AAPL"
    assert ip.profile_symbol("NFCI") is None and ip.profile_symbol("NIMPORTE") is None
