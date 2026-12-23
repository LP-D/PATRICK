"""Mondes simulés du lot J : probabilités persistantes (AR(1)) et étiquettes à h barres qui se recouvrent, comme au holdout.

La direction vaut 1 quand `mu + b1·s1 + b2·s2 + (somme de h chocs) / √h > 0` : P(hausse | s1, s2) = Φ(mu + b1·s1 + b2·s2), exactement, et deux
lignes voisines partagent h - 1 chocs. Tout test nouveau est jugé ici : sous H0 il doit rejeter environ 5 % du temps, jamais nettement plus."""
from __future__ import annotations

import numpy as np
from scipy.signal import lfilter
from scipy.stats import norm

N_HOLDOUT = 260                      # la taille réelle du contrôle final, à quelques lignes près
HORIZONS = (1, 5, 17)                # 17 = le plus long horizon qui garde 15 blocs sur 260 lignes


def ar1(rng, n: int, phi: float = 0.95) -> np.ndarray:
    e = rng.normal(size=n + 200) * np.sqrt(1 - phi ** 2)
    return lfilter([1.0], [1.0, -phi], e)[200:]


def world(rng, n: int = N_HOLDOUT, h: int = 1, b1: float = 0.3, b2: float = 0.0, mu: float = 0.1, phi: float = 0.95) -> dict:
    """`y` direction, `p1` probabilité exacte d'un modèle qui ne voit que s1, `p2` idem pour s2, `p12` pour les deux, `s1`, `s2`."""
    s1, s2 = ar1(rng, n, phi), ar1(rng, n, phi)
    eps = rng.normal(size=n + h)
    c = np.concatenate([[0.0], np.cumsum(eps)])
    noise = (c[h:h + n] - c[:n]) / np.sqrt(h)
    y = (mu + b1 * s1 + b2 * s2 + noise > 0).astype(float)
    return {"y": y, "s1": s1, "s2": s2, "p1": norm.cdf((mu + b1 * s1) / np.sqrt(1 + b2 ** 2)), "p2": norm.cdf((mu + b2 * s2) / np.sqrt(1 + b1 ** 2)),
            "p12": norm.cdf(mu + b1 * s1 + b2 * s2), "noise": noise}


def rejection_rate(pvalue_fn, reps: int, seed: int, level: float = 0.05) -> float:
    """Part des tirages où `pvalue_fn(rng)` passe sous `level`. Un tirage non testable (NaN) compte comme un non-rejet."""
    rng = np.random.default_rng(seed)
    return float(np.mean([p is not None and np.isfinite(p) and p < level for p in (pvalue_fn(rng) for _ in range(reps))]))
