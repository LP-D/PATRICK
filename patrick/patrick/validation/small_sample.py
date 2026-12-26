"""Écarts de perte et d'AUC jugés sur peu de blocs indépendants (idées VS6, VS16 et VS23 du 26/12/2026).

À l'horizon h, des lignes voisines partagent h - 1 séances : 260 lignes de holdout n'en valent qu'une dizaine à 20 jours. Les tests en place
(`diebold_mariano.py`, `forecast_tests.delong_test`) se taisent sous 15 blocs `n / h` et sont très prudents juste au-dessus. Ici, l'asymptotique
« fixed-b » de Kiefer et Vogelsang (2005), dans sa version à cosinus (Lazarus, Lewis, Stock et Watson 2018) : la variance de long terme est
la moyenne de `B` projections au carré, et l'incertitude sur cette variance passe dans une loi de Student à `B` degrés de liberté.

Mesuré sous H0 (260 lignes, 5 % demandés) : 4,6 à 5,4 % de rejets de h = 1 à h = 30. Aucune fonction n'est branchée sur une décision.
Mesures et décision : `docs/research/quant-1-inference-2026-12-26.md`."""
from __future__ import annotations

import numpy as np

from patrick.core.lazy import lazy_module

stats = lazy_module("scipy.stats")

MIN_COSINES = 4              # en dessous, la loi de Student a des queues si épaisses que le test ne conclut presque jamais
_NAN = float("nan")


def _clean(d) -> np.ndarray:
    x = np.asarray(d, dtype=float).ravel()
    return x[np.isfinite(x)]


def cosine_count(n: int, h: int = 1) -> int:
    """Nombre de cosinus : `0,4 n^(2/3)` (Lazarus et al. 2018), plafonné à la moitié des blocs indépendants : au-delà, les fréquences
    retenues tombent là où le recouvrement des étiquettes a déjà écrasé le spectre, et la variance est sous-estimée."""
    return int(min(0.4 * n ** (2 / 3), n / max(int(h), 1) / 2))


def cosine_long_run_variance(d, n_cos: int) -> float:
    """Variance de long terme de `d` : moyenne des `n_cos` premières projections au carré sur la base des cosinus (insensible à la moyenne)."""
    x = _clean(d)
    n = len(x)
    grid = (np.arange(n) + 0.5) / n
    basis = np.sqrt(2.0 / n) * np.cos(np.pi * np.outer(np.arange(1, n_cos + 1), grid))
    return float(((basis @ x) ** 2).mean())


def fixed_b_dm(loss_a, loss_b, h: int = 1) -> dict:
    """Écart de perte moyen `loss_a - loss_b`, jugé par la loi fixed-b. `stat` < 0 : `a` fait mieux. `p_value` bilatérale, `p_better`
    unilatérale (« a fait mieux »), `se` erreur-type, `df` degrés de liberté. NaN sous `2 x MIN_COSINES` blocs indépendants."""
    d = np.asarray(loss_a, dtype=float) - np.asarray(loss_b, dtype=float)
    d = _clean(d)
    n = len(d)
    out = {"stat": _NAN, "p_value": _NAN, "p_better": _NAN, "mean": float(d.mean()) if n else _NAN, "se": _NAN, "df": 0, "n": n}
    b = cosine_count(n, h)
    if b < MIN_COSINES:
        return {**out, "untestable_reason": "too_few_blocks"}
    var = cosine_long_run_variance(d, b)
    if not var > 0:
        return {**out, "df": b, "untestable_reason": "undefined_variance"}
    se = float(np.sqrt(var / n))
    t = float(d.mean() / se)
    return {**out, "stat": t, "p_value": float(2 * stats.t.sf(abs(t), b)), "p_better": float(stats.t.cdf(t, b)), "se": se, "df": b}


