"""M1: symbols confirmed unavailable at the data source (delisted/invalid --
see migration 0013) must be excluded from the webapp's startup market-mover
refresh once, not retried silently on every subsequent refresh/restart.
"""
from __future__ import annotations

import pandas as pd
import pytest

from patrick.config import defaults as D
from patrick.tracking import db as trackdb
from patrick.webapp import alerts


@pytest.fixture(autouse=True)
def _isolated_db(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "patrick.db"))
    with alerts._lock:
        alerts._cache.update({"gainers": [], "losers": [], "updated_at": None, "error": None})


def test_migration_seeds_the_nine_confirmed_unavailable_symbols():
    conn = trackdb.connect()
    try:
        excluded = {row["symbol"] for row in trackdb.list_excluded_symbols(conn)}
    finally:
        conn.close()
    assert excluded == {"LBS=F", "HYLD", "TBP", "GXG", "LVRK", "TERM", "^EVZ", "CYB", "BZF"}


def test_active_tickers_excludes_seeded_symbols_but_keeps_the_rest():
    """Les 9 symboles exclus seedés par la migration 0013 ne doivent apparaître nulle part dans le périmètre du bandeau ; LBS=F, le
    dernier encore présent dans D.DEFAULT_UNIVERSE_YF_TICKERS, en est retiré le 2026-09-26 (plus aucune cotation Yahoo). L'exclusion M1
    reste en place pour tout univers explicite (config YAML) qui les listerait encore."""
    active = alerts._active_tickers()
    seeded_excluded = {"LBS=F", "HYLD", "TBP", "GXG", "LVRK", "TERM", "^EVZ", "CYB", "BZF"}
    assert "LBS=F" not in active
    assert not seeded_excluded & set(active)
    still_in_universe = seeded_excluded & set(D.DEFAULT_UNIVERSE_YF_TICKERS)
    assert still_in_universe == set(), (
        "précondition du test invalide : le jeu de tickers seedés comme exclus "
        "présents dans l'univers réduit a changé, ce test doit être revu"
    )


def test_compute_once_never_passes_an_excluded_symbol_to_download_batch_across_restarts(monkeypatch):
    """Simulates two separate startups (two independent `_compute_once()`
    calls, each re-reading the exclusion list fresh from the DB, exactly as
    a real process restart would) -- an excluded symbol must not appear in
    either call's download list, and no code path re-adds it in between."""
    seen_ticker_lists = []

    def _fake_download_batch(tickers, start):
        seen_ticker_lists.append(list(tickers))
        return pd.DataFrame()  # empty -> _compute_once records an error and returns, which is fine here

    monkeypatch.setattr(alerts, "download_batch", _fake_download_batch)

    alerts._compute_once()
    alerts._compute_once()

    assert len(seen_ticker_lists) == 2
    for tickers in seen_ticker_lists:
        assert "LBS=F" not in tickers
        assert "^EVZ" not in tickers
        assert "HYLD" not in tickers


class _StopLoop(Exception):
    """Sentinel to unwind out of `_loop()`'s `while True` deterministically
    -- no real thread, no wall-clock race, nothing left running once the
    test function returns (a real background thread driving `_loop()`
    would keep calling the REAL `download_batch` against Yahoo Finance
    forever after `monkeypatch` undoes its patches at test teardown, since
    `_loop()` never stops on its own -- confirmed the hard way: an earlier
    version of this test did exactly that and hung the whole suite
    hammering the real API)."""


