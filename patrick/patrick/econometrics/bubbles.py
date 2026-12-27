"""Test de bulle GSADF et datation des épisodes (Phillips, Shi et Yu 2015) (VO21).

La statistique est la plus grande statistique de Dickey-Fuller (constante, sans retard) sur toutes les fenêtres d'au moins `min_window` points ; un rejet à
DROITE signale une phase explosive. BSADF_e, le maximum sur les fenêtres finissant en e, date les épisodes en temps réel.

Seuils : `method="wild"` (défaut) tire des marches aléatoires dont les pas sont les variations observées multipliées par des N(0,1) (Harvey, Leybourne,
Sollis et Taylor 2016). `method="gaussian"` reprend les seuils d'origine, valables à variance constante : sur un actif financier dont la volatilité
bouge, ils rejettent trop souvent. Un épisode n'est pas une prévision : le test dit que le cours a accéléré, pas qu'il va retomber.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.econometrics.sample_size import require

MIN_OBS = 80
MAX_OBS = 1500


def default_window(n: int) -> int:
    """Fenêtre minimale conseillée : n (0,01 + 1,8 / racine(n))."""
    return max(10, int(n * (0.01 + 1.8 / np.sqrt(n))))


def bsadf(y: np.ndarray, min_window: int) -> np.ndarray:
    """BSADF_e pour chaque fin de fenêtre e (NaN tant que la fenêtre est trop courte). Toutes les régressions par sommes cumulées."""
    y = np.asarray(y, dtype=float)
    y = y - y.mean()
    x, d = y[:-1], np.diff(y)
    n = len(d)
    sums = [np.concatenate([[0.0], np.cumsum(v)]) for v in (x, d, x * x, x * d, d * d)]
    out = np.full(n + 1, np.nan)
    ends = np.arange(min_window - 1, n + 1)                       # nombre d'accroissements utilisés jusqu'à e
    starts = np.arange(0, n - min_window + 2)
    size = ends[:, None] - starts[None, :]
    ok = size >= min_window - 1
    with np.errstate(divide="ignore", invalid="ignore"):
        sx, sd, sxx, sxd, sdd = (c[ends][:, None] - c[starts][None, :] for c in sums)
        vxx, vxd, vdd = sxx - sx * sx / size, sxd - sx * sd / size, sdd - sd * sd / size
        slope = vxd / vxx
        s2 = (vdd - slope * vxd) / (size - 2)
        t = slope * np.sqrt(vxx / s2)
    out[ends] = np.where(ok & np.isfinite(t), t, -np.inf).max(axis=1)
    return out


def _simulated(d: np.ndarray, min_window: int, reps: int, method: str, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    n = len(d)
    out = np.empty((reps, n + 1))
    for b in range(reps):
        steps = rng.standard_normal(n) * (d if method == "wild" else 1.0)
        out[b] = bsadf(np.concatenate([[0.0], np.cumsum(steps)]), min_window)
    return out


def gsadf_test(levels: pd.Series, *, min_window: int | None = None, reps: int = 199, method: str = "wild", level: float = 0.05,
               min_duration: int | None = None, seed: int = 0) -> dict:
    """`levels` : en général le log d'un prix (ou un ratio prix / fondamental). Renvoie la statistique, sa p-value simulée, la suite BSADF, son seuil par
    date et les épisodes d'au moins `min_duration` points (log(n) par défaut). `end` vaut None si l'épisode est encore ouvert."""
    s = pd.Series(levels).replace([np.inf, -np.inf], np.nan).dropna().astype(float)
    n = len(s)
    require(n, MIN_OBS, "un test de bulle GSADF")
    if n > MAX_OBS:
        raise ValueError(f"Série trop longue pour le GSADF ({n} points, maximum {MAX_OBS}) : passer en données hebdomadaires ou mensuelles.")
    if method not in ("wild", "gaussian"):
        raise ValueError("method : « wild » ou « gaussian » attendu.")
    y = s.to_numpy()
    d = np.diff(y)
    if float(np.ptp(d)) == 0.0:
        raise ValueError("Variations constantes : le test n'est pas défini.")
    w = min_window or default_window(n)
    if not 5 <= w < n - 5:
        raise ValueError("Fenêtre minimale hors limites.")
    stat = bsadf(y, w)
    sims = _simulated(d - d.mean(), w, reps, method, seed)
    maxima = np.nanmax(sims, axis=1)
    critical = np.nanquantile(sims[:, w - 1:], 1 - level, axis=0)
    above = np.zeros(n, dtype=bool)
    above[w - 1:] = stat[w - 1:] > critical
    shortest = min_duration if min_duration is not None else max(2, round(np.log(n)))
    edges = np.flatnonzero(np.diff(np.concatenate([[0], above.astype(int), [0]])))
    episodes = [{"start": s.index[a], "end": None if b >= n else s.index[b], "length": int(b - a), "change": float(y[min(b, n - 1)] - y[a])}
                for a, b in zip(edges[::2], edges[1::2], strict=True) if b - a >= shortest]
    gsadf = float(np.nanmax(stat))
    return {"gsadf": gsadf, "pvalue": float((1 + np.sum(maxima >= gsadf)) / (reps + 1)), "critical_value": float(np.quantile(maxima, 1 - level)),
            "bsadf": pd.Series(stat, index=s.index), "bsadf_critical": pd.Series(np.concatenate([np.full(w - 1, np.nan), critical]), index=s.index),
            "episodes": episodes, "min_window": w, "min_duration": shortest, "method": method, "n_obs": n}
