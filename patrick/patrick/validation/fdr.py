"""Phase 6.4 (P6.4) -- FDR correction (Benjamini-Hochberg, 1995) across ALL
historically tested targets -- distinct from the multi-testing guards
already in place (section 4 of METHODOLOGY.md), which correct for the
number of CONFIG TRIALS within a single (target, horizon): successively
trying N different targets (VIX, then GSPC, then SPY...) and keeping the one
whose Diebold-Mariano test is significant raises the SAME multiple-testing
problem, at a different scale -- across 20 targets with no real signal at
all, about 1 would appear "significant" at p<0.05 by pure chance.

Pure function (no SQLite dependency): `benjamini_hochberg` takes a dict
{target: best historical DM p-value} and returns, for each target, its
adjusted p-value (q-value) and its significance status at the chosen FDR
threshold -- the bridge to the database (`tracking/stats.py::fdr_across_targets`)
builds this dict from `dm_result`/`run`.
"""
from __future__ import annotations

import numpy as np

from patrick.core.numeric import is_nan


def benjamini_hochberg(p_values: dict[str, float], alpha: float = 0.10, method: str = "bh") -> dict:
    """Benjamini-Hochberg (step-up) procedure: adjusted p-values (q-values)
    such that `significant = (q <= alpha)` is equivalent to the original
    criterion (largest k such that p_(k) <= (k/m)*alpha, rejects 1..k) --
    standard equivalence, see Benjamini & Hochberg (1995).

    `method` : `"bh"` (défaut, Benjamini-Hochberg : valide sous indépendance ou dépendance positive PRDS) ou `"by"`
    (Benjamini-Yekutieli 2001 : valide sous dépendance QUELCONQUE, au prix d'un facteur c(m) = 1 + 1/2 + ... + 1/m). Les cibles
    sont corrélées (^GSPC, SPY, ^VIX) : BY borne ce que BH ne garantit qu'avec la PRDS (ajout du 2026-12-06).

    `p_values`: {target: p_value}, NaN silently excluded (target with no
    valid DM trial, e.g. all its runs in CPCV mode -- see P6.1 limitation,
    Diebold-Mariano not computed in that scheme)."""
    if method not in ("bh", "by"):
        raise ValueError(f"méthode FDR inconnue : {method!r} (bh, by)")
    items = [(k, v) for k, v in p_values.items() if not is_nan(v)]
    m = len(items)
    if m == 0:
        return {"alpha": alpha, "method": method, "n_tested": 0, "n_raw_significant": 0,
                "n_bh_significant": 0, "results": {}}
    c_m = sum(1.0 / i for i in range(1, m + 1)) if method == "by" else 1.0

    items_sorted = sorted(items, key=lambda kv: kv[1])
    raw_p = [v for _, v in items_sorted]

    # q_(i) = min_{j>=i} (m/j * p_(j)) -- computed from the end backward to
    # guarantee monotonicity (q_(1) <= q_(2) <= ... <= q_(m)).
    adjusted = [0.0] * m
    adjusted[-1] = min(1.0, raw_p[-1] * c_m)
    for i in range(m - 2, -1, -1):
        adjusted[i] = min(adjusted[i + 1], raw_p[i] * m * c_m / (i + 1))

    results = {}
    n_bh_sig = 0
    n_raw_sig = 0
    for idx, (target, p) in enumerate(items_sorted):
        sig = adjusted[idx] <= alpha
        n_bh_sig += int(sig)
        n_raw_sig += int(p <= alpha)
        results[target] = {
            "p_value": p, "adjusted_p_value": adjusted[idx],
            "rank": idx + 1, "significant": sig,
        }
    return {
        "alpha": alpha, "method": method, "n_tested": m,
        "n_raw_significant": n_raw_sig, "n_bh_significant": n_bh_sig,
        "results": results,
    }


def lord_plus_plus(p_values: list[float], alpha: float = 0.10) -> list[dict]:
    """QT23 (lot J, 2026-12-23) : taux de fausses découvertes EN LIGNE (LORD++, Ramdas, Yang, Wainwright et Jordan 2017).

    Benjamini-Hochberg attend d'avoir tous les tests ; les duels, eux, arrivent un par un et leurs décisions ne se reprennent pas. LORD++ donne à
    chaque test son propre seuil au moment où il arrive : un petit budget au départ, qui s'use de test en test et se recharge à chaque
    découverte. `p_values` : dans l'ordre d'arrivée. Rend `[{p_value, level, discovery}]`, `level` = seuil du test à sa date.
    La garantie suppose des tests indépendants ; ceux des duels partagent des dates de marché, le taux réel est simulé dans
    `tests/validation/test_lot_j_sequential.py`."""
    m = len(p_values)
    if m == 0:
        return []
    j = np.arange(1, max(m, 10_000) + 1, dtype=float)
    gamma = np.log(np.maximum(j, 2)) / (j * np.exp(np.sqrt(np.log(j))))
    gamma /= gamma.sum()
    w0 = alpha / 2
    found: list[int] = []
    out = []
    for t, p in enumerate(p_values):
        level = w0 * gamma[t]
        if found:
            level += (alpha - w0) * gamma[t - found[0] - 1] + alpha * sum(gamma[t - f - 1] for f in found[1:])
        hit = bool(p <= level)
        if hit:
            found.append(t)
        out.append({"p_value": float(p), "level": float(level), "discovery": hit})
    return out
