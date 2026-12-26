"""Combiner et juger des stratégies entre elles : SX13 (budget de risque), SX14 (chronologie), SX15 (double tri des signaux), SX18 (après publication)."""
from __future__ import annotations

import numpy as np
import pandas as pd

TD = 252


def _hac_t(x: np.ndarray, lags: int) -> tuple[float, float]:
    """Moyenne et statistique t de Newey et West."""
    n = len(x)
    e = x - x.mean()
    v = float(e @ e) / n
    for k in range(1, min(lags, n - 1) + 1):
        v += 2 * (1 - k / (lags + 1)) * float(e[k:] @ e[:-k]) / n
    return float(x.mean()), float(x.mean() / np.sqrt(v / n)) if v > 0 else float("nan")


# ---------------------------------------------------------------------------------------------------------------- SX13
def loss_correlation(r: np.ndarray) -> np.ndarray:
    """Corrélation des PERTES : semi-corrélation autour de zéro, sum(min(a,0) min(b,0)) normalisée. Semi-définie positive par construction."""
    d = np.minimum(r, 0.0)
    s = np.sqrt((d ** 2).sum(axis=0))
    s = np.where(s > 0, s, 1.0)
    out = (d / s).T @ (d / s)
    np.fill_diagonal(out, 1.0)
    return out


def equal_risk_weights(cov: np.ndarray, tol: float = 1e-10, max_iter: int = 200) -> np.ndarray:
    """Contributions au risque égales : minimum de n x'Cx / 2 - somme des log(x), convexe (Spinu, 2013), par la méthode de Newton amortie. Contrairement à
    `fund.risk_parity.erc_weights` (itération multiplicative), converge aussi quand des corrélations sont négatives : l'autre rendait des contributions
    inégales 49 mois sur 239 dans la mesure de SX13 (26/12/2026)."""
    n = len(cov)
    sd = np.sqrt(np.diag(cov))
    C = cov / np.outer(sd, sd) * n                                # calcul sur les corrélations : toutes les échelles à 1
    x = np.full(n, 1 / np.sqrt(n))
    for _ in range(max_iter):
        grad = C @ x - 1 / x
        step = np.linalg.solve(C + np.diag(1 / x ** 2), grad)
        size = float(np.sqrt(max(grad @ step, 0.0)))
        x = x - step / (1 + size)                                 # pas amorti : x reste positif, la fonction est auto-concordante
        if size < tol:
            break
    w = x / sd
    return w / w.sum()


def risk_budget_weights(rets: pd.DataFrame, method: str = "erc_loss", window: int = 504) -> pd.DataFrame:
    """Poids de chaque stratégie, décidés en fin de mois : `equal`, `erc` (contributions égales au risque) ou `erc_loss` (même calcul, corrélations
    remplacées par celles des pertes)."""
    from patrick.strategylab.weight_path import on_schedule

    sched = on_schedule(pd.DataFrame(1.0, index=rets.index, columns=rets.columns), "monthly").notna().any(axis=1).to_numpy()
    R = rets.to_numpy(dtype=float)
    out = np.full(R.shape, np.nan)
    for t in np.flatnonzero(sched):
        if t + 1 < window:
            continue
        win = R[t + 1 - window:t + 1]
        if method == "equal":
            out[t] = 1 / R.shape[1]
            continue
        sd = np.maximum(win.std(axis=0, ddof=1), 1e-8)
        corr = np.corrcoef(win, rowvar=False) if method == "erc" else loss_correlation(win)
        out[t] = equal_risk_weights(corr * np.outer(sd, sd))
    return pd.DataFrame(out, index=rets.index, columns=rets.columns)


def combine_returns(rets: pd.DataFrame, weights: pd.DataFrame, fee: float) -> pd.Series:
    """Rendement net de la combinaison : poids décidés en t, tenus à partir de t + 1 (gagnent en t + 2), changement de poids payé `fee`."""
    held = weights.ffill().fillna(0.0).shift(1).fillna(0.0)
    return (held.shift(1).fillna(0.0) * rets).sum(axis=1) - held.diff().abs().sum(axis=1).fillna(0.0) * fee