def test_loop_reapplies_the_exclusion_filter_on_every_periodic_cycle(monkeypatch):
    """Not just `_compute_once()` called twice by hand: drives the actual
    `_loop()` body (`while True: _compute_once(); sleep(REFRESH_SECONDS)`,
    the real background-thread target since `start_background_refresh()`)
    through several genuine periodic cycles, in-process and synchronously --
    `time.sleep` is replaced with a counter that raises `_StopLoop` once
    enough cycles have been observed, rather than actually sleeping and
    racing wall-clock time. Confirms the exclusion filter (read fresh from
    the DB inside `_active_tickers()` on every call, no in-memory
    memoization across cycles) holds on cycle 5 exactly as on cycle 1, not
    just "the first call after startup"."""
    seen_ticker_lists = []

    def _fake_download_batch(tickers, start):
        seen_ticker_lists.append(list(tickers))
        return pd.DataFrame()

    def _fake_sleep(seconds):
        if len(seen_ticker_lists) >= 5:
            raise _StopLoop

    monkeypatch.setattr(alerts, "download_batch", _fake_download_batch)
    monkeypatch.setattr(alerts.time, "sleep", _fake_sleep)

    with pytest.raises(_StopLoop):
        alerts._loop()

    assert len(seen_ticker_lists) == 5
    for cycle_num, tickers in enumerate(seen_ticker_lists, start=1):
        assert "LBS=F" not in tickers, f"cycle {cycle_num} leaked an excluded symbol"
        assert "^EVZ" not in tickers, f"cycle {cycle_num} leaked an excluded symbol"


def test_the_banner_ranks_equities_fx_futures_the_vix_and_the_major_indices_only():
    """Le bandeau ne garde que : actions individuelles, devises, futures, VIX et grands indices (décision du 2026-10-24) -- ni les
    indices de volatilité autres que le VIX, ni les ETF sectoriels / pays / obligataires / matières premières, ni les cryptos."""
    from patrick.webapp import forms

    active = set(alerts._active_tickers())
    # un titre américain, une action française de l'extension, une allemande, une asiatique
    assert {"AMZN", "MC.PA", "TSLA", "SAP.DE", "7203.T", "SHEL.L", "ASML.AS"} <= active
    # devises : paires majeures, croisées et l'indice dollar
    assert {"EURUSD=X", "GBPUSD=X", "USDJPY=X", "DX-Y.NYB"} <= active
    # futures : matières premières, compléments et taux
    assert {"GC=F", "CL=F", "ZC=F", "PL=F", "ZN=F"} <= active
    # le VIX et les indices les plus connus
    assert {"^VIX", "^GSPC", "^DJI", "^IXIC", "^NDX", "^RUT", "^FCHI", "^GDAXI", "^FTSE", "^STOXX50E", "^N225", "^HSI", "000001.SS"} <= active
    # indices de volatilité autres que le VIX
    assert not {"^VIX3M", "^VVIX", "^VXN", "^OVX", "^GVZ", "^MOVE", "^SKEW", "^VIX9D", "^VXD"} & active
    # ETF trop spécialisés ou hors périmètre, cryptos, taux en indice, indices de niche
    assert not {"XLK", "XBI", "KRE", "ITB", "SMH", "TLT", "HYG", "EWJ", "EEM", "GLD", "USO", "BTC-USD", "ETH-USD", "^TNX", "^SOX", "^DJT", "^NYA"} & active
    # tout ce qui reste est un titre, une devise, un future, le VIX ou un grand indice
    for sym in active:
        group = next((g for g, items in forms.TARGET_GROUPS.items() if any(s == sym for s, _ in items)), None)
        assert alerts.is_mover_symbol(sym, group), sym
    # le fonds FRED n'est pas téléchargeable chez Yahoo
    assert "VIXCLS" not in active
    assert alerts._label_for("MC.PA") == "LVMH"
    assert alerts._label_for("INCONNU") == "INCONNU"
    assert len(active) > 250                                         # des centaines d'actions : le périmètre reste large


def test_is_mover_symbol_decides_by_symbol_shape_and_group():
    assert alerts.is_mover_symbol("^VIX") and alerts.is_mover_symbol("^GSPC") and alerts.is_mover_symbol("GC=F")
    assert alerts.is_mover_symbol("EURUSD=X") and alerts.is_mover_symbol("AAPL", "Actions US (méga-capitalisations)")
    assert alerts.is_mover_symbol("DX-Y.NYB", "Devises")
    assert not alerts.is_mover_symbol("^VVIX", "Volatilité") and not alerts.is_mover_symbol("XLK", "ETFs sectoriels & thématiques")
    assert not alerts.is_mover_symbol("BTC-USD", "Crypto") and not alerts.is_mover_symbol("^TNX", "Taux US (indices CBOE)")
    assert not alerts.is_mover_symbol("INCONNU")


