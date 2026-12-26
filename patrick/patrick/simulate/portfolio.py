"""I33 (200 idées, 2026-12-11) : simulation d'un PORTEFEUILLE de plusieurs cibles (le simulateur est mono-actif, `simulate/engine.py`).

Chaque cible garde sa stratégie mono-actif (mêmes règles de position, mêmes coûts, même segment, `engine.simulate`) : c'est une
« poche ». Le portefeuille répartit son capital entre les poches, poids revus tous les `rebalance_every` jours ouvrés :
- `hrp` : parité hiérarchique du risque (López de Prado 2016, `tracking/hrp.hrp_weights`) ;
- `erc` : contributions au risque égales (`fund/risk_parity.erc_weights`) ;
- `equal` : poids égaux, la référence.
Les covariances sont celles des rendements des ACTIFS sur les `lookback` jours ouvrés qui précèdent chaque révision (Ledoit-Wolf), rien
du jour même ni d'après : le risque d'une poche est celui de son actif, la stratégie ne fait que le prendre dans un sens ou l'autre.
Un jour où une place est fermée, sa poche rapporte 0. La révision des poids coûte le spread et la commission de chaque poche sur la
part de poids déplacée, à proportion de l'exposition de la poche ce jour-là.

Le DSR du portefeuille compte TOUS les essais des cibles et horizons réunis (somme des familles, `count_cumulative_trials`) : choisir
les poches parmi les meilleurs modèles de plusieurs cibles est une sélection sur toutes ces familles à la fois."""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.core.perf import newey_west_lags
from patrick.simulate import engine
from patrick.simulate import metrics as simmetrics

ALLOCATIONS = ("hrp", "erc", "equal")
LOOKBACK = 252
MIN_COV_DAYS = 60
REBALANCE_EVERY = 21


def allocation_weights(asset_returns: pd.DataFrame, method: str) -> pd.Series:
    """Poids positifs de somme 1 des colonnes de `asset_returns` (rendements passés), selon `method` ; poids égaux sans assez de
    jours communs pour une covariance."""
    cols = list(asset_returns.columns)
    equal = pd.Series(1.0 / len(cols), index=cols)
    if method == "equal" or len(cols) == 1:
        return equal
    common = asset_returns.dropna()
    if len(common) < MIN_COV_DAYS:
        return equal
    from sklearn.covariance import LedoitWolf

    cov = pd.DataFrame(LedoitWolf().fit(common.to_numpy()).covariance_, index=cols, columns=cols)
    if method == "hrp":
        from patrick.tracking.hrp import hrp_weights

        return hrp_weights(cov).fillna(0.0)
    if method == "erc":
        from patrick.fund.risk_parity import erc_weights

        return pd.Series(erc_weights(cov.to_numpy()), index=cols)
    raise ValueError(f"allocation inconnue : {method!r} (attendu : {ALLOCATIONS})")


def combine(sleeves: dict[str, pd.Series], exposures: dict[str, pd.Series], asset_returns: dict[str, pd.Series],
            method: str = "hrp", rebalance_every: int = REBALANCE_EVERY, lookback: int = LOOKBACK,
            cost_bps: dict[str, float] | None = None) -> dict:
    """Rendements quotidiens du portefeuille des poches `sleeves` (rendements nets de chaque stratégie) ; poids revus tous les
    `rebalance_every` jours sur les `lookback` jours d'`asset_returns` qui précèdent. Renvoie les rendements, les poids appliqués
    chaque jour et le coût des révisions."""
    names = list(sleeves)
    grid = pd.DatetimeIndex(sorted(set().union(*(s.index for s in sleeves.values()))))
    r = pd.DataFrame({n: sleeves[n].reindex(grid) for n in names}).fillna(0.0)
    expo = pd.DataFrame({n: exposures[n].reindex(grid) for n in names}).fillna(0.0).abs()
    assets = pd.DataFrame(asset_returns)
    weights = pd.DataFrame(np.nan, index=grid, columns=names)
    for i in range(0, len(grid), max(int(rebalance_every), 1)):
        day = grid[i]
        past = assets[assets.index < day].tail(lookback)
        weights.iloc[i] = allocation_weights(past[names], method).reindex(names).fillna(0.0).to_numpy()
    weights = weights.ffill()
    cost_bps = cost_bps or {}
    moved = weights.diff().abs().fillna(weights.abs())
    rebalance_cost = (moved * expo * pd.Series({n: cost_bps.get(n, 0.0) for n in names})).sum(axis=1) / 10000.0
    returns = (weights * r).sum(axis=1) - rebalance_cost
    return {"returns": returns, "weights": weights, "rebalance_cost": rebalance_cost, "exposure": (weights * expo).sum(axis=1)}


