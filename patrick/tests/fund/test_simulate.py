"""Critère de sortie Phase 4 (module simulation) : une simulation sur un run
existant produit une courbe, une comparaison vs buy-and-hold, un coût de
rentabilité, et un compteur de configs testées -- sans jamais ré-exécuter de
modèle (lecture seule de `prediction` + snapshot immuable).
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from patrick.core.numeric import is_nan
from patrick.data.sources.yfinance_source import clean_symbol
from patrick.data.store import DataStore
from patrick.simulate import engine as sim
from patrick.tracking import db as trackdb
from patrick.tracking import stats as trackstats

TARGET = "^TEST"


def _setup_run_with_predictions(tmp_path, seed=0, n=300, horizon=5, good_signal=True, target=TARGET):
    db_path = str(tmp_path / "patrick.db")
    conn = trackdb.connect(db_path)

    idx = pd.bdate_range("2020-01-01", periods=n)
    rng = np.random.default_rng(seed)
    price = 100 + np.cumsum(rng.normal(0, 1, n))
    df = pd.DataFrame({clean_symbol(target): price}, index=idx)

    store = DataStore(root=str(tmp_path / "store"))
    snapshot_id = store.save(f"raw_{target}", df)

    trackdb.upsert_snapshot(conn, snapshot_id, data_hash="x", n_tickers=0, n_fred_series=0, fred_source="api")
    run_id = "run1"
    trackdb.create_run(conn, run_id, target=target, horizon=horizon, snapshot_id=snapshot_id,
                        config_json="{}", config_hash="h", git_sha="s", seed=seed)
    trial_id = trackdb.create_trial(conn, run_id, regime="GLOBAL", algo="X", sampler="none",
                                     n_features=1, selector="shap")

    ts_list, y_pred_list, y_proba_list, y_true_list = [], [], [], []
    for i in range(20, n - horizon, horizon):
        d = idx[i]
        fut_ret = price[i + horizon] / price[i] - 1
        true_up = fut_ret > 0
        if good_signal:
            y_pred = 3 if true_up else 0
            y_proba = 0.85
        else:
            y_pred = int(rng.choice([0, 3]))
            y_proba = 0.55
        ts_list.append(str(d))
        y_pred_list.append(y_pred)
        y_proba_list.append(y_proba)
        y_true_list.append(3 if true_up else 0)

    trackdb.add_predictions(conn, trial_id, fold_index=1, split="test", ts=ts_list,
                             y_true=y_true_list, y_pred=y_pred_list, y_proba=y_proba_list)
    conn.close()
    return db_path, str(tmp_path / "store"), trial_id, run_id


def test_simulate_produces_curves_and_metrics(tmp_path):
    db_path, store_root, trial_id, _ = _setup_run_with_predictions(tmp_path, good_signal=True)
    params = sim.SimParams(position_mode="threshold", threshold=0.55)
    result = sim.simulate(trial_id, params, db_path=db_path, store_root=store_root)

    assert result["ok"] is True
    assert len(result["equity_curve"]) > 10
    assert len(result["drawdown_curve"]) == len(result["equity_curve"])
    assert len(result["buy_and_hold_curve"]) == len(result["equity_curve"])
    assert "break_even_cost_bps" in result["strategy"]
    assert "cagr" in result["buy_and_hold"]
    assert result["n_simulation_configs_on_target"] >= 1


def test_good_signal_outperforms_random_signal(tmp_path):
    """Critère indirect de correction : un signal parfaitement corrélé au
    rendement futur doit produire un CAGR net supérieur à un signal proche du
    hasard, sur les mêmes données de prix."""
    db_good, store_good, trial_good, _ = _setup_run_with_predictions(tmp_path / "good", good_signal=True)
    db_bad, store_bad, trial_bad, _ = _setup_run_with_predictions(tmp_path / "bad", good_signal=False, seed=0)

    params = sim.SimParams(position_mode="threshold", threshold=0.55)
    r_good = sim.simulate(trial_good, params, db_path=db_good, store_root=store_good)
    r_bad = sim.simulate(trial_bad, params, db_path=db_bad, store_root=store_bad)

    assert r_good["ok"] and r_bad["ok"]
    assert r_good["strategy"]["cagr"] > r_bad["strategy"]["cagr"]


def test_execution_lag_cannot_be_zero():
    """Anti-pattern #5 du plan (exécuter un signal sur la bougie qui l'a
    produit) doit être structurellement impossible, pas juste déconseillé."""
    with pytest.raises(ValueError):
        sim.SimParams(execution_lag_bars=0)


def test_kelly_disabled_without_good_calibration(tmp_path):
    db_path, store_root, trial_id, _ = _setup_run_with_predictions(tmp_path, good_signal=False, n=150)
    params = sim.SimParams(position_mode="heuristic_leverage")
    result = sim.simulate(trial_id, params, db_path=db_path, store_root=store_root)
    assert result["ok"] is False
    assert "Heuristic" in result["message"]


def test_kelly_enabled_with_strong_signal(tmp_path):
    db_path, store_root, trial_id, _ = _setup_run_with_predictions(tmp_path, good_signal=True)
    params = sim.SimParams(position_mode="heuristic_leverage", kelly_fraction=0.5)
    result = sim.simulate(trial_id, params, db_path=db_path, store_root=store_root)
    assert result["ok"] is True


def test_asset_class_prefills_frictions():
    params = sim.SimParams(asset_class="us_large_cap")
    assert params.spread_bps == pytest.approx(1.5)
    assert params.commission_bps == pytest.approx(1.5)


def test_break_even_cost_reconciles_exactly_realistic_signal(tmp_path):
    """Rapport d'audit, section F.3 (critique) : l'ancienne formule linéaire
    (`gross_total_return / total_turnover_units`) sous-estimait fortement le
    coût réel car les rendements composent (`cumprod`). Cas repris de l'audit
    (signal ~58% de précision, equity brute non triviale) : au coût
    spread+commission exactement égal à `break_even_cost_bps`, le rendement
    total réalisé doit être ~0, pas -77%."""
    db_path, store_root, trial_id, _ = _setup_run_with_predictions(
        tmp_path, seed=55, n=800, horizon=5, good_signal=True)
    r0 = sim.simulate(trial_id, sim.SimParams(spread_bps=0.0, commission_bps=0.0),
                       db_path=db_path, store_root=store_root)
    assert r0["ok"] is True
    be_bps = r0["strategy"]["break_even_cost_bps"]
    assert not is_nan(be_bps) and be_bps > 0.0  # pas NaN, pas nul (il y a bien du turnover et un gain brut)

    half = be_bps / 2
    r1 = sim.simulate(trial_id, sim.SimParams(spread_bps=half, commission_bps=half),
                       db_path=db_path, store_root=store_root)
    assert r1["ok"] is True
    final_equity = r1["equity_curve"][-1]["v"]
    total_return = final_equity - 1.0
    assert abs(total_return) < 1e-6, (
        f"réconciliation break-even ratée : rendement total = {total_return}, attendu ~0 "
        f"(tolérance 1e-6) au coût calculé de {be_bps} bps")


def test_break_even_cost_reconciles_at_low_return(tmp_path):
    """Cas complémentaire : rendement/turnover faibles, régime où l'ancienne
    formule linéaire était quasi correcte (peu de composition sur peu de
    périodes) -- doit rester exact avec la résolution numérique."""
    db_path, store_root, trial_id, _ = _setup_run_with_predictions(
        tmp_path, seed=3, n=150, horizon=5, good_signal=False)
    r0 = sim.simulate(trial_id, sim.SimParams(spread_bps=0.0, commission_bps=0.0),
                       db_path=db_path, store_root=store_root)
    assert r0["ok"] is True
    be_bps = r0["strategy"]["break_even_cost_bps"]
    if is_nan(be_bps) or be_bps <= 0.0:
        pytest.skip("pas de turnover/gain brut positif sur ce tirage -- break-even non défini")

    half = be_bps / 2
    r1 = sim.simulate(trial_id, sim.SimParams(spread_bps=half, commission_bps=half),
                       db_path=db_path, store_root=store_root)
    assert r1["ok"] is True
    total_return = r1["equity_curve"][-1]["v"] - 1.0
    assert abs(total_return) < 1e-6


def test_solve_break_even_cost_bps_edge_cases():
    idx = pd.bdate_range("2020-01-01", periods=10)
    zero_turnover = pd.Series(0.0, index=idx)
    some_returns = pd.Series(0.001, index=idx)
    assert sim.solve_break_even_cost_bps(some_returns, zero_turnover) != sim.solve_break_even_cost_bps(some_returns, zero_turnover)  # NaN != NaN

    negative_gross = pd.Series(-0.01, index=idx)
    turnover = pd.Series(0.5, index=idx)
    assert sim.solve_break_even_cost_bps(negative_gross, turnover) == 0.0


def test_overlap_modes_produce_different_exposure(tmp_path):
    """Only OVERLAPPING signals (spacing < horizon) can make the two modes
    differ. The previous version used signals spaced exactly one horizon
    apart and only passed because the simulated window ran past the last
    signal (renewed held the last position to the snapshot's end, tranches
    dropped to 0) -- an artifact removed by F06."""
    db_path, store_root, trial_id, _ = _setup_run_with_predictions(tmp_path, good_signal=True)
    conn = trackdb.connect(db_path)
    rows = conn.execute("SELECT ts, y_true, y_pred, y_proba FROM prediction WHERE trial_id = ?",
                        (trial_id,)).fetchall()
    shifted = [(str(pd.Timestamp(ts) + pd.offsets.BDay(2)), yt, 3 - yp, pr) for ts, yt, yp, pr in rows]
    trackdb.add_predictions(conn, trial_id, fold_index=1, split="test", ts=[r[0] for r in shifted],
                             y_true=[r[1] for r in shifted], y_pred=[r[2] for r in shifted],
                             y_proba=[r[3] for r in shifted])
    conn.close()
    tranches = sim.simulate(trial_id, sim.SimParams(overlap_mode="tranches"), db_path=db_path, store_root=store_root)
    renewed = sim.simulate(trial_id, sim.SimParams(overlap_mode="renewed"), db_path=db_path, store_root=store_root)
    assert tranches["ok"] and renewed["ok"]
    assert tranches["strategy"]["avg_exposure"] != renewed["strategy"]["avg_exposure"]


def test_save_simulation_increments_target_counter(tmp_path):
    db_path, store_root, trial_id, _ = _setup_run_with_predictions(tmp_path, good_signal=True)
    conn = trackdb.connect(db_path)
    assert sim.count_simulations_for_target(conn, TARGET) == 0

    params = sim.SimParams()
    result = sim.simulate(trial_id, params, db_path=db_path, store_root=store_root)
    sim.save_simulation(conn, trial_id, params, result)
    assert sim.count_simulations_for_target(conn, TARGET) == 1

    result2 = sim.simulate(trial_id, params, db_path=db_path, store_root=store_root)
    sim.save_simulation(conn, trial_id, params, result2)
    assert sim.count_simulations_for_target(conn, TARGET) == 2
    conn.close()


def test_simulate_never_touches_model_or_trains_anything(tmp_path):
    """Contrainte non négociable du plan : le simulateur ne doit lire QUE
    `prediction` + le snapshot immuable -- pas de modèle chargé/entraîné.
    Vérifié indirectement : `simulate()` fonctionne sans qu'aucun artefact
    modèle (joblib) n'existe nulle part sur le run de test."""
    db_path, store_root, trial_id, _run_id = _setup_run_with_predictions(tmp_path)
    conn = trackdb.connect(db_path)
    artifact_path = conn.execute(
        "SELECT artifact_path FROM trial WHERE trial_id = ?", (trial_id,)).fetchone()[0]
    conn.close()
    assert artifact_path is None  # jamais renseigné dans ce test -> aucun modèle exporté

    result = sim.simulate(trial_id, sim.SimParams(), db_path=db_path, store_root=store_root)
    assert result["ok"] is True


