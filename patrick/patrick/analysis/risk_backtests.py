"""Juger une VaR et une perte extrême (ES) annoncées la veille (lot 6 des 200 idées quant, ADR 0066).

* `fz_loss`, `compare_fz`  : score conjoint de Fissler et Ziegel, écart entre deux modèles testé par Diebold et Mariano (RM5) ;
* `dynamic_quantile`       : les dépassements sont-ils imprévisibles ? Engle et Manganelli (2004) (RM6) ;
* `multi_quantile`         : la queue entière, à plusieurs niveaux à la fois ; Kratz, Lok et McNeil (2018) (RM7) ;
* `model_range`            : fourchette des VaR des modèles que les tests ne rejettent pas (RM25).

Kupiec, Christoffersen et le test d'Acerbi et Szekely existent déjà (`econometrics/forecast_eval.py`, `risk_models.py`). VaR et ES : pertes
positives, alignées jour à jour sur les rendements.
"""
from __future__ import annotations

import math
from itertools import pairwise

import numpy as np

from patrick.core.lazy import lazy_module

stats = lazy_module("scipy.stats")

MIN_EXPECTED = 2.5              # dépassements attendus sous lesquels aucun test de fréquence n'est rendu (même règle que `portfolio_risk`)


def _aligned(*arrays) -> list[np.ndarray]:
    out = [np.asarray(a, dtype=float) for a in arrays]
    if len({len(a) for a in out}) != 1:
        raise ValueError("Rendements et prévisions doivent avoir la même longueur.")
    ok = np.all([np.isfinite(a) for a in out], axis=0)
    return [a[ok] for a in out]


# --------------------------------------------------------------------------------------------- score de Fissler et Ziegel (RM5)
def fz_loss(returns, var, es, level: float) -> np.ndarray:
    """Score FZ0 (Patton, Ziegel et Chen 2019) de chaque jour : minimal en moyenne pour la vraie paire (VaR, ES). Plus bas = mieux.

    Un écart entre deux modèles ne change pas si l'on change l'unité des rendements. NaN si l'ES annoncée n'est pas positive."""
    r, v, e = np.asarray(returns, dtype=float), np.asarray(var, dtype=float), np.asarray(es, dtype=float)
    p = 1.0 - level
    safe = np.where(e > 0, e, np.nan)
    return np.where(r <= -v, (-v - r) / (p * safe), 0.0) + v / safe + np.log(safe) - 1.0


def compare_fz(returns, candidate: tuple, reference: tuple, level: float) -> dict:
    """Le candidat (VaR, ES) a-t-il un meilleur score que la référence ? `gap` < 0 : oui. `p` : bilatéral, Diebold et Mariano à un jour.

    Refusé (`available` faux) sous `MIN_EXPECTED` dépassements attendus : le score ne dépend alors que d'un ou deux jours."""
    from patrick.validation.diebold_mariano import diebold_mariano
    r, v1, e1, v0, e0 = _aligned(returns, *candidate, *reference)
    n, need = len(r), max(100, math.ceil(MIN_EXPECTED / (1.0 - level)))
    if n < need:
        return {"available": False, "reason": "too_few_days", "n": n, "needed": need}
    a, b = fz_loss(r, v1, e1, level), fz_loss(r, v0, e0, level)
    ok = np.isfinite(a) & np.isfinite(b)
    if ok.sum() < need:
        return {"available": False, "reason": "es_not_positive", "n": int(ok.sum()), "needed": need}
    dm = diebold_mariano(a[ok], b[ok], h=1)
    return {"available": True, "n": int(ok.sum()), "score": float(a[ok].mean()), "score_ref": float(b[ok].mean()), "gap": float((a - b)[ok].mean()),
            "p": None if math.isnan(dm["p_value"]) else float(dm["p_value"])}


# ------------------------------------------------------------------------------------------------ quantile dynamique (RM6)
def _dq(hits: np.ndarray, var: np.ndarray, p: float, lags: int) -> tuple[np.ndarray, int]:
    """Statistique DQ sur le dernier axe de `hits` (tirages × jours)."""
    h = np.atleast_2d(hits).astype(float) - p
    n = h.shape[1] - lags
    v = var[lags:] / var.mean() - 1.0 if var.mean() > 0 else np.zeros(n)
    use_var = float(np.ptp(v)) > 1e-9
    X = np.stack([np.ones((len(h), n)), *[h[:, lags - i:-i] for i in range(1, lags + 1)], *([np.broadcast_to(v, (len(h), n))] if use_var else [])], axis=-1)
    y = h[:, lags:]
    Xt = X.transpose(0, 2, 1)
    xy = (Xt @ y[:, :, None])[:, :, 0]
    beta = (np.linalg.pinv(Xt @ X, hermitian=True) @ xy[:, :, None])[:, :, 0]
    return (beta * xy).sum(axis=1) / (p * (1 - p)), X.shape[-1]


