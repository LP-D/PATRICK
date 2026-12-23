"""Lecture limitée aux colonnes demandées (OP12) : mêmes valeurs, mêmes métadonnées, moins de décodage."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.data.store import DataStore


@pytest.fixture
def store(tmp_path):
    rng = np.random.default_rng(0)
    df = pd.DataFrame(rng.normal(100, 1, (50, 4)), index=pd.bdate_range("2024-01-01", periods=50), columns=["SPY", "IDX_GSPC", "Close", "X"])
    df.iloc[3, 1] = np.nan
    s = DataStore(root=str(tmp_path / "s"))
    s.save("raw_^GSPC", df)
    s.save("raw_ZZ", df)
    s.save("raw_YY", df[["SPY", "X"]])
    return s


def test_selected_columns_are_the_same_as_in_the_full_table(store):
    full, part = store.load("raw_^GSPC"), store.load("raw_^GSPC", columns=["X", "SPY"])
    pd.testing.assert_frame_equal(part, full[["X", "SPY"]])
    assert part.attrs == full.attrs


def test_the_price_is_the_symbol_column_then_close_then_the_first(store):
    pd.testing.assert_series_equal(store.load_price("^GSPC"), store.load("raw_^GSPC")["IDX_GSPC"].dropna())
    assert store.load_price("ZZ").name == "Close" and store.load_price("YY").name == "SPY"
    with pytest.raises(FileNotFoundError):
        store.load_price("ABSENT")
