"""QT26 à QT33 : familles de variables sur option, lues sur la cible.

La preuve d'absence de fuite tient en deux épreuves, sur chaque module et sur le vrai pool de variables du moteur : couper la série à une date
ne change aucune valeur antérieure, et remplacer tout ce qui suit cette date non plus. `test_the_leak_check_catches_a_centred_window` vérifie
que l'épreuve sait échouer."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.config.schema import FeaturesConfig, RunConfig
from patrick.data.sources import daily_bars
from patrick.features import (
    lookback,
    market_state,
    optional_families,
    realized_shape,
    session_split,
)
from patrick.pipeline import engine, identity
from patrick.selection import universe_reduction

DAYS = pd.bdate_range("2020-01-01", periods=1000)
STOCKS = [f"AA{chr(65 + i)}" for i in range(9)]
CUTS = (450, 701, 998)
FRAME = {"^GSPC": 1, "^VIX": 2, **{s: 10 + i for i, s in enumerate(STOCKS)}}


def _walk(seed, vol=0.01):
    return pd.Series(100 * np.exp(np.cumsum(np.random.default_rng(seed).normal(0, vol, len(DAYS)))), index=DAYS)


@pytest.fixture()
def raw():
    df = pd.DataFrame({engine.clean_symbol(s): _walk(k) for s, k in FRAME.items()})
    df["IDX_VIX"] = 20 + 5 * np.sin(np.arange(len(DAYS)) / 40)
    return df


@pytest.fixture()
def bars(raw):
    close, rng = raw["IDX_GSPC"], np.random.default_rng(3)
    ohlc = pd.DataFrame({"Open": close.shift(1).fillna(100) * np.exp(rng.normal(0, 0.004, len(close))), "Close": close})
    ohlc["High"], ohlc["Low"] = ohlc.max(axis=1) * 1.002, ohlc.min(axis=1) * 0.998
    return ohlc.assign(Volume=rng.integers(1_000, 9_000, len(close)).astype(float))


def _cfg(families, target="^GSPC"):
    return RunConfig.model_validate({
        "universe": {"yf_tickers": list(FRAME), "fred_series": {}, "start_date": "2020-01-01"},
        "objective": {"target_symbol": target, "horizons": [5]}, "features": {"families": list(families)}})


def _pool(raw, bars, monkeypatch, families):
    monkeypatch.setattr(engine, "download_ohlc", lambda *a, **k: bars[["Open", "High", "Low", "Close"]])
    monkeypatch.setattr(daily_bars, "close_and_volume", lambda *a, **k: bars[["Close", "Volume"]])
    pool = engine._build_base_feature_pool(raw, _cfg(families), "IDX_GSPC")
    return pool[[c for c in pool.columns if optional_families.MARK in c]]


def _assert_causal(compute, *frames):
    """`compute(*frames)` : mêmes valeurs jusqu'à la coupe, que la suite soit absente ou remplacée par autre chose."""
    full = compute(*frames)
    assert len(full.columns) and full.notna().any().all(), full.columns[full.isna().all()].tolist()
    for cut in CUTS:
        cut_off = compute(*(f.iloc[:cut] for f in frames))
        shocked = compute(*(pd.concat([f.iloc[:cut], f.iloc[cut:] * np.linspace(3, 9, len(f) - cut)[:, None]]) for f in frames))
        for other in (cut_off, shocked):
            pd.testing.assert_frame_equal(other.iloc[:cut][full.columns], full.iloc[:cut], check_freq=False, rtol=1e-9, atol=1e-9)


@pytest.mark.parametrize("family", optional_families.FAMILIES)
def test_no_family_reads_the_future_in_the_real_feature_pool(family, raw, bars, monkeypatch):
    _assert_causal(lambda r, b: _pool(r, b, monkeypatch, [family]), raw, bars)