def equivalence_test(diff: float, se: float, margin: float, df: float | None = None, alpha: float = 0.05) -> dict:
    """TOST : H0 = |écart vrai| >= `margin`. `verdict` : `equivalent` (écart démontré sous la marge), `different` (écart démontré non nul),
    `different_but_small` (les deux), `undecided` (le holdout ne permet de conclure ni l'un ni l'autre). `ci` : intervalle à 1 - 2 alpha."""
    if not (np.isfinite(diff) and np.isfinite(se) and se > 0 and margin > 0):
        return {"p_equivalence": _NAN, "p_difference": _NAN, "ci": None, "verdict": None}
    law = stats.norm if df is None else stats.t(df)
    p_eq = float(max(law.sf((diff + margin) / se), law.cdf((diff - margin) / se)))
    p_diff = float(2 * law.sf(abs(diff) / se))
    q = float(law.ppf(1 - alpha))
    eq, dif = p_eq < alpha, p_diff < alpha
    verdict = "different_but_small" if eq and dif else "equivalent" if eq else "different" if dif else "undecided"
    return {"p_equivalence": p_eq, "p_difference": p_diff, "ci": (diff - q * se, diff + q * se), "verdict": verdict}


def auc_influence(y_up, scores) -> tuple[np.ndarray, np.ndarray]:
    """AUC de chaque score (lignes de `scores`) et contribution de chaque date à son erreur (composantes structurelles de DeLong, rangées dans
    l'ordre du temps, de moyenne nulle) : l'AUC devient une moyenne de lignes, que la variance de long terme sait juger."""
    from patrick.validation.forecast_tests import _delong_components

    y = np.asarray(y_up, dtype=int).ravel()
    s = np.atleast_2d(np.asarray(scores, dtype=float))
    auc, v10, v01 = _delong_components(y, s)
    up = float(y.mean())
    psi = np.empty(s.shape)
    psi[:, y == 1] = (v10 - auc[:, None]) / up
    psi[:, y == 0] = (v01 - auc[:, None]) / (1 - up)
    return auc, psi


def fixed_b_auc_gap(y_up, p_a, p_b, h: int = 1) -> dict:
    """Écart d'AUC `a - b` sur les mêmes dates, dans l'ordre du temps, jugé par la loi fixed-b au lieu de la variance de DeLong multipliée par `h`
    (`forecast_tests.delong_test`). `p_better` : unilatérale, « a classe mieux que b ». `se` et `df` alimentent `equivalence_test`."""
    y, a, b = (np.asarray(v, dtype=float).ravel() for v in (y_up, p_a, p_b))
    keep = np.isfinite(y) & np.isfinite(a) & np.isfinite(b)
    y, a, b = y[keep], a[keep], b[keep]
    n, k = len(y), cosine_count(int(keep.sum()), h)
    out = {"diff": _NAN, "se": _NAN, "df": k, "p_value": _NAN, "p_better": _NAN, "n": n}
    if k < MIN_COSINES or min(y.sum(), n - y.sum()) < 2:
        return {**out, "untestable_reason": "too_few_blocks"}
    auc, psi = auc_influence(y, np.vstack([a, b]))
    diff, var = float(auc[0] - auc[1]), cosine_long_run_variance(psi[0] - psi[1], k)
    if not var > 0:
        return {**out, "diff": diff, "untestable_reason": "undefined_variance"}
    se = float(np.sqrt(var / n))
    t = diff / se
    return {**out, "diff": diff, "se": se, "p_value": float(2 * stats.t.sf(abs(t), k)), "p_better": float(stats.t.sf(t, k))}


def effective_sample_size(d, h: int = 1) -> dict:
    """`{"n_eff", "ratio", "n_over_h"}` : `n_eff = n x variance / variance de long terme` de la perte `d` (cosinus, fixed-b), borné à [1, n] ;
    `ratio = n_eff / (n / h)` : au-dessus de 1, la règle n / h est trop prudente. NaN avec trop peu de blocs."""
    x = _clean(d)
    n = len(x)
    base = n / max(int(h), 1)
    b = cosine_count(n, h)
    if b < MIN_COSINES or np.ptp(x) == 0:
        return {"n_eff": _NAN, "ratio": _NAN, "n_over_h": base}
    n_eff = float(np.clip(n * x.var() / cosine_long_run_variance(x, b), 1.0, n))
    return {"n_eff": n_eff, "ratio": n_eff / base, "n_over_h": base}
