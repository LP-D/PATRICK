"""ADR 0035 : contexte crypto (`_cctx_`), tension de marché croisée (`_xmkt_`) et calendrier (`_cal_`).

Trois familles de variables nouvelles, chacune derrière son drapeau ; ce que ces tests tiennent :
- aucune ne lit le futur (perturber la fin ne change pas le passé) ;
- chaque colonne retrouve ses séries brutes (sinon la prédiction du jour reconstruit un pool incomplet, l'incident du 07/11/2026) ;
- un run d'avant les drapeaux garde son empreinte de configuration et sa clé de cache de variables.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.config.schema import RunConfig
from patrick.features import calendar, cross_market, crypto_context
from patrick.features.equity_context import context_dependencies
from patrick.selection.universe_reduction import feature_dependencies, required_series

DAILY = pd.date_range("2018-01-01", "2026-11-30")


def _walk(seed: int, index=DAILY, vol=0.02) -> pd.Series:
    rng = np.random.default_rng(seed)
    return pd.Series(100 * np.exp(np.cumsum(rng.normal(0, vol, len(index)))), index=index)


def _raw(index=DAILY) -> pd.DataFrame:
    """Cryptos cotées tous les jours ; indices et OAS reportés le week-end, comme dans `raw` après l'ingestion."""
    weekdays = index.dayofweek < 5
    df = pd.DataFrame({"BTC_USD": _walk(1, index), "ETH_USD": _walk(2, index), "SOL_USD": _walk(3, index, 0.04),
                       "COIN": _walk(4, index, 0.03)}, index=index)
    for col, seed in (("IDX_IXIC", 5), ("IDX_GSPC", 6), ("IDX_VIX", 7), ("IDX_VIX9D", 8), ("HY_OAS", 9), ("IG_OAS", 10)):
        df[col] = _walk(seed, index, 0.01).where(weekdays).ffill()
    return df


def test_a_coin_is_never_compared_with_itself_and_alts_get_the_ether_bitcoin_ratio():
    raw = _raw()
    btc = crypto_context.build_crypto_context_features(raw, "BTC-USD")
    assert len(btc.columns) and not [c for c in btc.columns if "_BTC_USD_" in c]
    assert any("ETH_USD" in c for c in btc.columns) and any("IDX_IXIC" in c for c in btc.columns)
    assert not [c for c in btc.columns if "ethbtc" in c]                 # déjà couvert par la comparaison à l'Ether
    sol = crypto_context.build_crypto_context_features(raw, "SOL-USD")
    assert {"SOL_USD_cctx_ethbtc_ret_22d", "SOL_USD_cctx_ethbtc_z_252d"} <= set(sol.columns)
    assert all(c.startswith("SOL_USD_cctx_") and "__" not in c for c in sol.columns)


def test_listed_crypto_products_get_the_context_and_other_assets_do_not():
    raw = _raw()
    assert len(crypto_context.build_crypto_context_features(raw, "COIN").columns)      # action de la classe crypto
    raw["IDX_FCHI"] = raw["IDX_GSPC"]
    assert crypto_context.build_crypto_context_features(raw, "^FCHI").empty
    assert crypto_context.build_crypto_context_features(raw.drop(columns=["SOL_USD"]), "SOL-USD").empty


def test_the_nasdaq_relation_of_a_weekend_coin_uses_weekdays_only():
    from patrick.features.equity_context import _versus

    raw = _raw()
    wd = raw.index.dayofweek < 5
    rng = np.random.default_rng(11)
    news = pd.Series(rng.normal(0, 0.01, len(raw)), index=raw.index)                # chaque jour, week-end compris
    raw["IDX_IXIC"] = (100 * np.exp(news.cumsum())).where(wd).ffill()               # le Nasdaq encaisse le week-end le lundi
    raw["SOL_USD"] = 100 * np.exp((2.0 * news + rng.normal(0, 0.002, len(raw))).cumsum())
    beta = crypto_context.build_crypto_context_features(raw, "SOL-USD")["SOL_USD_cctx_beta_IDX_IXIC_252d"]
    assert beta.iloc[-1] == pytest.approx(2.0, abs=0.1)
    # sur toutes les lignes, la crypto réagit le samedi et le Nasdaq le lundi : le bêta tomberait vers 10/7
    naive = _versus(raw["SOL_USD"], raw["IDX_IXIC"], "IDX_IXIC", "p")["p_beta_IDX_IXIC_252d"]
    assert naive.iloc[-1] < 1.7
    saturday = beta.index[(beta.index.dayofweek == 5)][-1]
    assert beta.loc[saturday] == beta.loc[saturday - pd.Timedelta(days=1)]          # valeur du vendredi reportée


def test_cross_market_measures_and_their_weekend_values():
    raw = _raw()
    x = cross_market.build_cross_market_features(raw, "SOL-USD")
    assert {f"SOL_USD_xmkt_{m}_{s}" for m in ("vix_term", "vrp", "hy_ig") for s in ("level", "z_252d", "chg_5d", "chg_22d")} == set(x.columns)
    last = x.index[-1]
    assert x.loc[last, "SOL_USD_xmkt_hy_ig_level"] == pytest.approx(raw.loc[last, "HY_OAS"] - raw.loc[last, "IG_OAS"])
    assert x.loc[last, "SOL_USD_xmkt_vix_term_level"] == pytest.approx(np.log(raw.loc[last, "IDX_VIX9D"] / raw.loc[last, "IDX_VIX"]))
    # la variation sur 5 séances compte 5 jours ouvrés, pas 5 lignes dont un week-end figé
    days = raw.loc[raw.index.dayofweek < 5]
    hy_ig = days["HY_OAS"] - days["IG_OAS"]
    assert x.loc[days.index[-1], "SOL_USD_xmkt_hy_ig_chg_5d"] == pytest.approx(hy_ig.iloc[-1] - hy_ig.iloc[-6])
    assert cross_market.build_cross_market_features(raw.drop(columns=["IDX_VIX9D"]), "SOL-USD").filter(like="vix_term").empty


