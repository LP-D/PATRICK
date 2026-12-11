"""I31 (200 idées, 2026-12-11) : positionnement CFTC, à sa date de publication seulement."""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.data.sources import cftc_source
from patrick.features import cot


def _report(start="2012-01-03", weeks=400, seed=0):
    rng = np.random.default_rng(seed)
    idx = pd.date_range(start, periods=weeks, freq="7D")                    # mardis
    oi = np.full(weeks, 100_000.0)
    long_ = 50_000 + np.cumsum(rng.normal(0, 1000, weeks))
    return pd.DataFrame({"open_interest": oi, "nc_long": long_, "nc_short": np.full(weeks, 40_000.0)}, index=idx)


def test_a_report_is_used_only_from_its_availability_date():
    report = _report()
    days = pd.bdate_range("2012-01-02", "2019-06-28")
    feats = cot.build_cot_features(days, "GC=F", report=report)
    tuesday = report.index[10]
    net = (report["nc_long"].iloc[10] - report["nc_short"].iloc[10]) / 100_000
    assert feats.loc[tuesday + pd.Timedelta(days=6), "GC=F_cot_net"] != net                 # pas encore publié
    assert np.isclose(feats.loc[tuesday + pd.Timedelta(days=7), "GC=F_cot_net"], net)
    assert list(feats.columns) == ["GC=F_cot_net", "GC=F_cot_net_z156w", "GC=F_cot_net_chg4w"]


def test_inverse_pairs_flip_the_sign_and_shutdown_reports_wait_for_the_catch_up():
    report = _report()
    days = pd.bdate_range("2012-01-02", "2019-06-28")
    a = cot.build_cot_features(days, "EURUSD=X", report=report)["EURUSD=X_cot_net"]
    b = cot.build_cot_features(days, "USDJPY=X", report=report)["USDJPY=X_cot_net"]
    assert np.allclose(a.dropna(), -b.dropna())
    ready = cftc_source.available_from(pd.DatetimeIndex(["2019-01-08", "2019-02-05"]))
    assert ready[0] == pd.Timestamp("2019-03-15") and ready[1] == pd.Timestamp("2019-02-12")
    assert cot.build_cot_features(days, "AAPL", report=report).empty