# ---------------------------------------------------------------------------------------------------------------- SX14
def own_trend_weights(rets: pd.DataFrame, window: int = 252) -> pd.DataFrame:
    """Une part égale par stratégie, coupée tant que son propre résultat cumulé sur `window` séances est négatif. Décision en fin de mois."""
    from patrick.strategylab.weight_path import on_schedule
    total = np.log1p(rets).rolling(window).sum()
    return on_schedule((total > 0).astype(float).where(total.notna()) / rets.shape[1], "monthly")


# ---------------------------------------------------------------------------------------------------------------- SX15
def double_sort(panel: pd.DataFrame, control: str, signal: str, outcome: str, bins: int = 3) -> pd.DataFrame:
    """Une ligne par date : écart de rendement entre haut et bas du `signal` À L'INTÉRIEUR de chaque tranche de `control`, puis moyenne des tranches
    (`all`) ; `raw` : le même écart sans contrôle. `panel` : une ligne par (date, instrument), colonne `date`."""
    rows = []
    for date, g in panel.dropna(subset=[control, signal, outcome]).groupby("date"):
        if len(g) < bins * bins * 2:
            continue
        cb = np.ceil(g[control].rank(method="first") / len(g) * bins)
        row: dict = {"date": date, "raw": _high_minus_low(g, signal, outcome, bins)}
        for b, part in g.groupby(cb):
            row[f"bin{int(b)}"] = _high_minus_low(part, signal, outcome, bins)
        row["all"] = float(np.mean([v for k, v in row.items() if k.startswith("bin")]))
        rows.append(row)
    return pd.DataFrame(rows).set_index("date") if rows else pd.DataFrame()


def _high_minus_low(g: pd.DataFrame, signal: str, outcome: str, bins: int) -> float:
    rank = g[signal].rank(method="first") / len(g)
    return float(g.loc[rank > 1 - 1 / bins, outcome].mean() - g.loc[rank <= 1 / bins, outcome].mean())


def fama_macbeth(panel: pd.DataFrame, signals: list[str], outcome: str, min_names: int = 20, lags: int = 4) -> pd.DataFrame:
    """Régression en coupe de `outcome` sur les rangs centrés (-0,5 à 0,5) de tous les `signals` ensemble, à chaque date ; moyenne et t de Newey et
    West des coefficients : ce que chaque signal ajoute aux autres."""
    coefs = []
    for _, g in panel.dropna(subset=[*signals, outcome]).groupby("date"):
        if len(g) < min_names:
            continue
        X = np.column_stack([np.ones(len(g)), g[signals].rank(pct=True).to_numpy() - 0.5])
        coefs.append(np.linalg.lstsq(X, g[outcome].to_numpy(dtype=float), rcond=None)[0][1:])
    C = np.array(coefs)
    rows = [(s, *_hac_t(C[:, i], lags), len(C)) for i, s in enumerate(signals)]
    return pd.DataFrame(rows, columns=["signal", "mean", "t", "dates"]).set_index("signal")


# ---------------------------------------------------------------------------------------------------------------- SX18
def decay_after(ret: pd.Series, published: str, n: int = 2000, mean_block: int = 20, seed: int = 18) -> dict:
    """Sharpe avant et après la date de publication, écart (après - avant) et intervalle à 95 % par bootstrap par blocs de chaque période."""
    from patrick.strategylab.robustness import stationary_bootstrap
    cut = pd.Timestamp(published)
    a, b = ret[ret.index < cut].to_numpy(dtype=float), ret[ret.index >= cut].to_numpy(dtype=float)
    if min(len(a), len(b)) < TD:
        return {"available": False, "before_days": len(a), "after_days": len(b)}

    def sharpe(x: np.ndarray) -> np.ndarray:
        return x.mean(axis=-1) / x.std(axis=-1, ddof=1) * np.sqrt(TD)

    draws = [sharpe(x[stationary_bootstrap(x, n, mean_block, seed + i)]) for i, x in enumerate((a, b))]
    gap = draws[1] - draws[0]
    return {"available": True, "before": float(sharpe(a)), "after": float(sharpe(b)), "gap": float(sharpe(b) - sharpe(a)),
            "low": float(np.percentile(gap, 2.5)), "high": float(np.percentile(gap, 97.5)), "before_days": len(a), "after_days": len(b)}
