"""I28 (200 idées, 2026-12-11) : modèle global par classe d'actifs, mesuré contre un modèle par actif."""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.research import global_model


def _closes(n_assets=4, n=2600, seed=0, signal=0.0):
    """Actifs liés par un facteur commun ; `signal` : part du rendement futur annoncée par le rendement sur 21 séances (même règle partout)."""
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2008-01-01", periods=n)
    common = rng.normal(0, 0.01, n)
    out = {}
    for k in range(n_assets):
        r = 0.6 * common + rng.normal(0, 0.01, n)
        if signal:
            past = pd.Series(r).rolling(21).sum().shift(1).fillna(0).to_numpy()
            r = r + signal * past / 21
        out[f"A{k}"] = pd.Series(100 * np.exp(np.cumsum(r)), index=idx)
    return out


def test_the_label_looks_forward_and_the_features_do_not():
    close = _closes(1)["A0"]
    frame = global_model.asset_frame(close, 5)
    t = frame.index[100]
    pos = close.index.get_loc(t)
    assert frame.loc[t, "target"] == float(close.iloc[pos + 5] > close.iloc[pos])
    assert np.isclose(frame.loc[t, "ret_5"], np.log(close.iloc[pos] / close.iloc[pos - 5]))


def test_three_models_are_scored_on_the_same_test_rows():
    out = global_model.evaluate(_closes(signal=0.6), horizon=5, first_year=2012)
    assert out["ok"] and out["n_assets"] == 4
    assert set(out["mean_auc"]) == set(global_model.MODELS)
    assert out["mean_auc"]["global"] > 0.5                    # la même règle partout : le modèle global la trouve
    assert len({v["n"] for v in out["per_asset"].values()}) == 1
    assert not global_model.evaluate(_closes(1), horizon=5)["ok"]
