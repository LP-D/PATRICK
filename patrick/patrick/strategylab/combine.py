"""Outils de comparaison du lot 8 des idées quant (`docs/research/quant-8-strategies-2026-12-26.md`) : parité de risque convergente (SX13),
double tri des signaux (SX15), avantage après publication (SX18). Les stratégies sans avantage ont été retirées ; leur code est au commit a1e7a71c."""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.core.perf import TRADING_DAYS as TD


def _hac_t(x: np.ndarray, lags: int) -> tuple[float, float]:
    """Moyenne et statistique t de Newey et West."""
    n = len(x)
    e = x - x.mean()
    v = float(e @ e) / n
    for k in range(1, min(lags, n - 1) + 1):
        v += 2 * (1 - k / (lags + 1)) * float(e[k:] @ e[:-k]) / n
    return float(x.mean()), float(x.mean() / np.sqrt(v / n)) if v > 0 else float("nan")


# ---------------------------------------------------------------------------------------------------------------- SX13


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
        for b in range(1, bins + 1):
            row[f"bin{b}"] = _high_minus_low(g.loc[cb == b], signal, outcome, bins)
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
    values, late = ret.to_numpy(dtype=float), np.asarray(ret.index >= cut)
    a, b = values[~late], values[late]
    if min(len(a), len(b)) < TD:
        return {"available": False, "before_days": len(a), "after_days": len(b)}

    def sharpe(x: np.ndarray) -> np.ndarray:
        return x.mean(axis=-1) / x.std(axis=-1, ddof=1) * np.sqrt(TD)

    draws = [sharpe(x[stationary_bootstrap(x, n, mean_block, seed + i)]) for i, x in enumerate((a, b))]
    gap = draws[1] - draws[0]
    return {"available": True, "before": float(sharpe(a)), "after": float(sharpe(b)), "gap": float(sharpe(b) - sharpe(a)),
            "low": float(np.percentile(gap, 2.5)), "high": float(np.percentile(gap, 97.5)), "before_days": len(a), "after_days": len(b)}