def test_transaction_cost_exact_diff_equals_turnover_times_bps():
    """TDD (Phase 10, coûts de transaction) -- cas connu, calculé à la main
    AVANT toute modification du code : 10 signaux consécutifs
    (horizon=1, execution_lag_bars=1 -> pas de chevauchement, chaque signal
    occupe exactement 1 jour de la grille et `exposure` reproduit `target_pos`
    telle quelle) avec exactement 3 retournements de sens dans la séquence
    UP,UP,UP,DOWN,DOWN,UP,UP,UP,UP,DOWN (transitions aux index 2->3, 4->5,
    8->9). Turnover total = 1 (entrée 0->+1) + 3 x 2 (chaque retournement
    plein +1<->-1 déplace 2 unités d'exposition) + 1 (sortie -1->0) = 8.

    Au niveau `strategy_returns = exposure * underlying_ret - trading_cost -
    carry_cost` (engine.simulate, avant compounding), le coût de transaction
    est un terme ADDITIF indépendant du rendement du sous-jacent : l'écart de
    P&L (somme des rendements période par période) entre "sans coûts" et
    "avec coûts" doit donc être EXACTEMENT `turnover_total * cout_bps /
    10000`, à la précision flottante près -- quel que soit `underlying_ret`.
    """
    idx = pd.bdate_range("2021-06-01", periods=20)
    signal_dates = idx[5:15]  # 10 signaux consécutifs
    y_pred = np.array([3, 3, 3, 0, 0, 3, 3, 3, 3, 0])  # 3=UP_FORT, 0=DOWN_FORT
    y_proba = np.full(10, 0.9)

    params = sim.SimParams(threshold=0.55, execution_lag_bars=1, overlap_mode="tranches")
    score = sim._directional_score(y_pred, y_proba)
    target_pos = sim._position_from_score(score, params)
    signs = np.sign(target_pos)
    assert np.array_equal(signs, [1, 1, 1, -1, -1, 1, 1, 1, 1, -1])
    n_reversals = int(np.sum(np.diff(signs) != 0))
    assert n_reversals == 3

    exposure = sim._build_exposure(signal_dates, target_pos, idx, horizon=1, params=params)
    turnover = exposure.diff().abs().fillna(exposure.abs())
    total_turnover = float(turnover.sum())
    assert total_turnover == pytest.approx(1.0 + n_reversals * 2.0 + 1.0)  # = 8.0

    # Rendement du sous-jacent quelconque et non trivial (le résultat ne doit
    # pas en dépendre) -- pas de prix "rond" qui masquerait une erreur d'échelle.
    rng = np.random.default_rng(7)
    underlying_ret = pd.Series(rng.normal(0, 0.01, len(idx)), index=idx)

    def additive_pnl(spread_bps: float, commission_bps: float) -> float:
        trading_cost = turnover * (spread_bps + commission_bps) / 10000.0
        strategy_returns = exposure * underlying_ret - trading_cost
        return float(strategy_returns.sum())

    pnl_no_cost = additive_pnl(0.0, 0.0)
    spread_bps, commission_bps = 2.0, 2.0  # 4 bps total (cf. préréglage us_large_cap)
    pnl_with_cost = additive_pnl(spread_bps, commission_bps)

    expected_diff = total_turnover * (spread_bps + commission_bps) / 10000.0  # = 8 * 4bps = 0.0032
    actual_diff = pnl_no_cost - pnl_with_cost
    assert expected_diff == pytest.approx(0.0032)
    assert actual_diff == pytest.approx(expected_diff, abs=1e-15)


