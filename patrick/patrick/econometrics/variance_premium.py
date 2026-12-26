"""Prime de risque de variance (VO13).

`fund/vol_forecast.implied_vs_forecast` donne déjà le NIVEAU de la prime. Ici, son rendement : un swap de variance synthétique de strike
l'indice implicite au carré, tenu `horizon` séances, réalisé sur les rendements au carré. Gain du vendeur par unité de strike :
1 - variance réalisée / strike - coût. L'indice VIX n'est pas négociable à son niveau : c'est une étude, pas une stratégie.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.econometrics.sample_size import require


def variance_swap_returns(prices: pd.Series, implied: pd.Series, *, horizon: int = 21, cost_vol_points: float = 0.0, periods_per_year: int = 252,
                          offset: int = 0) -> pd.DataFrame:
    """Contrats SANS recouvrement : un contrat ouvert à la clôture t, réalisé de t+1 à t+`horizon`. `implied` en points de volatilité annualisée (20 = 20 %).
    Le coût est retiré du strike reçu par le vendeur. `offset` décale la date du premier contrat : un krach tombe ou non au milieu d'un contrat selon
    ce choix arbitraire, d'où l'intérêt de comparer plusieurs départs. Colonnes `strike`, `realized` (variances annualisées), `short_return`."""
    d = pd.concat([pd.Series(prices).rename("p"), pd.Series(implied).rename("iv")], axis=1, join="inner").dropna()
    d = d[(d > 0).all(axis=1)]
    require(len(d), 12 * horizon, "un swap de variance synthétique")
    r2 = np.log(d["p"]).diff().to_numpy() ** 2
    rows = []
    for t in range(offset, len(d) - horizon, horizon):
        iv = float(d["iv"].iloc[t])
        strike, received = (iv / 100) ** 2, (max(iv - cost_vol_points, 0.0) / 100) ** 2
        realized = periods_per_year / horizon * float(r2[t + 1:t + 1 + horizon].sum())
        rows.append((d.index[t], strike, realized, (received - realized) / strike))
    return pd.DataFrame(rows, columns=["date", "strike", "realized", "short_return"]).set_index("date")


def premium_summary(contracts: pd.DataFrame, *, horizon: int = 21, reps: int = 2000, seed: int = 0, periods_per_year: int = 252) -> dict:
    """Rendement moyen du vendeur, intervalle à 95 % par bootstrap de blocs de 3 contrats, Sharpe annualisé, asymétrie et pire contrat."""
    x = contracts["short_return"].dropna().to_numpy()
    require(len(x), 12, "un bilan de prime de variance", "Un contrat par horizon.")
    rng = np.random.default_rng(seed)
    n, block = len(x), 3
    start = rng.integers(0, n, size=(reps, -(-n // block)))
    means = x[(start[:, :, None] + np.arange(block)).reshape(reps, -1)[:, :n] % n].mean(axis=1)
    sd = float(x.std(ddof=1))
    if sd == 0:
        raise ValueError("Rendements constants : rien à résumer.")
    z = (x - x.mean()) / sd
    lo, hi = np.quantile(means, [0.025, 0.975])
    return {"mean": float(x.mean()), "ci95": (float(lo), float(hi)), "median": float(np.median(x)), "win_rate": float(np.mean(x > 0)),
            "sharpe": float(x.mean() / sd * np.sqrt(periods_per_year / horizon)), "skew": float(np.mean(z ** 3)), "worst": float(x.min()),
            "worst_date": contracts["short_return"].idxmin(), "n": n}