def test_the_leak_check_catches_a_centred_window(raw):
    with pytest.raises(AssertionError):
        _assert_causal(lambda r: r.pct_change().rolling(21, center=True).mean(), raw)


def test_families_are_off_by_default_and_keep_the_cache_key_of_other_runs():
    plain = _cfg(["technical", "macro"])
    assert not optional_families.chosen(FeaturesConfig().families)
    assert "optional_families_code" not in identity._features_payload(plain)
    assert identity._features_payload(_cfg(["technical", "jumps"]))["optional_families_code"] == optional_families.CODE_HASH
    assert lookback.max_feature_lookback(plain) == 252
    assert lookback.max_feature_lookback(_cfg(["technical", "dispersion"])) == 315


@pytest.mark.parametrize("family", optional_families.FAMILIES)
def test_the_series_a_column_declares_are_enough_to_rebuild_it(family, raw, bars, monkeypatch):
    """La prédiction du jour ne télécharge que les séries déclarées : le pool réduit doit rendre les mêmes valeurs."""
    full = _pool(raw, bars, monkeypatch, [family])
    for column in full.columns:
        needed = universe_reduction.required_series([column], list(raw.columns), "IDX_GSPC")
        small = _pool(raw[[c for c in raw.columns if c in needed]], bars, monkeypatch, [family])
        pd.testing.assert_series_equal(small[column], full[column])


def test_an_interaction_of_two_families_keeps_both_dependencies(raw):
    got = universe_reduction.feature_dependencies("IDX_GSPC_mx_varprem__prod__AAA_ret_5d", list(raw.columns))
    assert {"IDX_GSPC", "IDX_VIX", "AAA"} <= set(got)


# ------------------------------------------------------------------------------------------------------- ce que mesure chaque famille
def test_realized_moments_match_their_textbook_values():
    r = np.random.default_rng(0).normal(0, 0.01, 4000)
    r[::50] = -0.08
    x = pd.Series(np.cumsum(r))
    got = realized_shape.realized_moments(x)
    assert got["rskew_126d"].iloc[-1] < -1 and got["rkurt_126d"].iloc[-1] > 5
    last = x.diff().iloc[-22:]
    assert got["rkurt_22d"].iloc[-1] == pytest.approx(22 * (last ** 4).sum() / (last ** 2).sum() ** 2)


def test_a_jump_goes_to_the_jump_share_and_leaves_the_continuous_part_almost_alone():
    r = np.random.default_rng(1).normal(0, 0.01, 400)
    calm = realized_shape.jumps(pd.Series(np.cumsum(r)))
    r[390] = 0.15
    jumpy = realized_shape.jumps(pd.Series(np.cumsum(r)))
    assert jumpy["jumpshare_22d"].iloc[-1] > 0.6 > calm["jumpshare_22d"].iloc[-1] + 0.2
    assert jumpy["signedjump_22d"].iloc[-1] > 0.7
    assert jumpy["contvol_63d"].iloc[-1] < 1.6 * calm["contvol_63d"].iloc[-1]


def test_permutation_entropy_is_zero_for_a_repeated_pattern_and_near_one_for_noise():
    trend = pd.Series(np.arange(300.0) ** 2)                      # rendements toujours croissants : un seul motif
    noise = pd.Series(np.cumsum(np.random.default_rng(2).normal(size=3000)))
    assert realized_shape.permutation_entropy(trend)["permentropy_3_63d"].iloc[-1] == pytest.approx(0, abs=1e-9)
    assert realized_shape.permutation_entropy(noise)["permentropy_3_126d"].mean() > 0.95


def test_wavelet_levels_add_up_to_the_series_and_isolate_the_right_scale():
    x = pd.Series(np.sin(np.arange(2000) * 2 * np.pi / 3))
    details, trend = realized_shape.causal_wavelet(x)
    pd.testing.assert_series_equal(sum(details) + trend, x.where(trend.notna()), check_names=False)
    slow = pd.Series(np.sin(np.arange(2000) * 2 * np.pi / 40))
    fast_share = [float((realized_shape.causal_wavelet(s)[0][0] ** 2).mean() / (s ** 2).mean()) for s in (x, slow)]
    assert fast_share[0] > 0.5 and fast_share[1] < 0.05


