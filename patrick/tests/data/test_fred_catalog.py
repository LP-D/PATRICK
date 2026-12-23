"""Catalogue FRED hors ligne (IM16)."""
from __future__ import annotations

import socket

from patrick.config import defaults as D
from patrick.data import fred_catalog
from patrick.webapp.i18n.analysis_data import DATA_STRINGS


def test_the_catalog_covers_the_pipeline_without_network_and_without_duplicates(monkeypatch):
    monkeypatch.setattr(socket, "socket", lambda *a, **k: (_ for _ in ()).throw(AssertionError("réseau")))
    rows = fred_catalog.catalog()
    ids = [r["id"] for r in rows]
    assert len(ids) == len(set(ids)) and {r["id"] for r in rows if r["trained"]} == set(D.DEFAULT_UNIVERSE_FRED_SERIES.values())
    assert all(r["first"] and r["name"] and f"dx_dom_{r['domain']}" in DATA_STRINGS for r in rows)
    assert all((r["delay"] is not None) for r in rows if r["trained"])


def test_the_catalog_never_adds_a_series_to_the_training_universe():
    assert not {row[0] for row in fred_catalog.OTHERS} & set(D.DEFAULT_UNIVERSE_FRED_SERIES.values())


def test_names_follow_the_language():
    fr, en = ({r["id"]: r["name"] for r in fred_catalog.catalog(lang)} for lang in ("fr", "en"))
    assert (fr["UNRATE"], en["UNRATE"]) == ("Taux de chômage US", "US unemployment rate") and fr["IQ"] != en["IQ"]