def simulate_portfolio(trial_ids: list[int], params: engine.SimParams, method: str = "hrp", db_path: str | None = None,
                       store_root: str | None = None, segment: str | None = None, rebalance_every: int = REBALANCE_EVERY,
                       lookback: int = LOOKBACK) -> dict:
    """Simule chaque essai seul (`engine.simulate`, séries gardées) puis le portefeuille de leurs poches ; compare l'allocation
    choisie aux poids égaux. Les essais dont la simulation échoue sont listés à part, jamais retirés en silence."""
    if method not in ALLOCATIONS:
        raise ValueError(f"allocation inconnue : {method!r} (attendu : {ALLOCATIONS})")
    sleeves, exposures, assets, costs, per_trial, failed = {}, {}, {}, {}, {}, {}
    targets: dict[str, int] = {}
    for trial_id in trial_ids:
        try:
            res = engine.simulate(trial_id, params, db_path=db_path, store_root=store_root, segment=segment, keep_series=True)
        except (ValueError, FileNotFoundError) as exc:        # essai ou données introuvables : listé, jamais retiré en silence
            res = {"ok": False, "message": str(exc)}
        if not res.get("ok"):
            failed[str(trial_id)] = res.get("message")
            continue
        name = str(trial_id)
        series = res.pop("series")
        sleeves[name], exposures[name], assets[name] = series["strategy"], series["exposure"], series["asset_returns"]
        costs[name] = params.spread_bps + params.commission_bps
        per_trial[name] = {"segment": res["segment"], "strategy": res["strategy"], "n_days": res["n_days"]}
        targets.update(_target_of(trial_id, db_path))
    if len(sleeves) < 2:
        return {"ok": False, "message": "Il faut au moins deux essais simulables pour un portefeuille.", "failed": failed}

    out = {"ok": True, "method": method, "rebalance_every": rebalance_every, "lookback": lookback, "params": params.to_dict(),
           "per_trial": per_trial, "failed": failed}
    for label, how in (("portfolio", method), ("equal_weight", "equal")):
        combo = combine(sleeves, exposures, assets, how, rebalance_every, lookback, costs)
        equity = (1 + combo["returns"]).cumprod()
        summary = simmetrics.performance_summary(equity, combo["returns"], combo["exposure"])
        summary["rebalance_cost_total"] = float(combo["rebalance_cost"].sum())
        summary["mean_weights"] = {k: round(float(v), 4) for k, v in combo["weights"].mean().items()}
        if label == "portfolio":
            summary.update(_deflated(combo["returns"], targets, db_path))
            out["equity_curve"] = engine._series_to_points(equity)
        out[label] = summary
    # Rapport de diversification : volatilité moyenne pondérée des poches sur volatilité du portefeuille (1 = aucune diversification).
    vols = pd.Series({n: simmetrics.annualized_vol(s) for n, s in sleeves.items()})
    port_vol = out["portfolio"].get("annualized_vol")
    w = pd.Series(out["portfolio"]["mean_weights"])
    out["diversification_ratio"] = float((w * vols.reindex(w.index)).sum() / port_vol) if port_vol else None
    return engine._to_json_safe(out)


def _target_of(trial_id: int, db_path: str | None) -> dict[str, int]:
    from patrick.tracking import db as trackdb

    conn = trackdb.connect(db_path)
    try:
        row = conn.execute("SELECT r.target, r.horizon FROM trial t JOIN run r ON r.run_id = t.run_id WHERE t.trial_id = ?",
                           (trial_id,)).fetchone()
    finally:
        conn.close()
    return {} if row is None else {f"{row[0]}|{int(row[1])}": int(row[1])}


def _deflated(returns: pd.Series, targets: dict[str, int], db_path: str | None) -> dict:
    from patrick.tracking import db as trackdb
    from patrick.tracking import stats as trackstats
    from patrick.validation.dsr import deflated_sharpe_ratio

    conn = trackdb.connect(db_path)
    try:
        n_trials = sum(trackstats.count_cumulative_trials(conn, key.split("|")[0], horizon) for key, horizon in targets.items()) + 1
    finally:
        conn.close()
    lags = max([newey_west_lags(len(returns)), *targets.values()])            # tranches du plus long horizon des poches
    dsr = deflated_sharpe_ratio(returns.to_numpy(), n_trials=n_trials, lags=lags)
    return {"deflated_sharpe": dsr["dsr"], "sharpe_p_value": dsr["p_value"], "dsr_n_trials": n_trials}
