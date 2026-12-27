"""Black-Litterman v2 sur probabilités de hausse CALIBRÉES.

Remplace la version intérimaire supprimée le 2026-10-12 (aucun appelant). Ce qui change : les « vues » ne sont plus saisies
à la main ni tirées d'une classe prédite, elles viennent de `prediction.p_up` — P(hausse) = P(hausse faible) + P(hausse forte),
calibrée (isotonique ou Platt, ajustée sur des lignes réelles du jeu d'entraînement de chaque pli, `models/calibration.py`)
quand le run a activé la calibration. Une probabilité non calibrée n'est pas une probabilité : par défaut, les runs sans
calibration sont ignorés.

Chaîne :
1. **Prior** — rendements implicites π = δ Σ w_réf du portefeuille de référence, avec w_réf = poids HRP (aucune capitalisation de
   marché n'existe pour des matières premières, des devises ou des cryptos) ; Σ est la covariance Ledoit-Wolf point-in-time
   annualisée. C46 : ce n'est PAS un équilibre de marché — sans capitalisations, la lecture classique « vues contre marché » ne tient
   pas ; le portefeuille se lit comme « vues contre la référence HRP » (c'est ce que dit l'interface).
2. **Vues** — pour chaque actif dont la probabilité est nette (|2p − 1| ≥ `min_edge`) : Q = [p · hausse − (1 − p) · baisse] · 252/h,
   avec les tailles moyennes de hausse et de baisse à h jours mesurées sur l'historique de l'actif (`simulate/moves.py`, C45 : sur un
   indice actions les hausses sont plus petites et plus fréquentes que les baisses, les supposer égales gonfle les vues haussières).
   Sans historique suffisant : repli gaussien Q = (2p − 1) · √(2/π) · σ_annuel · √(252/h) (tailles supposées égales).
3. **Confiance** — c = |2p − 1| ; incertitude de la vue Ω = τ σ² / c (He-Litterman : τΣ pour une vue absolue, divisé par la
   confiance). Une probabilité à 0,55 pèse peu, une à 0,9 beaucoup.
4. **Postérieur** — μ = [(τΣ)⁻¹ + PᵀΩ⁻¹P]⁻¹ [(τΣ)⁻¹π + PᵀΩ⁻¹Q] (P = sélection des actifs avec vue).
5. **Poids** — maximise μᵀw − (δ/2) wᵀΣw, w ≥ 0, Σw = 1, w ≤ plafond. On optimise avec Σ (et non Σ + [(τΣ)⁻¹ + …]⁻¹) : sans
   aucune vue, la solution est exactement le portefeuille de référence.

Limites : le signal P(hausse) est une probabilité par horizon sur une classe de rendement, pas une espérance de rendement ;
la conversion ci-dessus est une hypothèse, pas une mesure. Mesuré le 26/12/2026 (QT4, `docs/research/mesures-lot-a-2026-12-26.md`) : les
tilts ne battent pas la pondération de référence, frais compris (Sharpe plus bas sur les plis de test, rien de prouvé sur le holdout).
"""
from __future__ import annotations

import sqlite3

import numpy as np
import pandas as pd

from patrick.core.clock import utc_today
from patrick.core.lazy import lazy_module
from patrick.core.perf import TRADING_DAYS

_scipy_optimize = lazy_module("scipy.optimize")      # A48 (200 idées) : chargé au premier calcul, pas au démarrage

GAUSSIAN_MEAN_ABS = float(np.sqrt(2.0 / np.pi))
DEFAULT_TAU = 0.05
DEFAULT_RISK_AVERSION = 2.5


def implied_returns(cov: pd.DataFrame, weights: pd.Series, risk_aversion: float = DEFAULT_RISK_AVERSION) -> pd.Series:
    w = weights.reindex(cov.index).astype(float)
    return pd.Series(risk_aversion * cov.values @ w.values, index=cov.index)