@pytest.mark.parametrize("build", [
    lambda raw: crypto_context.build_crypto_context_features(raw, "SOL-USD"),
    lambda raw: cross_market.build_cross_market_features(raw, "SOL-USD"),
    lambda raw: calendar.build_calendar_features(raw.index, "SOL_USD"),
])
def test_no_family_reads_the_future(build):
    raw = _raw()
    cut = raw.index[-60]
    before = build(raw).loc[:cut]
    shocked = raw.copy()
    shocked.loc[shocked.index > cut] *= 3.0
    pd.testing.assert_frame_equal(build(shocked).loc[:cut], before)
    pd.testing.assert_frame_equal(build(raw.loc[:cut]), before)                      # même valeur le jour même qu'avec du recul


def test_every_new_column_finds_its_raw_series():
    raw = _raw()
    cols = list(raw.columns)
    ctx = crypto_context.build_crypto_context_features(raw, "SOL-USD").columns
    xmk = cross_market.build_cross_market_features(raw, "SOL-USD").columns
    cal = calendar.build_calendar_features(raw.index, "SOL_USD").columns
    assert context_dependencies(ctx[0], cols) is None                                # pas pris pour le contexte d'une action
    assert set(required_series(list(ctx), cols, "SOL_USD")) == {"SOL_USD", "BTC_USD", "ETH_USD", "IDX_IXIC"}
    assert feature_dependencies("SOL_USD_xmkt_vrp_z_252d", cols) == {"SOL_USD", "IDX_VIX", "IDX_GSPC"}
    assert set(required_series(list(xmk), cols, "SOL_USD")) == {"SOL_USD", "IDX_VIX", "IDX_VIX9D", "IDX_GSPC", "HY_OAS", "IG_OAS"}
    assert required_series(list(cal), cols, "SOL_USD") == ["SOL_USD"]


def _cfg(target="^GSPC", **features) -> RunConfig:
    return RunConfig.model_validate({"name": "x", "objective": {"target_symbol": target, "horizons": [1]},
                                     "universe": {"yf_tickers": ["^VIX"]}, "features": features, "output": {"dir": "runs/x"}})


def test_runs_before_the_flags_keep_their_hash_and_feature_cache_key():
    from patrick.pipeline.identity import _config_hash, _features_payload

    legacy = _cfg()
    off = _cfg(enable_crypto_context_features=False, enable_cross_market_features=False, enable_calendar_features=False)
    assert _config_hash(off) == _config_hash(legacy) and _features_payload(off) == _features_payload(legacy)
    assert "enable_crypto_context_features" not in _features_payload(legacy)["features"]
    # le contexte crypto n'a aucun effet sur une cible hors classe crypto : ni l'empreinte ni la clé ne bougent
    crypto_on_index = _cfg(enable_crypto_context_features=True)
    assert _config_hash(crypto_on_index) == _config_hash(legacy) and _features_payload(crypto_on_index) == _features_payload(legacy)
    assert _config_hash(_cfg("BTC-USD", enable_crypto_context_features=True)) != _config_hash(_cfg("BTC-USD"))
    for flag in ("enable_cross_market_features", "enable_calendar_features"):
        on = _cfg(**{flag: True})
        assert _config_hash(on) != _config_hash(legacy) and _features_payload(on) != _features_payload(legacy)


def test_every_new_run_of_the_form_turns_the_families_on():
    from patrick.webapp import forms

    for family in ("ml", "dl"):
        feats = forms.default_config_dict(family)["features"]
        assert feats["enable_crypto_context_features"] and feats["enable_cross_market_features"] and feats["enable_calendar_features"]
    yf, _ = forms.universe_excluding("SOL-USD")
    assert {"BTC-USD", "ETH-USD", "^IXIC"} <= set(yf) and "SOL-USD" not in yf
    assert "BTC-USD" not in forms.universe_excluding("BTC-USD")[0]


def test_the_engine_adds_the_three_families_to_the_pool():
    from patrick.pipeline.engine import _build_base_feature_pool

    raw = _raw(pd.date_range("2023-01-01", "2026-11-30"))
    cfg = _cfg("SOL-USD", families=[], enable_crypto_context_features=True, enable_cross_market_features=True,
               enable_calendar_features=True)
    pool = _build_base_feature_pool(raw, cfg, "SOL_USD")
    for mark in ("_cctx_", "_xmkt_", "_cal_"):
        assert any(mark in c for c in pool.columns), mark
    plain = _build_base_feature_pool(raw, _cfg("SOL-USD", families=[]), "SOL_USD")
    assert not [c for c in plain.columns if any(m in c for m in ("_cctx_", "_xmkt_", "_cal_"))]


def test_the_crypto_page_describes_the_context_features(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from patrick.webapp.app import app

    monkeypatch.setenv("PATRICK_DB_PATH", str(tmp_path / "patrick.db"))
    html = TestClient(app).get("/crypto").text
    assert 'id="crypto-features"' in html and "Nasdaq" in html and "cr_ctx_" not in html
