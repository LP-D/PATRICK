"""Archive quotidienne des chaînes d'options (`data/option_chains.py`) ; aucun réseau."""
from __future__ import annotations

import datetime as dt

import pandas as pd
import pytest

from patrick.analysis import option_history
from patrick.core import paths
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
    assert first == {"saved": ["SPY"], "kept": [], "missing": ["KO", "RIEN"], "open": [], "partial": {}}
    path = oc.folder() / "SPY" / "2026-12-24.parquet"
    before = path.read_bytes()
    assert oc.snapshot(("SPY",), NOW + dt.timedelta(days=2), fetch)["kept"] == ["SPY"] and path.read_bytes() == before
    assert oc.available() == {"SPY": ["2026-12-24"]} and calls == ["SPY", "KO", "RIEN", "SPY"]


def test_a_session_still_running_is_not_frozen_and_the_night_writes_it():
    """DN2 : un lancement à la main en séance écrivait les prix du moment ; la nuit gardait ensuite ce fichier."""
    monday = dt.date(2026, 12, 21)
    during, night = dt.datetime(2026, 12, 21, 17, 0, tzinfo=dt.UTC), dt.datetime(2026, 12, 21, 22, 0, tzinfo=dt.UTC)
    chains = {during: _chain(0.01), night: _chain()}

    def fetch(symbol, now):
        return monday, chains[now]
    assert oc.snapshot(("SPY",), during, fetch)["open"] == ["SPY"] and oc.available() == {}
    assert oc.snapshot(("SPY",), night, fetch)["saved"] == ["SPY"]
    before = (oc.folder() / "SPY" / "2026-12-21.parquet").read_bytes()
    assert oc.snapshot(("SPY",), night, fetch)["kept"] == ["SPY"]
    assert (oc.folder() / "SPY" / "2026-12-21.parquet").read_bytes() == before


def test_one_failing_expiry_does_not_lose_the_others(monkeypatch):
    """DN3 : une échéance en erreur faisait perdre tout le titre, pour une séance qui ne se rattrape pas."""
    import types

    import yfinance as yf
    side = pd.DataFrame({"strike": [100.0], "bid": [1.0], "ask": [1.1]})
    broken: set[str] = {"2027-03-19"}

    class Ticker:
        options = ("2027-01-22", "2027-03-19")

        def __init__(self, symbol):
            pass

        def option_chain(self, expiry):
            if expiry in broken:
                raise RuntimeError("fournisseur en panne")
            return types.SimpleNamespace(underlying={"regularMarketPrice": 100.0, "regularMarketTime": NOW.timestamp()}, calls=side, puts=side)
    monkeypatch.setattr(yf, "Ticker", Ticker)
    done = oc.snapshot(("SPY",), NOW)
    assert done["saved"] == ["SPY"] and done["partial"] == {"SPY": ["2027-03-19"]}
    kept = oc.load("SPY", "2026-12-24")
    assert set(kept["expiry"]) == {"2027-01-22"} and kept.attrs["missing_expiries"] == ["2027-03-19"]
    broken.add("2027-01-22")
    assert oc.snapshot(("QQQ",), NOW)["missing"] == ["QQQ"]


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


def test_the_coverage_names_what_will_never_come_back():
    """DN15 : Noël (fermé) et le week-end ne comptent pas ; la dernière séance close se prend encore, elle n'est pas comptée."""
    now = dt.datetime(2026, 12, 30, 12, 0, tzinfo=dt.UTC)
    assert oc.coverage(now) == []
    for symbol in oc.DEFAULT_SYMBOLS:
        for day in ("2026-12-23", "2026-12-28") if symbol != "TLT" else ("2026-12-23",):
            path = oc.folder() / symbol / f"{day}.parquet"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
    assert oc.coverage(now) == [{"session": "2026-12-23", "missing": []}, {"session": "2026-12-24", "missing": list(oc.DEFAULT_SYMBOLS)},
                                {"session": "2026-12-28", "missing": ["TLT"]}]
    assert [d["session"] for d in oc.coverage(now, last=1)] == ["2026-12-28"]


def test_thirty_days_are_read_between_the_two_nearest_expiries():
    """DN18 : la variance totale s'interpole ; rien n'est prolongé hors des échéances archivées."""
    rows = [{"error": None, "days": d, "atm": v, "skew": s} for d, v, s in ((20, 0.30, 0.02), (40, 0.20, None), (60, 0.20, 0.06))] + [{"error": "vide"}]
    got = option_history.at_days(rows)
    assert got["vol"] == pytest.approx(((0.09 * 20 + 0.04 * 40) / 2 / 30) ** 0.5) and got["skew"] == pytest.approx(0.03)
    assert option_history.at_days(rows, 10) == {"vol": None, "skew": None} == option_history.at_days([])


def test_one_line_per_session_computed_once_and_the_archive_untouched(monkeypatch):
    monkeypatch.setattr(oc, "bar_is_final", lambda *a: True)
    for day in (DAY, dt.date(2026, 12, 23)):
        oc.snapshot(("SPY",), NOW, lambda s, n, day=day: (day, _chain()))
    before = {p: p.read_bytes() for p in oc.folder().rglob("*.parquet")}
    first = option_history.series("SPY")
    assert [r["session"] for r in first] == ["2026-12-23", "2026-12-24"] and first[1]["spot"] == 100
    assert first[1]["vol"] == pytest.approx(0.2, abs=0.002)
    with monkeypatch.context() as m:
        m.setattr(oc, "load", lambda *a: pytest.fail("déjà calculée"))
        assert option_history.series("SPY") == first
    kept = next((paths.cache_dir() / "option_daily").glob("*.json"))
    kept.write_text("{abîmé", encoding="utf-8")
    assert option_history.series("SPY") == first and {p: p.read_bytes() for p in oc.folder().rglob("*.parquet")} == before
