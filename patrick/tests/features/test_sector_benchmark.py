"""I42 (200 idées, 2026-12-11) : benchmark sectoriel d'une cible alpha."""
from __future__ import annotations

import pytest


def test_sector_keyword_picks_the_sector_etf_of_a_us_stock(monkeypatch):
    """I42 (200 idées, 2026-12-11) : « secteur » -> ETF SPDR du secteur, enregistré comme un choix manuel (reproductible)."""
    from patrick.features import benchmark as bm

    monkeypatch.setattr(bm, "_sector_of", lambda symbol: {"JPM": "Financial Services", "AAPL": "Technology"}.get(symbol))
    choice = bm.resolve_benchmark("JPM", "secteur")
    assert (choice.symbol, choice.source) == ("XLF", "manual") and "Financial Services" in choice.reason
    assert bm.resolve_benchmark("aapl", "SECTOR").symbol == "XLK"
    with pytest.raises(bm.BenchmarkError, match="action américaine"):
        bm.resolve_benchmark("MC.PA", "secteur")
    with pytest.raises(bm.BenchmarkError, match="secteur inconnu"):
        bm.resolve_benchmark("ZZZZ", "secteur")