def test_night_and_session_add_up_to_the_daily_return(bars):
    got = session_split.overnight(bars, bars.index)
    daily = np.log(bars["Close"]).diff()
    pd.testing.assert_series_equal(got["night_ret_1d"] + got["session_ret_1d"], daily, check_names=False)


def test_a_missing_bar_is_not_carried_forever(bars):
    got = session_split.overnight(bars.iloc[:900], bars.index)["night_ret_5d"]
    assert got.iloc[904] == got.iloc[899] and got.iloc[905:].isna().all()


def test_amihud_rises_when_volume_dries_up_and_ignores_the_unit_of_volume(bars):
    dry = bars.copy()
    dry.loc[dry.index[-5:], "Volume"] /= 50
    normal, thin = (session_split.amihud(b, bars.index)["amihud_5d"] for b in (bars, dry))
    assert thin.iloc[-1] > normal.iloc[-1] + 2
    pd.testing.assert_series_equal(session_split.amihud(bars.assign(Volume=bars["Volume"] * 1e6), bars.index)["amihud_5d"], normal)
    assert session_split.amihud(bars.assign(Volume=0.0), bars.index) == {}


def test_mean_correlation_matches_the_pairwise_average(raw):
    returns = np.log(raw[STOCKS]).diff().to_numpy()
    c = np.corrcoef(returns[-63:].T)
    expected = c[np.triu_indices(len(STOCKS), 1)].mean()
    assert market_state._mean_correlation(returns, 63)[-1] == pytest.approx(expected)
    assert market_state.group_columns("AAA", list(FRAME), raw.columns) == [*STOCKS, "IDX_GSPC"]     # même classe (actions américaines)
    assert "IDX_VIX" in market_state.group_columns("^VIX", list(FRAME), raw.columns)       # classe trop petite : tout l'univers


def test_variance_premium_exists_only_with_an_implied_volatility_index(raw):
    got = market_state.variance_premium(raw, "^GSPC")["varprem"]
    realized = (np.log(raw["IDX_GSPC"]).diff().iloc[-22:] ** 2).mean() * 252
    assert got.iloc[-1] == pytest.approx((raw["IDX_VIX"].iloc[-1] / 100) ** 2 - realized)
    assert market_state.variance_premium(raw, "AAA") == {}
    assert market_state.variance_premium(raw.drop(columns="IDX_VIX"), "^GSPC") == {}


# ------------------------------------------------------------------------------------------------------- volume quotidien
def test_the_volume_copy_is_refreshed_when_it_stops_before_the_run(monkeypatch, tmp_path, bars):
    monkeypatch.setenv("PATRICK_CACHE_ROOT", str(tmp_path))
    served, calls = [bars.iloc[:-3], bars, bars.iloc[:5]], []
    monkeypatch.setattr(daily_bars.source, "_yahoo", lambda s, start: calls.append(s) or served[len(calls) - 1])
    late = daily_bars.close_and_volume("^GSPC", "2020-01-01", bars.index[-4])
    assert len(late) == len(bars) - 3 and list(late.columns) == ["Close", "Volume"]
    assert len(daily_bars.close_and_volume("^GSPC", "2020-01-01", bars.index[-4])) == len(late) and len(calls) == 1
    assert len(daily_bars.close_and_volume("^GSPC", "2020-01-01", bars.index[-1])) == len(bars) and len(calls) == 2
    after = daily_bars.close_and_volume("^GSPC", "2020-01-01", bars.index[-1] + pd.Timedelta(days=1))    # réponse tronquée : ignorée
    assert len(calls) == 3 and len(after) == len(bars)