def dynamic_quantile(returns, var, level: float, lags: int = 4, n_sim: int = 1000, seed: int = 0) -> dict:
    """Test de quantile dynamique : ni les dépassements des `lags` derniers jours ni la VaR du jour ne doivent prévoir le dépassement du jour.

    Christoffersen ne voit que deux dépassements consécutifs ; ce test voit aussi un regroupement à quelques jours et une VaR trop basse
    seulement quand elle est basse. `p_asymptotic` : khi-deux ; `p` : loi simulée avec des dépassements indépendants, la seule fiable à 99 %
    où les dépassements sont rares (taille mesurée dans `tests/analysis/test_risk_backtests.py`)."""
    r, v = _aligned(returns, var)
    p, need = 1.0 - level, max(100, math.ceil(MIN_EXPECTED / (1.0 - level)))
    if len(r) < need + lags:
        return {"available": False, "reason": "too_few_days", "n": len(r), "needed": need + lags}
    hits = r < -v
    stat, k = _dq(hits, v, p, lags)
    rng = np.random.default_rng(seed)
    sims = np.concatenate([_dq(rng.random((100, len(r))) < p, v, p, lags)[0] for _ in range(math.ceil(n_sim / 100))])
    obs = float(stat[0])
    return {"available": True, "n": len(r), "breaches": int(hits.sum()), "stat": obs, "df": k, "p_asymptotic": float(stats.chi2.sf(obs, k)),
            "p": float((1 + (sims >= obs - 1e-9).sum()) / (1 + len(sims)))}


# ----------------------------------------------------------------------------------------------------- multi-quantiles (RM7)
def tail_levels(base: float = 0.975, n: int = 4) -> list[float]:
    """Niveaux de l'article : `n` niveaux à égale distance entre `base` et 1. À 97,5 % et n = 4 : 97,5, 98,125, 98,75 et 99,375 %."""
    return [base + j * (1.0 - base) / n for j in range(n)]


def multi_quantile(returns, vars_by_level: dict[float, np.ndarray]) -> dict:
    """Test multinomial : les jours tombent-ils entre les VaR successives aussi souvent qu'annoncé ? Approximation de Nass (1959), que l'article
    recommande parce que les cases attendues sont petites. Juger plusieurs quantiles juge implicitement la perte moyenne au-delà."""
    levels = sorted(vars_by_level)
    if len(levels) < 2:
        raise ValueError("Il faut au moins deux niveaux de VaR.")
    r, *vs = _aligned(returns, *[vars_by_level[lv] for lv in levels])
    if any((b < a - 1e-12).any() for a, b in pairwise(vs)):
        raise ValueError("Une VaR d'un niveau plus haut est plus petite qu'une autre d'un niveau plus bas.")
    probs = np.diff([0.0, *levels, 1.0])
    n = len(r)
    need = math.ceil(1.0 / probs.min())
    if n < need:
        return {"available": False, "reason": "too_few_days", "n": n, "needed": need}
    cell = np.sum([r < -v for v in vs], axis=0)
    observed = np.bincount(cell, minlength=len(probs))
    expected = n * probs
    s = float(((observed - expected) ** 2 / expected).sum())
    k = len(probs) - 1
    c = 2 * k / (2 * k - (k * k + 4 * k + 1) / n + (1 / probs).sum() / n)
    return {"available": True, "n": n, "levels": levels, "observed": observed.tolist(), "expected": expected.tolist(), "stat": s, "df": c * k,
            "p": float(stats.chi2.sf(c * s, c * k))}


# --------------------------------------------------------------------------------------------- incertitude du modèle (RM25)
def model_range(returns, forecasts: dict[str, dict], level: float, alpha: float = 0.05) -> dict:
    """Fourchette des VaR de demain parmi les modèles que ni Kupiec ni le quantile dynamique ne rejettent au seuil `alpha`.

    `forecasts` : nom → {"var": tableau de longueur n + 1}. Ne pas rejeter n'est pas prouver : un modèle peu testé reste dans la fourchette.
    `available` faux si tous sont rejetés ou si les jours communs manquent, avec la raison."""
    from patrick.econometrics.forecast_eval import kupiec_pof
    r = np.asarray(returns, dtype=float)
    n = len(r)
    if not forecasts or any(len(f["var"]) != n + 1 for f in forecasts.values()):
        raise ValueError("Chaque modèle doit donner n + 1 VaR, la dernière pour demain.")
    common = np.all([np.isfinite(f["var"][:n]) for f in forecasts.values()], axis=0)
    need = max(100, math.ceil(MIN_EXPECTED / (1.0 - level))) + 4
    if common.sum() < need:
        return {"available": False, "reason": "too_few_days", "n": int(common.sum()), "needed": need, "models": []}
    rows = []
    for name, f in forecasts.items():
        v = np.asarray(f["var"], dtype=float)
        pk = kupiec_pof(r[common] < -v[:n][common], 1.0 - level)["pvalue"]
        pd_ = dynamic_quantile(r[common], v[:n][common], level)["p"]
        rows.append({"model": name, "var_next": float(v[n]), "p_kupiec": float(pk), "p_dq": pd_, "kept": bool(pk >= alpha and pd_ >= alpha)})
    kept = sorted(row["var_next"] for row in rows if row["kept"] and math.isfinite(row["var_next"]))
    out = {"n": int(common.sum()), "level": level, "models": rows}
    if not kept:
        return {**out, "available": False, "reason": "all_rejected"}
    return {**out, "available": True, "kept": len(kept), "low": kept[0], "median": float(np.median(kept)), "high": kept[-1],
            "spread": kept[-1] / kept[0] - 1.0 if kept[0] > 0 else None}
