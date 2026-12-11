"""I33 : portefeuille de plusieurs cibles, chaque poche étant la stratégie mono-actif du simulateur, poids HRP / ERC / égaux."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.data.sources.yfinance_source import clean_symbol
from patrick.data.store import DataStore
from patrick.simulate import engine as sim
from patrick.simulate import portfolio
from patrick.tracking import db as trackdb


def _add_target(conn, store, target, seed, vol, n=400, horizon=5):
    idx = pd.bdate_range("2020-01-01", periods=n)
    rng = np.random.default_rng(seed)
    price = 100 * np.exp(np.cumsum(rng.normal(0, vol, n)))
    snapshot_id = store.save(f"raw_{target}", pd.DataFrame({clean_symbol(target): price}, index=idx))
    trackdb.upsert_snapshot(conn, snapshot_id, data_hash="x", n_tickers=0, n_fred_series=0, fred_source="api")
    run_id = f"run_{seed}"
    trackdb.create_run(conn, run_id, target=target, horizon=horizon, snapshot_id=snapshot_id, config_json="{}", config_hash="h",
                       git_sha="s", seed=seed)
    trial_id = trackdb.create_trial(conn, run_id, regime="GLOBAL", algo="X", sampler="none", n_features=1, selector="shap")
    ts, y_pred, y_true = [], [], []
    for i in range(100, n - horizon, horizon):
        up = price[i + horizon] > price[i]
        ts.append(str(idx[i]))
        y_pred.append(3 if (up if rng.uniform() < 0.7 else not up) else 0)
        y_true.append(3 if up else 0)
    trackdb.add_predictions(conn, trial_id, fold_index=1, split="test", ts=ts, y_true=y_true, y_pred=y_pred, y_proba=[0.7] * len(ts))
    return trial_id


@pytest.fixture
def two_targets(tmp_path):
    db_path = str(tmp_path / "patrick.db")
    store = DataStore(root=str(tmp_path / "store"))
    conn = trackdb.connect(db_path)
    ids = [_add_target(conn, store, "^CALM", 1, 0.005), _add_target(conn, store, "^WILD", 2, 0.03)]
    conn.close()
    return db_path, str(tmp_path / "store"), ids


def test_risk_based_allocations_give_less_weight_to_the_volatile_asset():
    rng = np.random.default_rng(0)
    rets = pd.DataFrame({"calm": rng.normal(0, 0.005, 300), "wild": rng.normal(0, 0.03, 300)})
    for method in ("hrp", "erc"):
        w = portfolio.allocation_weights(rets, method)
        assert w.sum() == pytest.approx(1.0) and w["calm"] > 0.8
    assert portfolio.allocation_weights(rets, "equal").tolist() == [0.5, 0.5]
    assert portfolio.allocation_weights(rets.head(10), "hrp").tolist() == [0.5, 0.5]    # trop peu de jours : poids égaux


def test_weights_use_only_returns_before_each_rebalance():
    idx = pd.bdate_range("2021-01-01", periods=200)
    a = pd.Series(np.r_[np.full(150, 0.001), np.full(50, 0.5)], index=idx)       # explosion de volatilité APRÈS le jour 150
    b = pd.Series(np.random.default_rng(1).normal(0, 0.01, 200), index=idx)
    a_noisy = a + np.random.default_rng(2).normal(0, 0.002, 200)
    out = portfolio.combine({"a": a_noisy, "b": b}, {"a": a_noisy * 0 + 1, "b": b * 0 + 1}, {"a": a_noisy, "b": b}, "erc",
                            rebalance_every=21, lookback=100)
    before = out["weights"].loc[idx[147]]
    assert before["a"] > before["b"]                     # le choc qui suit n'est pas vu par la révision qui le précède


def test_portfolio_simulation_combines_the_sleeves(two_targets):
    db_path, store_root, ids = two_targets
    res = portfolio.simulate_portfolio(ids, sim.SimParams(position_mode="direction"), "hrp", db_path=db_path, store_root=store_root)
    assert res["ok"] and set(res["per_trial"]) == {str(i) for i in ids}
    w = res["portfolio"]["mean_weights"]
    assert w[str(ids[0])] > w[str(ids[1])]               # l'actif calme pèse plus
    assert res["equal_weight"]["mean_weights"][str(ids[0])] == pytest.approx(0.5)
    assert res["portfolio"]["dsr_n_trials"] >= 1 and len(res["equity_curve"]) > 50
    assert res["diversification_ratio"] >= 1.0


def test_portfolio_needs_two_simulable_trials(two_targets):
    db_path, store_root, ids = two_targets
    res = portfolio.simulate_portfolio([ids[0], 999999], sim.SimParams(position_mode="direction"), db_path=db_path, store_root=store_root)
    assert not res["ok"]