def view_returns(p_up: pd.Series, vol_annual: pd.Series, horizon: int, sizes: dict[str, dict] | None = None) -> pd.Series:
    """Rendement annualisé impliqué par P(hausse) à l'horizon `horizon` jours de bourse. `sizes` (C45) : tailles de hausse et de
    baisse par actif (`simulate/moves.move_sizes`) ; un actif sans tailles garde le repli gaussien (tailles supposées égales)."""
    from patrick.simulate import moves

    edge = 2.0 * p_up.astype(float) - 1.0
    gaussian = edge * GAUSSIAN_MEAN_ABS * vol_annual.reindex(p_up.index) * np.sqrt(TRADING_DAYS / horizon)
    if not sizes:
        return gaussian
    out = gaussian.copy()
    for symbol, p in p_up.items():
        if sizes.get(symbol):
            out[symbol] = float(moves.expected_return(float(p), sizes[symbol])) * TRADING_DAYS / horizon
    return out


def select_views(p_up: pd.Series, min_edge: float = 0.05) -> pd.Series:
    """Garde les probabilités assez nettes : une probabilité à 0,51 est une absence d'avis, pas une vue."""
    p = p_up.dropna().astype(float)
    return p[(2.0 * p - 1.0).abs() >= min_edge]


def view_confidence(p_up: pd.Series) -> pd.Series:
    return (2.0 * p_up.astype(float) - 1.0).abs().clip(1e-6, 1.0)


def posterior(cov: pd.DataFrame, prior: pd.Series, q: pd.Series, omega: pd.Series,
              tau: float = DEFAULT_TAU) -> tuple[pd.Series, pd.DataFrame]:
    """Rendements et covariance postérieurs. `q`/`omega` : vues absolues indexées par actif (peuvent être vides)."""
    symbols = list(cov.index)
    sigma = cov.values
    tau_inv = np.linalg.inv(tau * sigma)
    precision = tau_inv.copy()
    rhs = tau_inv @ prior.reindex(symbols).values
    for symbol, value in q.items():
        i = symbols.index(symbol)
        inv_omega = 1.0 / float(omega[symbol])
        precision[i, i] += inv_omega
        rhs[i] += inv_omega * float(value)
    cov_mu = np.linalg.inv(precision)
    mu = pd.Series(cov_mu @ rhs, index=symbols)
    return mu, pd.DataFrame(sigma + cov_mu, index=symbols, columns=symbols)


def optimal_weights(mu: pd.Series, cov: pd.DataFrame, risk_aversion: float = DEFAULT_RISK_AVERSION,
                    max_weight: float = 0.3, start: pd.Series | None = None) -> pd.Series:
    """Portefeuille long seul, somme 1, plafonné. Renvoie `start` (ou l'équipondération) si l'optimiseur échoue."""
    n = len(mu)
    cap = max(max_weight, 1.0 / n)
    x0 = (start.reindex(mu.index).values if start is not None else np.full(n, 1.0 / n)).astype(float)
    x0 = np.clip(x0, 0.0, cap)
    x0 = x0 / x0.sum()
    m, s = mu.values.astype(float), cov.values.astype(float)

    res = _scipy_optimize.minimize(lambda w: -(m @ w) + 0.5 * risk_aversion * w @ s @ w, x0, jac=lambda w: -m + risk_aversion * s @ w,
                   method="SLSQP", bounds=[(0.0, cap)] * n,
                   constraints=[{"type": "eq", "fun": lambda w: w.sum() - 1.0, "jac": lambda w: np.ones_like(w)}],
                   options={"maxiter": 500, "ftol": 1e-12})
    w = np.clip(res.x, 0.0, cap) if res.success else x0
    return pd.Series(w / w.sum(), index=mu.index)