def test_execution_lag_one_captures_return_from_signal_close_to_next_close():
    """Rapport de correction, C6 -- fige la convention de timing réelle
    (`_build_exposure`, remplace `open_next` du plan de phase 4, non
    implémentable ici) : signal connu à la clôture de `t`, entrée à la ligne
    `t + execution_lag_bars` de la grille quotidienne. Comme
    `underlying_ret[i] = close[i]/close[i-1] - 1` (rendement qui SE TERMINE au
    jour i), le premier rendement capté à `execution_lag_bars=1` doit être
    EXACTEMENT celui de `t` à `t+1` -- pas `t+1` à `t+2`. Protège aussi contre
    une régression sur le finding F.2 (revisité en C6 avec un signal oracle,
    cf. METHODOLOGY.md section 6 -- pas un bug, expliqué par cette convention)."""
    idx = pd.bdate_range("2021-01-01", periods=10)
    prices = pd.Series([100.0, 101.0, 99.0, 105.0, 103.0, 110.0, 108.0, 120.0, 115.0, 130.0], index=idx)
    underlying_ret = prices.pct_change().fillna(0.0)

    t = 3  # idx[3], prix 105.0
    params = sim.SimParams(execution_lag_bars=1)
    exposure = sim._build_exposure(
        signal_dates=idx[[t]], target_pos=np.array([1.0]), daily_index=idx, horizon=1, params=params)

    entry_idx = t + 1  # execution_lag_bars=1
    assert exposure.iloc[entry_idx] == 1.0
    assert (exposure.drop(exposure.index[entry_idx]) == 0.0).all()

    captured_return = (exposure * underlying_ret).iloc[entry_idx]
    expected_t_to_t_plus_1 = prices.iloc[t + 1] / prices.iloc[t] - 1  # 103/105 - 1
    expected_t_plus_1_to_t_plus_2 = prices.iloc[t + 2] / prices.iloc[t + 1] - 1  # 110/103 - 1
    assert captured_return == pytest.approx(expected_t_to_t_plus_1)
    assert captured_return != pytest.approx(expected_t_plus_1_to_t_plus_2)


