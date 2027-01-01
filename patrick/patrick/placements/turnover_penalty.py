"""Pénalité de rotation dans l'optimisation (AL10) : `min γ/2 w'Cw - m'w + λ Σ|w - w détenu|`, poids positifs de somme 1.

La norme L1 crée une zone sans échange : une ligne ne bouge que si le gain dépasse le coût. `tuned` choisit λ à chaque révision d'après le
Sharpe net de frais des révisions PASSÉES de chaque λ, jamais d'après les mois à venir.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.core.lazy import lazy_module
from patrick.placements import oos_judge
from patrick.placements.optimize import clean_weights, shrunk_cov

_scipy_optimize = lazy_module("scipy.optimize")

GRID = (0.0, 0.002, 0.005, 0.01, 0.02, 0.05)
AVERSION = 5.0
WARMUP = 60                       # mois jugés avant de choisir λ ; d'ici là, la valeur centrale de la grille


def penalised_weights(C: np.ndarray, held: np.ndarray | None, lam: float, m: np.ndarray | None = None, gamma: float = AVERSION) -> np.ndarray:
    """Solution exacte (programme quadratique convexe) ; sans portefeuille détenu, la pénalité est ignorée."""
    C = np.asarray(C, dtype=float)
    n = len(C)
    m = np.zeros(n) if m is None else np.asarray(m, dtype=float)
    base = np.zeros(n) if held is None else np.asarray(held, dtype=float)
    lam = 0.0 if held is None else lam
    S = np.hstack([np.eye(n), -np.eye(n)])                    # w = détenu + achats - ventes
    slope = lambda x: gamma * C @ (base + S @ x) - m
    res = _scipy_optimize.minimize(
        lambda x: float(gamma / 2 * (base + S @ x) @ C @ (base + S @ x) - m @ (base + S @ x) + lam * x.sum()),
        np.concatenate([np.full(n, 1 / n), np.zeros(n)]) if held is None else np.zeros(2 * n), jac=lambda x: S.T @ slope(x) + lam,
        bounds=[(0, 1)] * n + [(0, float(b)) for b in base], method="SLSQP", options={"maxiter": 500, "ftol": 1e-13},
        constraints=[{"type": "eq", "fun": lambda x: (base + S @ x).sum() - 1, "jac": lambda x: S.sum(axis=0)}])
    w = np.clip(base + S @ res.x, 0, None)
    return w / w.sum()


def tuned(R: pd.DataFrame, cash: str, grid: tuple[float, ...] = GRID, window: int = oos_judge.WINDOW, step: int = oos_judge.STEP,
          cost: float = oos_judge.COST) -> tuple[dict[int, pd.Series], dict[int, float]]:
    """Variance minimale pénalisée : `(poids visés par rang, λ retenu par rang)`, à passer à `oos_judge.judge(extra=...)`."""
    def method(lam: float):
        def fn(train, cash, held):
            risky = train.drop(columns=cash)
            prev = None if held is None else held.reindex(risky.columns).to_numpy()
            return pd.Series(penalised_weights(shrunk_cov(risky), None if prev is None else prev / prev.sum(), lam), index=risky.columns)
        return fn

    plans = {lam: oos_judge.schedule(R, method(lam), cash, window, step) for lam in grid}
    paths = {lam: oos_judge.simulate(R, plan, cash, window, cost).net - R[cash].iloc[window:] for lam, plan in plans.items()}
    out, chosen, held = {}, {}, None
    for t in range(window, len(R), step):
        past = t - window
        lam = max(grid, key=lambda k: float(oos_judge.sharpe(paths[k].iloc[:past].to_numpy()))) if past >= WARMUP else grid[len(grid) // 2]
        w = clean_weights(method(lam)(R.iloc[t - window:t], cash, held).reindex(R.columns).fillna(0.0))
        out[t], chosen[t] = w, lam
        grown = w * (1 + R.iloc[t:t + step]).prod()
        held = grown / grown.sum()
    return out, chosen