def black_litterman(cov_annual: pd.DataFrame, reference: pd.Series, p_up: pd.Series, horizon: int,
                    tau: float = DEFAULT_TAU, risk_aversion: float = DEFAULT_RISK_AVERSION, min_edge: float = 0.05,
                    max_weight: float = 0.3, move_sizes: dict[str, dict] | None = None) -> dict:
    reference = (reference.reindex(cov_annual.index) / reference.reindex(cov_annual.index).sum()).astype(float)
    pi = implied_returns(cov_annual, reference, risk_aversion)
    views_p = select_views(p_up.reindex(cov_annual.index).dropna(), min_edge)
    vol = pd.Series(np.sqrt(np.diag(cov_annual.values)), index=cov_annual.index)
    q = view_returns(views_p, vol, horizon, move_sizes)
    conf = view_confidence(views_p)
    omega = tau * vol.reindex(views_p.index) ** 2 / conf
    mu, sigma_post = posterior(cov_annual, pi, q, omega, tau)
    weights = optimal_weights(mu, cov_annual, risk_aversion, max(max_weight, float(reference.max())), start=reference)
    method = pd.Series(["asymmetric" if (move_sizes or {}).get(sym) else "gaussian" for sym in views_p.index],
                       index=views_p.index, dtype=object)
    views = pd.DataFrame({"p_up": views_p, "view_return": q, "confidence": conf, "omega": omega,
                          "prior_return": pi.reindex(views_p.index), "posterior_return": mu.reindex(views_p.index),
                          "view_method": method})
    return {"weights": weights, "reference": reference, "prior_returns": pi, "posterior_returns": mu, "views": views,
            "posterior_covariance": sigma_post, "tau": tau, "risk_aversion": risk_aversion}


def latest_calibrated_p_up(conn: sqlite3.Connection, targets: list[str], horizon: int, since: str | None = None,
                           require_calibrated: bool = True, until: str | None = None) -> dict[str, float]:
    """Dernière P(hausse) LIVE du CHAMPION de chaque cible à l'horizon donné (CO6 du 25/12 : avant, celle de n'importe quel run, un modèle
    battu ou abandonné compris) ; une cible sans champion n'a pas de vue. `since`, `until` : premier et dernier jour admis
    (`AAAA-MM-JJ`, inclus). Avec `until` (date passée), les lignes reconstituées après coup (`live_backfill`) sont écartées : personne ne les
    avait ce jour-là. Le titre est celui d'aujourd'hui, l'historique des titres n'est pas gardé. Par défaut, uniquement les lignes dont la `p_up`
    a réellement traversé le calibrateur d'export (`prediction.p_up_calibrated = 1`, migration 0037) : le drapeau de configuration
    `models.calibration` ne suffit pas, il ne dit pas que la prédiction du jour a été calibrée."""
    if not targets:
        return {}
    marks = ",".join("?" for _ in targets)
    calibrated = "AND p.p_up_calibrated = 1 " if require_calibrated else ""
    recent = "AND p.ts >= ? " if since else ""
    known = "AND p.ts < ? AND COALESCE(p.live_backfill, 0) = 0 " if until else ""
    next_day = (pd.Timestamp(until) + pd.Timedelta(days=1)).strftime("%Y-%m-%d") if until else None      # `ts` peut porter une heure
    # Clé primaire imposée : sinon SQLite peut parcourir l'index de toutes les lignes `live` pour chaque cible.
    sql = (
        "SELECT c.target, (SELECT p.p_up FROM prediction p INDEXED BY sqlite_autoindex_prediction_1 "
        f"WHERE p.trial_id = c.trial_id AND p.split = 'live' AND p.p_up IS NOT NULL {calibrated}{recent}{known}"
        "ORDER BY p.ts DESC LIMIT 1) "
        f"FROM champion c WHERE c.target IN ({marks}) AND c.horizon = ?")
    args = [v for v in (since, next_day) if v] + list(targets) + [horizon]
    return {target: float(p) for target, p in conn.execute(sql, args).fetchall() if p is not None}


