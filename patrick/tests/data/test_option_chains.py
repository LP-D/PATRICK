"""Archive quotidienne des chaînes d'options (`data/option_chains.py`) ; aucun réseau."""
from __future__ import annotations

import datetime as dt

import pandas as pd
import pytest

from patrick.data import option_chains as oc
from patrick.econometrics import option_pricing, option_smile

NOW = dt.datetime(2026, 12, 24, 22, 0, tzinfo=dt.UTC)
DAY = dt.date(2026, 12, 24)


def _chain(bid_gap: float = 0.0005) -> pd.DataFrame:
    rows = []
    for expiry in ("2027-01-22", "2027-03-19"):
        years = (dt.date.fromisoformat(expiry) - DAY).days / 365
        for strike in range(80, 125, 5):
            for kind in "CP":
                p = option_pricing.price(kind, 100, strike, years, 0.2, 0.03)["price"]
                rows.append({"strike": float(strike), "bid": max(p - bid_gap, 0.0), "ask": p + bid_gap, "last": p, "yahoo_iv": 0.2, "volume": 1.0,
                             "open_interest": 1.0, "last_trade": pd.Timestamp(NOW), "type": kind, "expiry": expiry, "spot": 100.0})
    return pd.DataFrame(rows)


def test_one_file_per_symbol_and_session_never_rewritten():
    calls = []

    def fetch(symbol, now):
        calls.append(symbol)
        if symbol == "KO":
            raise RuntimeError("fournisseur en panne")
        return None if symbol == "RIEN" else (DAY, _chain())
    first = oc.snapshot(("SPY", "KO", "RIEN"), NOW, fetch)
    assert first == {"saved": ["SPY"], "kept": [], "missing": ["KO", "RIEN"]}
    path = oc.folder() / "SPY" / "2026-12-24.parquet"
    before = path.read_bytes()
    assert oc.snapshot(("SPY",), NOW + dt.timedelta(days=2), fetch)["kept"] == ["SPY"] and path.read_bytes() == before
    assert oc.available() == {"SPY": ["2026-12-24"]} and calls == ["SPY", "KO", "RIEN", "SPY"]


def test_one_expiry_per_target_length_and_never_the_same_day():
    listed = [(DAY + dt.timedelta(days=d)).isoformat() for d in range(0, 800, 7)]
    kept = oc.pick_expiries(listed, DAY)
    assert DAY.isoformat() not in kept and len(kept) == len(oc.TARGET_DAYS) and kept == sorted(kept)
    assert oc.pick_expiries([], DAY) == [] and oc.pick_expiries([listed[1]], DAY) == [listed[1]]


def test_the_archive_gives_back_the_volatility_it_was_priced_with():
    oc.snapshot(("SPY",), NOW, lambda s, n: (DAY, _chain()))
    chain = oc.quoted(oc.load("SPY", "2026-12-24"), "2026-12-24")
    for maturity, part in chain.groupby("maturity"):
        sm = option_smile.smile(part)
        assert sm["forward"] == pytest.approx(100 * 2.718281828 ** (0.03 * maturity), rel=1e-3)
        assert (sm["w"] / maturity) ** 0.5 == pytest.approx([0.2] * len(sm["w"]), abs=0.004)


def test_an_option_without_a_buyer_is_archived_but_not_read():
    chain = _chain()
    before = len(oc.quoted(chain, "2026-12-24"))
    chain.loc[chain.index[-1], "bid"] = 0.0
    assert len(oc.quoted(chain, "2026-12-24")) == before - 1


def test_the_session_is_a_date_never_a_path():
    with pytest.raises(ValueError):
        oc.load("SPY", "../../secret")
