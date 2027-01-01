"""D'où vient le résultat d'une étude ? Cinq lectures calculées sur le backtest déjà fait, sans le relancer.

* `excursions`    (IM12) : pire et meilleur moment de chaque opération pendant qu'elle était ouverte (MAE, MFE) ;
* `by_regime`     (AM12) : résultats selon la tendance et la volatilité du marché, connues la veille ;
* `decomposition` (QT14) : dérive du marché, choix des dates, liquidités, frais ; la somme est exacte ;
* `factor_model`  (QT12) : alpha et bêtas de facteurs, erreurs de Newey et West ;
* `random_picks`  (QT13) : les mêmes poids portés par des instruments tirés au hasard : même exposition, même rotation.
"""
from __future__ import annotations

import itertools
import math

import numpy as np
import pandas as pd

from patrick.core.perf import TRADING_DAYS as TD
from patrick.strategylab import limits
from patrick.strategylab.indicators import Market


# ------------------------------------------------------------------------------------------------------- MFE et MAE (IM12)
def excursions(trades: list[dict], m: Market, at: str = "close") -> None:
    """Ajoute `mfe` (meilleur gain latent, ≥ 0) et `mae` (pire perte latente, ≤ 0) à chaque opération, rapportés au prix d'entrée.

    Seules les séances où la position était tenue comptent. Entrée à la clôture : le haut et le bas de ce jour-là sont passés, on commence le
    lendemain. Sortie à l'ouverture : le haut et le bas du dernier jour sont postérieurs à la vente, seul le prix de sortie compte."""
    index = m.index
    cols: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    for tr in trades:
        s, px = tr["symbol"], tr.get("entry_price")
        if not px or s not in m.close.columns:
            tr["mfe"] = tr["mae"] = None
            continue
        if s not in cols:
            close = m.close[s].to_numpy(dtype=float)
            cols[s] = np.fmax(m.high[s].to_numpy(dtype=float), close), np.fmin(m.low[s].to_numpy(dtype=float), close)
        high, low = cols[s]
        a = int(index.searchsorted(pd.Timestamp(tr["entry"]))) + (0 if at == "open" else 1)
        b = a + int(tr["days"]) + (1 if at == "open" and not tr.get("exit") else 0)         # exclu
        out = float(tr["exit_price"]) if tr.get("exit_price") else px
        top = np.nanmax(np.append(high[a:b], [px, out]))
        bottom = np.nanmin(np.append(low[a:b], [px, out]))
        up, down = top / px - 1, bottom / px - 1
        tr["mfe"], tr["mae"] = (float(up), float(down)) if tr["side"] > 0 else (float(-down), float(-up))


def excursion_summary(trades: list[dict]) -> dict | None:
    """Médianes des gagnantes et des perdantes. `kept` : part du meilleur gain latent que les gagnantes ont gardée à la sortie (médiane)."""
    rows = [t for t in trades if t.get("mae") is not None and t.get("return") is not None and t.get("exit")]
    if len(rows) < 8:
        return None
    win, lose = [t for t in rows if t["return"] > 0], [t for t in rows if t["return"] <= 0]
    med = lambda values: float(np.median(values)) if values else None
    return {"n": len(rows), "winners": len(win), "losers": len(lose), "mae_winners": med([t["mae"] for t in win]), "mae_losers": med([t["mae"] for t in lose]),
            "mfe_winners": med([t["mfe"] for t in win]), "mfe_losers": med([t["mfe"] for t in lose]),
            "kept": med([t["return"] / t["mfe"] for t in win if t["mfe"] > 1e-9])}


# ------------------------------------------------------------------------------------------------------------ régimes (AM12)
TREND_DAYS, VOL_DAYS, VOL_HISTORY = 200, 60, 252
MIN_REGIME_DAYS = 60


def reference_curve(m: Market, benchmark: str) -> tuple[pd.Series, str]:
    """Le marché qui définit les régimes : la référence si c'est un instrument, sinon la moyenne équipondérée des instruments négociés."""
    if benchmark in m.close.columns:
        return m.close[benchmark].ffill(limit=5), benchmark
    ret = m.close[m.traded].pct_change(fill_method=None)
    if m.members is not None:
        ret = ret.where(m.members.shift(1, fill_value=False))
    ret = ret.mean(axis=1).fillna(0.0)
    return (1 + ret).cumprod(), "__EQUAL__"


def regimes(ref: pd.Series) -> pd.Series:
    """Régime de chaque séance, d'après la VEILLE : `up`/`down` (au-dessus ou non de la moyenne de 200 séances) et `calm`/`tense` (volatilité de
    60 séances sous ou au-dessus de sa médiane passée, au moins un an). None tant que l'historique manque."""
    ret = ref.pct_change(fill_method=None)
    trend = ref - ref.rolling(TREND_DAYS, min_periods=TREND_DAYS).mean()
    vol = ret.rolling(VOL_DAYS, min_periods=VOL_DAYS).std()
    gap = vol - vol.expanding(min_periods=VOL_HISTORY).median()
    known = trend.notna() & gap.notna()
    label = pd.Series(np.where(trend > 0, "up", "down"), index=ref.index) + "_" + pd.Series(np.where(gap > 0, "tense", "calm"), index=ref.index)
    return label.where(known).shift(1)