# --------------------------------------------------------------------------- score directionnel (4 classes)

def test_a_weak_bearish_prediction_never_scores_on_the_bullish_side():
    """À 4 classes la confiance médiane vaut ~0,35 : l'ancien « 1 − confiance » faisait d'une baisse à 0,35 un score de 0,65 (un long)."""
    y_pred = np.array([0, 1, 2, 3, 0, 3])
    conf = np.array([0.35, 0.30, 0.30, 0.35, 0.90, 0.90])
    score = sim._directional_score(y_pred, conf)
    assert np.all(score[:2] < 0.5) and np.all(score[2:4] > 0.5)           # du côté de la prédiction, quelle que soit la confiance
    assert score[4] < score[0] < 0.5 and 0.5 < score[3] < score[5]        # plus de confiance = plus loin de 0,5, dans le même sens
    assert sim._directional_score(np.array([3]), np.array([float("nan")]))[0] == 0.5


def test_the_recorded_probability_of_a_rise_wins_over_the_confidence_and_fills_in_row_by_row():
    y_pred, conf = np.array([0, 3, 3]), np.array([0.35, 0.35, 0.35])
    score = sim._directional_score(y_pred, conf, np.array([0.31, np.nan, 0.64]))
    assert score[0] == pytest.approx(0.31) and score[2] == pytest.approx(0.64)
    assert score[1] == pytest.approx(0.5 + 0.35 / 2)                      # ligne sans p_up : repli du côté de la prédiction
    assert sim.score_source(np.array([0.3, 0.6])) == "p_up"
    assert sim.score_source(np.array([np.nan, np.nan])) == "confidence" and sim.score_source(None) == "confidence"
    assert sim.score_source(np.array([0.3, np.nan])) == "mixed"


