"""QT46 : dérive après annonce selon la surprise et la liquidité, coûts compris, sans regard vers l'avenir."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.earnings.studies import liquidity_drift as ld


def _events(vols, start="2024-01-01", currency="USD"):
    days = pd.bdate_range(start, periods=len(vols))
    return pd.DataFrame({"symbol": [f"S{i % 8}" for i in range(len(vols))], "day0": days, "dollar_vol": vols, "currency": currency})


def test_the_class_uses_only_what_was_known_that_day():
    rng = np.random.default_rng(0)
    df = _events(rng.lognormal(10, 1, 60))
    whole = ld.liquidity_class(df)
    assert whole.iloc[:ld.MIN_PEERS - 1].isna().all() and whole.iloc[ld.MIN_PEERS:].notna().all()
    pd.testing.assert_series_equal(ld.liquidity_class(df.iloc[:30]), whole.iloc[:30])
    later = df.copy()
    later.loc[40:, "dollar_vol"] *= 1000
    pd.testing.assert_series_equal(ld.liquidity_class(later).iloc[:40], whole.iloc[:40])


def test_volumes_of_different_currencies_are_never_compared():
    both = pd.concat([_events([1.0] * 8), _events([1e6] * 8, currency="GBp").assign(symbol=[f"L{i}" for i in range(8)])], ignore_index=True)
    assert ld.liquidity_class(both).dropna().unique().tolist() == [1.0]


def _frame(open_, close):
    idx = pd.bdate_range("2024-01-01", periods=len(close))
    return pd.DataFrame({"Open": open_, "Close": close}, index=idx, dtype=float)


def test_a_trade_enters_at_the_next_open_hedged_and_pays_every_cost():
    px = _frame([100, 100, 110, 110, 110], [100, 100, 110, 121, 500])
    bench = _frame([10, 10, 10, 10, 10], [10, 10, 10, 10.5, 99])
    gross, cost = ld.hedged_trade(px, bench, px.index[1], 2, 1.0, 0.001, 5.0, 0.10)
    assert gross == pytest.approx(0.10 - 0.05)                       # ouverture de J0+1 à clôture de J0+2 : ni J0, ni J0+3
    assert cost == pytest.approx(2 * 7e-4 + 2 * 0.001 + 0.10 * 0.10)
    assert ld.hedged_trade(px, bench, px.index[1], 2, -1.0, 0.001, 5.0, 0.10)[0] == pytest.approx(-0.05)
    assert ld.hedged_trade(px, bench, px.index[3], 2, 1.0, 0.0, 5.0, 0.1) is None       # sortie pas encore connue


@pytest.fixture
def study_ctx(tmp_path, monkeypatch):
    from earnings_support import make_world

    from patrick.earnings import pipeline
    from patrick.earnings.config import EarningsConfig
    from patrick.earnings.panel import Scope, load_panel
    from patrick.earnings.studies import Ctx
    from patrick.tracking import db

    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "patrick.db"))
    provider, symbols = make_world(n_symbols=10, events_per_symbol=14, seed=5)
    for k, sym in enumerate(symbols):                    # cinq titres peu échangés, avec une dérive de 0,3 % par séance dans le sens de la surprise
        s = provider.series[sym]
        if k < 5:
            s["Volume"] /= 100
            for ts, sp in zip(provider.calendars[sym]["ts"], provider.calendars[sym]["surprise_pct"], strict=True):
                i = s.index.get_loc(pd.Timestamp(ts).tz_localize(None).normalize()) + 2
                path = np.ones(len(s))
                path[i:i + 60] = 1 + 0.003 * np.sign(sp)
                s[["Open", "High", "Low", "Close"]] = s[["Open", "High", "Low", "Close"]].mul(np.cumprod(path), axis=0)
    cfg = EarningsConfig(start="2019-01-01")
    pipeline.ingest_many(db.connect, provider, symbols, cfg)
    conn = db.connect()
    full = load_panel(conn, cfg)
    return Ctx(full, full, conn, provider, cfg, Scope())


def test_a_drift_planted_in_illiquid_names_is_found_there_only(study_ctx):
    out = ld.d_drift_liquidity(study_ctx, {"cost_bps": 5.0, "slip_gap": 0.1})
    rows = {(r[0], r[1]): r for r in out["blocks"][0]["rows"]}
    few, many = rows["60 séances", "peu échangés"], rows["60 séances", "très échangés"]
    assert few[5] > 0.08 and few[7] < 0.01 and abs(many[5]) < 0.04
    assert all(r[4] > 0 and r[5] == pytest.approx(r[3] - r[4]) for r in (few, many))
    assert set(out["pvalues"]) == {f"d.drift_liq.{h}.{k}" for h in ld.HOLDS for k in ("liquid", "illiquid", "gap")}


def test_events_with_an_uncertain_time_are_left_out(study_ctx):
    n = ld.d_drift_liquidity(study_ctx, {"cost_bps": 5.0, "slip_gap": 0.1})["n"]
    study_ctx.full.frame.loc[study_ctx.full.frame.index[40:60], "uncertain"] = True
    assert n - ld.d_drift_liquidity(study_ctx, {"cost_bps": 5.0, "slip_gap": 0.1})["n"] == 20