def by_regime(ret: pd.Series, bench: pd.Series | None, ref: pd.Series, ref_label: str, cash_rate: float = 0.0) -> dict:
    """Résultats quotidiens rangés par régime. `se` : erreur type du Sharpe annualisé (Lo 2002, rendements indépendants) : deux régimes dont les
    Sharpe diffèrent de moins de deux erreurs types ne se distinguent pas. `share_of_return` : part de la somme des rendements."""
    label = regimes(ref).reindex(ret.index)
    total, rows = float(ret[label.notna()].sum()), []
    for key in ("up_calm", "up_tense", "down_calm", "down_tense"):
        r = ret[label == key]
        row = {"key": key, "days": len(r), "enough": len(r) >= MIN_REGIME_DAYS}
        if row["enough"]:
            sd = float(r.std(ddof=1))
            sr = (float(r.mean()) - cash_rate / TD) / sd if sd > 0 else None
            b = bench.reindex(r.index).dropna() if bench is not None else pd.Series(dtype=float)
            row.update({"annual": float(r.mean() * TD), "vol": sd * math.sqrt(TD), "sharpe": sr * math.sqrt(TD) if sr is not None else None,
                        "se": math.sqrt((1 + sr * sr / 2) / len(r) * TD) if sr is not None else None, "worst": float(r.min()),
                        "bench_annual": float(b.mean() * TD) if len(b) >= MIN_REGIME_DAYS else None, "share_of_return": float(r.sum() / total) if total > 0 else None})
        rows.append(row)
    return {"reference": ref_label, "rows": rows, "unknown": int(label.isna().sum()), "min_days": MIN_REGIME_DAYS}


# ------------------------------------------------------------------------------------------------------- décomposition (QT14)
def decomposition(weights: pd.DataFrame, returns: pd.DataFrame, daily: pd.DataFrame) -> dict:
    """Rendement moyen annualisé découpé en quatre termes dont la somme est exacte.

    * `market` : poids moyen de chaque ligne × son rendement moyen, ce qu'aurait donné la même exposition sans jamais bouger ;
    * `timing` : le reste de Σ poids(veille) × rendement(jour), soit la covariance des poids et des rendements : le choix des dates ;
    * `cash`   : liquidités, financement, emprunt de titres et, pour une exécution à l'ouverture, l'écart entre ouverture et clôture ;
    * `costs`  : frais des ordres.
    Ce sont des moyennes arithmétiques : elles dépassent le rendement annualisé composé d'environ la moitié de la variance (`compounding`)."""
    W = weights.shift(1).fillna(0.0).to_numpy(dtype=float)
    R = returns.reindex(index=weights.index, columns=weights.columns).fillna(0.0).to_numpy(dtype=float)
    T = len(W)
    held = W * R
    market = W.mean(axis=0) * R.sum(axis=0)
    scale = TD / T
    gross, net = daily["ret_gross"].to_numpy(dtype=float), daily["ret"].to_numpy(dtype=float)
    out = {"market": market.sum(), "timing": held.sum() - market.sum(), "cash": gross.sum() - held.sum(), "costs": net.sum() - gross.sum(), "total": net.sum()}
    growth = float(np.prod(1 + net)) if (net > -1).all() else 0.0
    out = {k: float(v * scale) for k, v in out.items()}
    out["compounded"] = growth ** scale - 1 if growth > 0 else None
    out["compounding"] = out["compounded"] - out["total"] if growth > 0 else None
    out["exposure"] = float(W.sum(axis=1).mean())
    return out


# -------------------------------------------------------------------------------------------------------------- facteurs (QT12)
FACTOR_ETFS = ("SPY", "IWM", "IWD", "IWF", "IEF")
MIN_WEEKS = 104
HAC_LAGS = 4


def factor_returns(closes: dict[str, pd.Series]) -> pd.DataFrame:
    """Facteurs hebdomadaires bâtis sur des ETF américains : marché, taille (petites moins grandes), valeur (décotées moins croissance), taux.
    Hebdomadaires : au jour le jour, une place européenne réagit le lendemain de New York et les bêtas seraient trop faibles."""
    w = pd.DataFrame({s: weekly_returns(c) for s, c in closes.items()})
    return pd.DataFrame({"market": w["SPY"], "size": w["IWM"] - w["SPY"], "value": w["IWD"] - w["IWF"], "bonds": w["IEF"]}).dropna()


def weekly_returns(close: pd.Series) -> pd.Series:
    return close.dropna().resample("W-FRI").last().pct_change(fill_method=None)


