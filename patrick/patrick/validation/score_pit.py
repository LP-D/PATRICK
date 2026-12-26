"""Prévisions de densité jugées par leur PIT (PC22) : Berkowitz (2001) et Knüppel (2015).

PIT = répartition prévue, lue à la valeur réalisée : uniforme sur [0, 1] si la densité est juste. Berkowitz teste Φ⁻¹(PIT) ~ N(0, 1)
indépendants : à horizon h > 1 les PIT se chevauchent et il rejette une densité JUSTE. Knüppel teste les moments de la PIT standardisée avec
une variance de long terme : la dépendance est admise. Au-delà de h = 1, seul le second se lit."""
from __future__ import annotations

import numpy as np

MIN_BLOCKS = 15


def pit_from_sample(y, point, residuals) -> np.ndarray:
    """PIT de la loi `point + résidus` (celle de `models.value.ValueModel`), lissée pour ne jamais valoir 0 ni 1."""
    r = np.sort(np.asarray(residuals, dtype=float).ravel())
    z = np.asarray(y, dtype=float).ravel() - np.asarray(point, dtype=float).ravel()
    rank = (np.searchsorted(r, z, side="left") + np.searchsorted(r, z, side="right")) / 2
    return (rank + 0.5) / (len(r) + 1)


def berkowitz_test(pit) -> dict:
    """Rapport de vraisemblance à 3 degrés : moyenne 0, variance 1, autocorrélation d'ordre 1 nulle. Valable à h = 1 seulement."""
    from scipy import stats

    u = np.asarray(pit, dtype=float)
    z = stats.norm.ppf(np.clip(u[np.isfinite(u)], 1e-9, 1 - 1e-9))
    if len(z) < 30:
        return {"stat": np.nan, "p_value": np.nan, "mean": np.nan, "sd": np.nan, "rho": np.nan, "n": len(z)}
    lag, cur = z[:-1], z[1:]
    X = np.column_stack([np.ones(len(lag)), lag])
    beta = np.linalg.lstsq(X, cur, rcond=None)[0]
    s2 = float(np.mean((cur - X @ beta) ** 2))                       # vraisemblance conditionnelle à la première ligne
    ll1 = -0.5 * len(cur) * (np.log(2 * np.pi * s2) + 1)
    ll0 = float(stats.norm.logpdf(cur).sum())
    stat = max(2 * (ll1 - ll0), 0.0)
    return {"stat": float(stat), "p_value": float(stats.chi2.sf(stat, 3)), "mean": float(z.mean()), "sd": float(z.std()),
            "rho": float(beta[1]), "n": len(z)}


def _long_run_cov(d: np.ndarray, lags: int) -> np.ndarray:
    n = len(d)
    c = d - d.mean(axis=0)
    cov = c.T @ c / n
    for j in range(1, min(lags, n - 1) + 1):
        g = c[j:].T @ c[:-j] / n
        cov = cov + (1 - j / (lags + 1)) * (g + g.T)
    return cov


def knuppel_test(pit, horizon: int = 1) -> dict:
    """Test des quatre premiers moments de S = √12 (PIT - ½), chi² à 4 degrés, variance de long terme de Bartlett.

    Moments impairs et pairs sont traités à part (leurs estimateurs sont non corrélés sous H0), comme la statistique α⁰₁₂₃₄ de l'article.
    NaN sous `MIN_BLOCKS` blocs indépendants (n / h)."""
    from scipy import stats

    u = np.asarray(pit, dtype=float)
    u = u[np.isfinite(u)]
    n, h = len(u), max(int(horizon), 1)
    if n / h < MIN_BLOCKS:
        return {"stat": np.nan, "p_value": np.nan, "n": n}
    s = np.sqrt(12) * (u - 0.5)
    d = np.column_stack([s, s ** 2 - 1, s ** 3, s ** 4 - 9 / 5])
    lags = 0 if h == 1 else int(np.ceil(1.5 * h))
    stat = 0.0
    for cols in ([0, 2], [1, 3]):
        m = d[:, cols].mean(axis=0)
        stat += float(n * m @ np.linalg.solve(_long_run_cov(d[:, cols], lags), m))
    return {"stat": stat, "p_value": float(stats.chi2.sf(stat, 4)), "n": n}
