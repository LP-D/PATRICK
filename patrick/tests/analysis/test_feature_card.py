"""AF35 : fiche d'une variable (formule, source, délai, dernières valeurs)."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.analysis import feature_card
from patrick.data.store import DataStore
from patrick.features import (
    long_cycle,
    macro,
    optional_families,
    realized_shape,
    spike,
    technical,
)
from patrick.webapp.i18n.analysis_vars import VARS_STRINGS

DAYS = pd.bdate_range("2018-01-01", periods=1900)
PRICE = pd.Series(100 * np.exp(np.cumsum(np.random.default_rng(0).normal(0, 0.01, len(DAYS)))), index=DAYS)


def _formula(name):
    return [(p["series"], p["formula"], p["window"]) for p in feature_card.parts_of(name)]


def test_names_are_read_back_into_series_formula_and_window():
    assert _formula("IDX_GSPC_ret_5d") == [("IDX_GSPC", "ret", 5)]
    assert _formula("DX_Y.NYB_vs_ma20__zrel__DGS10_lag5") == [("DX_Y.NYB", "vsma", 20), ("DGS10", "lag", 5)]
    assert _formula("IDX_GSPC_mx_varprem_z") == [("IDX_GSPC", "varprem", None)]
    assert _formula("CL_ret_1d") == [("CL", "ret1", None)] and _formula("CL_mx_night_ret_1d") == [("CL", "night", 1)]
    assert _formula("NFCI") == [("NFCI", "raw", None)] and _formula("DX_Y.NYB") == [("DX_Y.NYB", "raw", None)]
    assert _formula("SOL_USD_cctx_BTC_USD_beta_22d")[0][1] == "unknown"             # une variable sans formule le dit


def test_every_simple_feature_of_the_pipeline_has_a_formula_and_a_text():
    frame = PRICE.to_frame("AAA_B")
    built = [technical.build_technical_features(PRICE, prefix="AAA_B"), spike.build_spike_features_base(PRICE, prefix="AAA_B"),
             long_cycle.build_long_cycle_features(PRICE, prefix="AAA_B"), macro.build_macro_features(frame, ["AAA_B"])]
    names = [c for f in built for c in f.columns if c != "AAA_B"]
    names += [f"AAA_B{optional_families.MARK}{k}" for f in (realized_shape.realized_moments, realized_shape.jumps, realized_shape.permutation_entropy,
                                                           realized_shape.wavelets) for k in f(realized_shape.level(PRICE))]
    unknown = [n for n in names if _formula(n)[0][1] == "unknown" or _formula(n)[0][0] != "AAA_B"]
    assert not unknown
    for _rx, key in (*feature_card._FORMULAS, (None, "raw"), (None, "unknown")):
        assert set(VARS_STRINGS[f"av_f_{key}"]) >= {"fr", "en"}
    assert all(f"av_op_{op}" in VARS_STRINGS for op in feature_card.OPERATORS)


def test_the_delay_is_the_one_the_pipeline_applies():
    assert feature_card.source_of("IDX_GSPC") == {"kind": "market", "id": "IDX_GSPC", "delay": 0}
    cpi = next(k for k, v in feature_card._fred_ids().items() if v == "CPIAUCSL")
    assert feature_card.source_of(cpi) == {"kind": "fred", "id": "CPIAUCSL", "delay": 14}


@pytest.fixture()
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("PATRICK_STORE_ROOT", str(tmp_path))
    raw = pd.DataFrame({"AAA": PRICE, "BBB": PRICE[::-1].to_numpy()}, index=DAYS)
    DataStore().save("raw_AAA", raw)
    return raw


def test_values_come_from_the_pipeline_code_on_the_stored_prices(store):
    got = feature_card.example_values("AAA_ret_5d", "AAA")
    expected = store["AAA"].pct_change(5)
    assert got["last"][0] == {"date": str(DAYS[-1].date()), "value": pytest.approx(expected.iloc[-1])}
    assert len(got["last"]) == 5 and got["low"] < got["median"] < got["high"]
    cross = feature_card.example_values("AAA_ret_5d__minus__BBB_zscore_20d", "AAA")
    z = technical.build_technical_features(store["BBB"], prefix="BBB")["BBB_zscore_20d"]
    assert cross["last"][0]["value"] == pytest.approx(expected.iloc[-1] - z.iloc[-1])
    for name in ("AAA_lc_mom_12_1", "AAA_mx_jumpshare_22d", "AAA_hurst_100d", "AAA_lag5", "AAA"):
        assert feature_card.example_values(name, "AAA") is not None, name


def test_a_value_that_needs_a_fit_or_missing_data_is_not_invented(store):
    assert feature_card.example_values("AAA_egarch_vol", "AAA") is None
    assert feature_card.example_values("ZZZ_ret_5d", "AAA") is None
    assert feature_card.example_values("AAA_ret_5d", "INCONNU") is None
    card = feature_card.card("AAA_egarch_vol", ["AAA"])
    assert card["values"] is None and card["parts"][0]["formula"] == "volmodel" and card["operator"] is None
