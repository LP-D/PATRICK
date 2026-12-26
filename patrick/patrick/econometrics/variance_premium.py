"""Prime de risque de variance (VO13) et pente du VIX comme signal de régime (VO14).

VO13 : `fund/vol_forecast.implied_vs_forecast` donne déjà le NIVEAU de la prime. Ici, son rendement : un swap de variance synthétique de strike
l'indice implicite au carré, tenu `horizon` séances, réalisé sur les rendements au carré. Gain du vendeur par unité de strike :
1 - variance réalisée / strike - coût. L'indice VIX n'est pas négociable à son niveau : c'est une étude, pas une stratégie.

VO14 : jours où un signal dépasse un seuil (VIX / VIX3M > 1 : la volatilité proche vaut plus que la lointaine) et rendements suivants. Les jours
d'un même épisode se recouvrent ; la p-value vient de rotations circulaires du signal, qui gardent la longueur des épisodes et la dépendance.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.econometrics.sample_size import require

HORIZONS = (1, 5, 21, 63)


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


def episodes(active: pd.Series) -> pd.DataFrame:
    """Début, fin et longueur de chaque suite de jours où `active` est vrai."""
    a = pd.Series(active).fillna(False).astype(bool)
    edges = np.flatnonzero(np.diff(np.concatenate([[0], a.to_numpy().astype(int), [0]])))
    return pd.DataFrame([{"start": a.index[i], "end": a.index[j - 1], "length": int(j - i)} for i, j in zip(edges[::2], edges[1::2], strict=True)],
                        columns=["start", "end", "length"])


def signal_event_study(active: pd.Series, prices: pd.Series, *, horizons: tuple[int, ...] = HORIZONS, first_day_only: bool = False, reps: int = 1000,
                       seed: int = 0) -> dict:
    """Rendement logarithmique moyen de t à t+h après un jour actif, moins celui des autres jours. Signal connu à la clôture t, position prise à t+1 clôture :
    le rendement mesuré va de t+1 à t+1+h. `first_day_only` : seulement le premier jour de chaque épisode."""
    d = pd.concat([pd.Series(active).rename("a"), pd.Series(prices).rename("p")], axis=1, join="inner").dropna()
    require(len(d), 250, "une étude de signal")
    a = d["a"].astype(bool).to_numpy()
    if first_day_only:
        a = a & ~np.concatenate([[False], a[:-1]])
    n_active = int(a.sum())
    if n_active < 5 or n_active > len(d) - 5:
        raise ValueError(f"Signal actif {n_active} jours sur {len(d)} : comparaison impossible.")
    logp = np.log(d["p"].to_numpy(dtype=float))
    rng, rows = np.random.default_rng(seed), []
    shifts = rng.integers(20, len(d) - 20, size=reps)
    for h in horizons:
        m = len(logp) - 1 - h
        fwd = logp[1 + h:] - logp[1:m + 1]

        def gap(mask, fwd=fwd, m=m):
            mk = mask[:m]
            return fwd[mk].mean() - fwd[~mk].mean() if 0 < mk.sum() < m else 0.0

        observed = gap(a)
        null = np.array([gap(np.roll(a, s)) for s in shifts])
        rows.append({"horizon": h, "after": float(fwd[a[:m]].mean()), "otherwise": float(fwd[~a[:m]].mean()), "gap": float(observed),
                     "pvalue": float((1 + np.sum(np.abs(null - null.mean()) >= abs(observed - null.mean()))) / (reps + 1)), "n": int(a[:m].sum())})
    ep = episodes(pd.Series(d["a"].astype(bool)))
    return {"rows": rows, "n_days": int(d["a"].astype(bool).sum()), "n_episodes": len(ep), "episodes": ep, "n_obs": len(d)}
