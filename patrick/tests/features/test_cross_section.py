"""I29 (200 idées, 2026-12-11) : rang de la cible parmi ses pairs de même classe d'actifs."""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.features import cross_section


def _raw(n=400, seed=0):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2020-01-01", periods=n)
    names = ["AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "TSLA"]
    drift = {"AAPL": 0.004, "TSLA": -0.004}                                 # AAPL monte toujours plus que ses pairs, TSLA moins
    data = {s: 100 * np.exp(np.cumsum(drift.get(s, 0.0) + rng.normal(0, 0.01, n))) for s in names}
    data["BTC-USD"] = 100 * np.exp(np.cumsum(rng.normal(0, 0.03, n)))      # autre classe d'actifs : jamais un pair
    return pd.DataFrame(data, index=idx), names


def test_the_rank_says_where_the_target_stands_among_its_peers():
    raw, names = _raw()
    top = cross_section.build_cross_section_features(raw, "AAPL", names + ["BTC-USD"])
    low = cross_section.build_cross_section_features(raw, "TSLA", names)
    col = "AAPL_xsec_mom_63d_rank"
    assert col in top.columns and top[col].dropna().iloc[-100:].mean() > 0.9
    assert low["TSLA_xsec_mom_63d_rank"].dropna().iloc[-100:].mean() < 0.2
    assert top.columns.str.startswith("AAPL_xsec_").all()
    assert "BTC-USD" not in cross_section.peer_columns("AAPL", names + ["BTC-USD"], raw.columns)


def test_causal_and_needs_enough_peers():
    raw, names = _raw()
    full = cross_section.build_cross_section_features(raw, "AAPL", names)
    cut = cross_section.build_cross_section_features(raw.iloc[:300], "AAPL", names)
    pd.testing.assert_frame_equal(full.iloc[:300], cut)
    few = cross_section.build_cross_section_features(raw[["AAPL", "MSFT", "NVDA"]], "AAPL", ["AAPL", "MSFT", "NVDA"])
    assert few.empty
    assert cross_section.cross_section_dependencies("AAPL_xsec_mom_21d_rank", raw.columns) == frozenset(raw.columns)