def bl_overview(conn: sqlite3.Connection, horizon: int, as_of=None, lookback: int = 252, min_obs: int = 60, store=None,
                estimator: str = "ledoit_wolf", tau: float = DEFAULT_TAU, risk_aversion: float = DEFAULT_RISK_AVERSION,
                min_edge: float = 0.05, max_weight: float = 0.3, max_age_days: int | None = 14,
                require_calibrated: bool = True) -> dict:
    """Portefeuille Black-Litterman de l'univers complet, lu sur les prix DÉJÀ en cache (jamais de téléchargement : même
    discipline que `hrp_overview`) et sur les P(hausse) calibrées les plus récentes des champions, bornées elles aussi par `as_of`. Les actifs sans prix suffisant sont listés
    dans `skipped`."""
    from patrick.config import defaults as D
    from patrick.data.store import DataStore
    from patrick.tracking.covariance import point_in_time_covariance
    from patrick.tracking.hrp import hrp_weights

    empty = {"weights": pd.Series(dtype=float), "reference": pd.Series(dtype=float), "views": pd.DataFrame(),
             "n_assets": 0, "n_views": 0, "horizon": horizon, "as_of": as_of}
    store = store or DataStore()
    prices: dict[str, pd.Series] = {}
    skipped: list[str] = []
    for symbol in D.DEFAULT_UNIVERSE_YF_TICKERS:
        if not store.exists(f"raw_{symbol}"):
            skipped.append(symbol)
            continue
        prices[symbol] = store.load_price(symbol)
    if not prices:
        return {**empty, "skipped": sorted(skipped)}

    as_of_ts = pd.Timestamp(as_of) if as_of is not None else max(s.index.max() for s in prices.values())
    usable = {}
    for symbol, s in prices.items():
        trunc = s[s.index <= as_of_ts]
        if len(trunc) >= min_obs + 1:
            usable[symbol] = trunc
        else:
            skipped.append(symbol)
    if len(usable) < 2:
        return {**empty, "skipped": sorted(set(skipped)), "as_of": as_of_ts}
    try:
        cov_daily = point_in_time_covariance(usable, as_of=as_of_ts, lookback=lookback, min_obs=min_obs,
                                             estimator=estimator)
    except ValueError:
        return {**empty, "skipped": sorted(set(skipped) | set(usable)), "as_of": as_of_ts}

    # CO7 : à une date passée, les probabilités sont celles de cette date (l'âge maximal se compte depuis elle, pas depuis aujourd'hui).
    seen_from = as_of_ts if as_of is not None else pd.Timestamp(utc_today())
    since = (seen_from - pd.Timedelta(days=max_age_days)).strftime("%Y-%m-%d") if max_age_days else None
    until = as_of_ts.strftime("%Y-%m-%d") if as_of is not None else None
    p_up = pd.Series(latest_calibrated_p_up(conn, list(usable), horizon, since=since, until=until,
                                            require_calibrated=require_calibrated), dtype=float)
    reference = hrp_weights(cov_daily)
    from patrick.simulate import moves

    # C45 : tailles de hausse et de baisse à l'horizon sur les 5 dernières années connues au `as_of` (jamais au-delà).
    sizes = {symbol: moves.move_sizes(s, horizon, before=as_of_ts + pd.Timedelta(days=1), lookback=5 * TRADING_DAYS)
             for symbol, s in usable.items() if symbol in p_up.index}
    result = black_litterman(cov_daily * TRADING_DAYS, reference, p_up, horizon, tau, risk_aversion, min_edge, max_weight,
                             move_sizes=sizes)
    return {**result, "n_assets": len(usable), "n_views": len(result["views"]), "horizon": horizon, "as_of": as_of_ts,
            "skipped": sorted(set(skipped)), "covariance": estimator, "shrinkage": cov_daily.attrs.get("shrinkage"),
            "n_obs": cov_daily.attrs.get("n_obs"), "n_probabilities": len(p_up)}


def table_rows(result: dict) -> list[dict]:
    """Une ligne par actif, triées par poids Black-Litterman décroissant, pour l'affichage : poids de référence, poids final,
    écart en points, et la vue (probabilité, rendement visé, confiance) quand l'actif en a une."""
    views = result["views"]
    rows = []
    for symbol, weight in result["weights"].sort_values(ascending=False).items():
        view = views.loc[symbol] if symbol in views.index else None
        ref = float(result["reference"][symbol])
        rows.append({
            "symbol": symbol, "reference": ref, "weight": float(weight), "tilt_pts": (float(weight) - ref) * 100.0,
            "p_up": None if view is None else float(view["p_up"]),
            "view_return": None if view is None else float(view["view_return"]),
            "confidence": None if view is None else float(view["confidence"]),
        })
    return rows