def test_compute_once_ranks_all_downloaded_symbols_and_reports_coverage(monkeypatch):
    tickers = alerts._active_tickers()
    days = pd.bdate_range("2026-09-01", periods=12)
    data = {alerts.clean_symbol(t): [100.0] * 12 for t in tickers}
    data[alerts.clean_symbol("TSLA")] = [100.0] * 6 + [100.0, 105.0, 110.0, 115.0, 120.0, 130.0]
    data[alerts.clean_symbol("SAP.DE")] = [100.0] * 6 + [100.0, 95.0, 90.0, 85.0, 80.0, 70.0]
    frame = pd.DataFrame(data, index=days)
    del_cols = [alerts.clean_symbol("GC=F")]
    frame = frame.drop(columns=del_cols)  # a symbol Yahoo silently failed to serve
    monkeypatch.setattr(alerts, "download_batch", lambda t, s: frame)

    alerts._compute_once()
    out = alerts.get_cached()

    assert out["gainers"][0]["symbol"] == "TSLA" and out["gainers"][0]["label"] != "TSLA"
    assert out["losers"][0]["symbol"] == "SAP.DE"
    assert out["n_requested"] == len(tickers)
    assert out["n_ranked"] == len(tickers) - 1


def test_trailing_all_nan_row_is_dropped_before_the_forward_fill(monkeypatch):
    """Une ligne finale entièrement vide (séance en cours) ne doit pas être
    recopiée depuis la veille : elle raccourcirait d'une séance la fenêtre
    des 5 jours de TOUS les symboles."""
    days = pd.bdate_range("2026-09-01", periods=8)
    prices = [100.0, 100.0, 100.0, 100.0, 100.0, 100.0, 110.0]
    frame = pd.DataFrame({"TSLA": prices + [float("nan")]}, index=days)
    monkeypatch.setattr(alerts, "_active_tickers", lambda: ["TSLA"])
    monkeypatch.setattr(alerts, "download_batch", lambda t, s: frame)

    alerts._compute_once()

    # last real row = 110, five rows earlier = 100 -> +10 %
    assert alerts.get_cached()["gainers"][0]["pct"] == 10.0


def _prices(last_return: float, swing: float, n: int = 40) -> list[float]:
    prices = [100.0]
    for i in range(n):
        prices.append(prices[-1] * (1 + (swing if i % 2 else -swing)))
    return [*prices, prices[-1] * (1 + last_return)]


def test_big_moves_are_ranked_against_each_assets_own_volatility(monkeypatch):
    """2 % sur une devise calme passe devant 5 % sur une action agitée, et 1 % sur cette action n'est rien."""
    index = pd.bdate_range("2026-09-01", periods=42)
    frame = pd.DataFrame({"calme": _prices(-0.02, 0.003), "agite": _prices(0.05, 0.02), "banal": _prices(0.01, 0.02),
                          "suspendu": _prices(0.5, 0.01)}, index=index)
    frame.loc[index[-6]:, "suspendu"] = float("nan")                  # plus coté depuis une semaine
    frame["neuf"] = [float("nan")] * 32 + _prices(0.5, 0.01, 8)       # trop peu de séances pour une volatilité
    moves = alerts._big_moves(frame, {"calme": "EURUSD=X"})
    assert [m["symbol"] for m in moves] == ["EURUSD=X", "agite"]
    assert moves[0]["pct"] == pytest.approx(-0.02) and moves[0]["sigmas"] == pytest.approx(6.6, abs=0.2)


def test_the_longer_download_leaves_the_five_day_ranking_unchanged(monkeypatch):
    """Un titre qui ne cote plus depuis deux mois n'entre pas au classement à 0 % à cause des 90 jours téléchargés."""
    index = pd.bdate_range("2026-09-01", periods=60)
    frame = pd.DataFrame({"TSLA": [100.0] * 59 + [110.0], "AMZN": [50.0] * 5 + [float("nan")] * 55}, index=index)
    monkeypatch.setattr(alerts, "_active_tickers", lambda: ["TSLA", "AMZN"])
    monkeypatch.setattr(alerts, "download_batch", lambda t, s: frame)
    alerts._compute_once()
    out = alerts.get_cached()
    assert [g["symbol"] for g in out["gainers"]] == ["TSLA"] and out["n_ranked"] == 1
