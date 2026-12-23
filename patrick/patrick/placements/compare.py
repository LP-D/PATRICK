"""Banc de comparaison hors échantillon des objectifs d'optimisation (QT41 à QT43) sur des données synthétiques ou publiques.

    python -m patrick.placements.compare --regime stable --seeds 8
    python -m patrick.placements.compare --csv prix_publics.csv --cash CASH

Chaque méthode est réoptimisée tous les 12 mois sur les 60 mois précédents et plus (fenêtre croissante), puis jugée sur les 12 suivants. Les
trois nouveautés sont comparées à leur plus proche équivalent existant, sur les mêmes mois : c'est la différence qui compte, pas le niveau.
Aucun jeu de données importé dans l'application n'est lu.
"""
from __future__ import annotations

import argparse
import json
from collections.abc import Callable
from functools import partial
from itertools import pairwise

import numpy as np
import pandas as pd

from patrick.placements import optimize
from patrick.placements.stats import FREQ

REGIMES = ("stable", "crises", "indiscernable")
PAIRS = (("robust_sharpe", "max_sharpe"), ("min_cdar", "min_vol"), ("resampled_mid", "frontier_mid"))
CASH = "cash"


def synthetic(regime: str, seed: int, months: int = 180, funds: int = 8) -> pd.DataFrame:
    """`stable` : primes de risque différentes et constantes ; `crises` : un mois sur 40 ouvre une chute commune de 3 mois, plus forte pour les
    supports risqués ; `indiscernable` : même Sharpe pour tous, le passé n'apprend rien sur les moyennes."""
    rng = np.random.default_rng([REGIMES.index(regime), seed])
    vol = np.linspace(0.01, 0.055, funds)
    sharpe = np.full(funds, 0.12) if regime == "indiscernable" else rng.uniform(0.02, 0.22, funds)
    beta = rng.uniform(0.3, 0.9, funds)
    common = rng.standard_normal(months)
    X = 0.0015 + vol * (sharpe + beta * common[:, None] + np.sqrt(1 - beta ** 2) * rng.standard_normal((months, funds)))
    if regime == "crises":
        for start in np.flatnonzero(rng.random(months) < 1 / 40):
            X[start:start + 3] -= vol * 1.8
    out = pd.DataFrame(np.maximum(X, -0.6), columns=[f"f{i}" for i in range(funds)], index=pd.date_range("2010-01-31", periods=months, freq="ME"))
    out[CASH] = 0.0015
    return out


def _middle(which: str, draws: int, R: pd.DataFrame, cash: str, cap: float) -> pd.Series:
    got = optimize.resampled_frontier(R, cash, cap, draws=draws if which == "weights" else 0, ranks=3)
    return pd.Series(got[which][1], index=got["columns"])


def methods(draws: int = 20) -> dict[str, Callable[[pd.DataFrame, str, float], pd.Series]]:
    known = {name: partial(optimize.OPTIMIZERS[name], k=4) for name in ("equal", "min_vol", "max_sharpe", "robust_sharpe", "min_cdar")}
    return {**known, "frontier_mid": partial(_middle, "classic", draws), "resampled_mid": partial(_middle, "weights", draws)}


def out_of_sample(R: pd.DataFrame, cash: str, fn: Callable, cap: float = 1.0, min_train: int = 60, step: int = 12) -> dict:
    parts, held = [], []
    for end in range(min_train, len(R) - step + 1, step):
        w = optimize.clean_weights(fn(R.iloc[:end], cash, cap))
        parts.append(R.iloc[end:end + step] @ w)
        held.append(w.to_numpy())
    p = pd.concat(parts)
    excess = p - R.loc[p.index, cash]
    turnover = [0.5 * np.abs(b - a).sum() for a, b in pairwise(held)]
    return {"cagr": optimize.cagr(p), "vol": float(p.std() * np.sqrt(FREQ)), "sharpe": float(excess.mean() / max(excess.std(), 1e-12) * np.sqrt(FREQ)),
            "cdar": optimize.cdar(p.to_numpy()), "max_dd": optimize.mdd_series(p), "turnover": float(np.mean(turnover)) if turnover else 0.0,
            "months": len(p)}


def run(panels: list[tuple[pd.DataFrame, str]], draws: int = 20) -> dict:
    rows = {name: [out_of_sample(R, cash, fn) for R, cash in panels] for name, fn in methods(draws).items()}
    fields = ("cagr", "vol", "sharpe", "cdar", "max_dd", "turnover")
    table = {name: {f: float(np.mean([r[f] for r in got])) for f in fields} for name, got in rows.items()}
    pairs = {}
    for new, old in PAIRS:
        for f in ("sharpe", "cdar", "turnover"):
            d = np.array([a[f] - b[f] for a, b in zip(rows[new], rows[old], strict=True)])
            pairs[f"{new} - {old} : {f}"] = {"mean": float(d.mean()), "se": float(d.std(ddof=1) / np.sqrt(len(d))) if len(d) > 1 else None,
                                                 "share_better": float(((d > 0) if f == "sharpe" else (d < 0)).mean())}
    return {"panels": len(panels), "months": rows["equal"][0]["months"], "table": table, "pairs": pairs}


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--regime", choices=REGIMES)
    ap.add_argument("--seeds", type=int, default=8)
    ap.add_argument("--draws", type=int, default=20)
    ap.add_argument("--csv", help="cours de fin de mois, une colonne par support, dates en première colonne")
    ap.add_argument("--cash", default=CASH)
    args = ap.parse_args(argv)
    if args.csv:
        panels = [(pd.read_csv(args.csv, index_col=0, parse_dates=True).pct_change(fill_method=None).dropna(), args.cash)]
    else:
        panels = [(synthetic(args.regime or "stable", seed), CASH) for seed in range(args.seeds)]
    print(json.dumps(run(panels, args.draws), indent=1))


if __name__ == "__main__":
    main()