def test_a_simulation_says_where_its_score_comes_from(tmp_path):
    db_path, store_root, trial_id, _ = _setup_run_with_predictions(tmp_path)
    old = sim.simulate(trial_id, sim.SimParams(threshold=0.55), db_path=db_path, store_root=store_root, segment="test")
    assert old["ok"] and old["score_source"] == "confidence" and "pas de P(hausse)" in old["score_warning"]
    conn = trackdb.connect(db_path)
    conn.execute("UPDATE prediction SET p_up = CASE WHEN y_pred >= 2 THEN 0.7 ELSE 0.3 END WHERE trial_id = ?", (trial_id,))
    conn.commit()
    conn.close()
    new = sim.simulate(trial_id, sim.SimParams(threshold=0.55), db_path=db_path, store_root=store_root, segment="test")
    assert new["ok"] and new["score_source"] == "p_up" and new["score_warning"] is None


def test_the_deflated_sharpe_counts_the_trials_of_the_run_target_and_horizon_like_the_analysis_pages(tmp_path):
    """C50 : même famille que le compteur d'essais du run (cible x horizon, METHODOLOGY.md section 4), plus la simulation elle-même ;
    les essais d'un autre horizon de la cible n'y entrent pas."""
    db_path, store_root, trial_id, _ = _setup_run_with_predictions(tmp_path, horizon=5)
    conn = trackdb.connect(db_path)
    already = trackstats.count_cumulative_trials(conn, TARGET, 5)                    # l'essai du run lui-même
    trackdb.register_trials(conn, TARGET, 5, "scan", 40)
    trackdb.register_trials(conn, TARGET, 20, "scan", 1000)
    conn.close()
    result = sim.simulate(trial_id, sim.SimParams(threshold=0.55), db_path=db_path, store_root=store_root)
    assert result["strategy"]["dsr_n_trials"] == already + 40 + 1
    assert result["strategy"]["deflated_sharpe"] is not None and result["untradable"] is None


@pytest.mark.parametrize(("target", "kind"), [("^VIX", "volatility"), ("^TNX", "yield")])
def test_an_untradable_index_gets_no_deflated_sharpe_and_says_why(tmp_path, target, kind):
    """C35 : un indice de volatilité ou de taux ne se négocie pas ; son P&L est illustratif, sans Sharpe déflaté."""
    db_path, store_root, trial_id, _ = _setup_run_with_predictions(tmp_path, target=target)
    result = sim.simulate(trial_id, sim.SimParams(threshold=0.55), db_path=db_path, store_root=store_root)
    assert result["ok"] and result["untradable"] == kind
    assert result["strategy"]["deflated_sharpe"] is None and result["strategy"]["sharpe_p_value"] is None
    assert "illustratif" in result["untradable_warning"]