def factor_model(ret: pd.Series, closes: dict[str, pd.Series], cash_rate: float = 0.0) -> dict:
    """Excédent hebdomadaire de la stratégie régressé sur les facteurs (marché et taux au-delà des liquidités). L'alpha annualisé est ce que les
    facteurs n'expliquent pas ; il ne veut dire quelque chose que si son intervalle exclut zéro."""
    import statsmodels.api as sm

    missing = [s for s in FACTOR_ETFS if closes.get(s) is None]
    if missing:
        return {"available": False, "reason": "no_prices", "missing": missing}
    y = ((1 + ret).resample("W-FRI").prod() - 1).iloc[1:]                    # première semaine souvent incomplète
    X = factor_returns(closes)
    both = pd.concat([y.rename("y"), X], axis=1, join="inner").dropna()
    if len(both) < MIN_WEEKS:
        return {"available": False, "reason": "short", "n": len(both), "needed": MIN_WEEKS}
    if both["y"].std() < 1e-9:
        return {"available": False, "reason": "flat"}
    rf = cash_rate / 52
    both["y"] -= rf
    both[["market", "bonds"]] -= rf
    fit = sm.OLS(both["y"], sm.add_constant(both[list(X.columns)])).fit(cov_type="HAC", cov_kwds={"maxlags": HAC_LAGS})
    ci = fit.conf_int()
    row = lambda k, scale=1.0: {"key": "alpha" if k == "const" else k, "value": float(fit.params[k] * scale), "low": float(ci.loc[k, 0] * scale), "high": float(ci.loc[k, 1] * scale),
                                "t": float(fit.tvalues[k]), "p": float(fit.pvalues[k])}
    return {"available": True, "n": len(both), "start": both.index[0].date().isoformat(), "end": both.index[-1].date().isoformat(), "r2": float(fit.rsquared),
            "alpha": row("const", 52.0), "betas": [row(k) for k in X.columns]}


# --------------------------------------------------------------------------------------------- instruments au hasard (QT13)
MIN_PICKS = 4


def random_picks(weights: pd.DataFrame, returns: pd.DataFrame, close: pd.DataFrame, n: int = 300, seed: int = 17) -> dict:
    """Les poids de chaque ligne sont portés, sur toute l'étude, par un autre instrument tiré au hasard (permutation des colonnes).

    L'exposition, le nombre de lignes, les dates et la rotation sont donc IDENTIQUES à ceux de la stratégie, séance par séance : seul change
    l'instrument. C'est le complément de `robustness.random_timing`, qui garde les instruments et change les dates. Seuls les instruments cotés
    pendant toute l'étude sont échangés ; il en faut `MIN_PICKS`. Sharpe avant frais des deux côtés."""
    from patrick.strategylab.robustness import _sharpe
    px = close.reindex(index=weights.index, columns=weights.columns)
    whole = np.flatnonzero((px.ffill(limit=5).notna().mean() > 0.99).to_numpy())
    if len(whole) < MIN_PICKS:
        return {"available": False, "reason": "few", "n_instruments": len(whole), "needed": MIN_PICKS}
    W = np.vstack([np.zeros((1, weights.shape[1])), weights.to_numpy(dtype=float)[:-1]])
    R = returns.reindex(index=weights.index, columns=weights.columns).fillna(0.0).to_numpy(dtype=float)
    fixed = np.setdiff1d(np.arange(W.shape[1]), whole)
    base = (W[:, fixed] * R[:, fixed]).sum(axis=1)
    # produit croisé : colonne i portée par l'instrument j ; un tirage n'est plus qu'une somme de colonnes
    actual = _sharpe(base + (W[:, whole] * R[:, whole]).sum(axis=1))
    K, rng = len(whole), np.random.default_rng(seed)
    if K <= 5:                                                       # peu de permutations : toutes, sauf la stratégie elle-même
        perms = [p for p in itertools.permutations(range(K)) if p != tuple(range(K))]
    else:
        perms = [rng.permutation(K) for _ in range(n)]
    sims = []
    for p in perms:
        limits.checkpoint()
        sims.append(_sharpe(base + (W[:, whole] * R[:, whole[np.asarray(p)]]).sum(axis=1)))
    sims_ = np.array([x for x in sims if math.isfinite(x)])
    if not len(sims_) or not math.isfinite(actual):
        return {"available": False, "reason": "flat"}
    if sims_.std() < 1e-6:                                           # poids tous égaux en permanence : aucun choix à juger
        return {"available": False, "reason": "no_choice"}
    counts, edges = np.histogram(sims_, bins=24)
    return {"available": True, "actual": actual, "p_value": float((1 + (sims_ >= actual - 1e-12).sum()) / (len(sims_) + 1)), "n": len(sims_), "n_instruments": K,
            "percentiles": {str(q): float(np.percentile(sims_, q)) for q in (5, 25, 50, 75, 95)}, "hist": {"counts": counts.tolist(), "edges": edges.tolist()}}
