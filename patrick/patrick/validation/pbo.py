"""Probability of Backtest Overfitting (Bailey, Borwein, López de Prado & Zhu,
"The Probability of Backtest Overfitting", 2017) via CSCV (Combinatorially
Symmetric Cross-Validation).

Accepted deviation from the original paper: it splits the return series into
S arbitrary time blocks (a free parameter). Here, the blocks are directly the
walk-forward folds already computed by the engine (`fold_metric`, one per
(trial, fold)) — respects the temporal structure by construction (each fold
is already a contiguous chronological slice), no additional split to invent
or justify separately.

Documented limitation: CSCV wants an EVEN number of blocks, ideally S>=16 for
a reasonable number of combinations. `n_wf_folds` defaults to 5 in this
project (odd, designed for walk-forward, not CSCV) — so the oldest fold is
dropped to fall back to an even number (4 by default, 6 IS/OOS
combinations). Below `pbo_reliability.MIN_BLOCKS` (6) the reliability
diagnostic refuses to vouch for the result, so with the default 5 folds a
walk-forward PBO is computed but never declared reliable: use at least 6
folds (or CPCV, 6 paths by default) for a usable PBO.
"""
from __future__ import annotations

from itertools import combinations

import numpy as np


def finite_trials(perf_matrix: np.ndarray) -> np.ndarray:
    """Rows (trials) whose every block is finite. A NaN row used to reach `np.argmax`, which returns the index of the FIRST NaN: that
    trial became the "best in sample" of every combination."""
    perf_matrix = np.asarray(perf_matrix, dtype=float)
    if perf_matrix.ndim != 2 or perf_matrix.size == 0:
        return perf_matrix.reshape(0, perf_matrix.shape[1] if perf_matrix.ndim == 2 else 0)
    return perf_matrix[np.isfinite(perf_matrix).all(axis=1)]


def relative_oos_rank(oos_perf: np.ndarray, best: int) -> float:
    """Share of the OTHER trials that `best` beats out of sample, ties counted half (mid-rank). With a strict `<`, every tie counted as
    a loss: metrics rounded to 4 decimals tie often, and each tie pushed the PBO up."""
    n_trials = len(oos_perf)
    if n_trials <= 1:
        return 0.5
    value = oos_perf[best]
    below = float((oos_perf < value).sum())
    ties = float((oos_perf == value).sum()) - 1.0
    return (below + 0.5 * ties) / (n_trials - 1)


def _partition_logits(perf_matrix: np.ndarray, n_blocks: int) -> list[float]:
    """Logit du rang hors échantillon du meilleur essai en échantillon, pour chaque partition des blocs en deux moitiés (CSCV)."""
    half = n_blocks // 2
    block_ids = list(range(n_blocks))
    logits: list[float] = []
    for is_blocks in combinations(block_ids, half):
        oos_blocks = [b for b in block_ids if b not in is_blocks]
        is_perf = perf_matrix[:, list(is_blocks)].mean(axis=1)
        oos_perf = perf_matrix[:, oos_blocks].mean(axis=1)
        best_is_trial = int(np.argmax(is_perf))

        # Relative rank (0,1) of the "best in IS" trial once evaluated in
        # OOS — proportion of the OTHER trials it beats in OOS (ties: half).
        rank = relative_oos_rank(oos_perf, best_is_trial)
        rank = min(max(rank, 1e-6), 1 - 1e-6)
        logits.append(float(np.log(rank / (1 - rank))))

    return logits


def logit_histogram(perf_matrix: np.ndarray, edges: tuple[float, ...] = tuple(np.linspace(-4.0, 4.0, 17))) -> dict | None:
    """D5 (200 idées, 2026-12-08) : distribution des logits CSCV (ceux dont `compute_pbo` compte la part <= 0), en barres de largeur
    0,5 entre -4 et 4, les valeurs au-delà rangées dans la barre extrême. `{"edges", "counts", "n_overfit", "n"}` ; None quand le PBO
    n'est pas calculable."""
    perf_matrix = finite_trials(perf_matrix)
    n_trials, n_blocks = perf_matrix.shape
    if n_blocks % 2 != 0:
        perf_matrix = perf_matrix[:, 1:]
        n_blocks -= 1
    if n_blocks < 2 or n_trials < 2:
        return None
    logits = np.asarray(_partition_logits(perf_matrix, n_blocks))
    e = np.asarray(edges, dtype=float)
    counts, _ = np.histogram(np.clip(logits, e[0], e[-1]), bins=e)
    return {"edges": [round(float(x), 2) for x in e], "counts": [int(c) for c in counts], "n_overfit": int((logits <= 0).sum()),
            "n": len(logits)}


def compute_pbo(perf_matrix: np.ndarray) -> dict:
    """Trials with a non-finite block are left out (`finite_trials`). `perf_matrix`: (n_trials, n_blocks) — a performance metric (e.g.
    F1_dir) per (trial, time block). For every partition of the blocks into
    two equal halves (in-sample / out-of-sample, all combinations), the best
    trial in IS is identified and its rank in OOS is checked: if it is not
    better than the median of the other trials in OOS (logit <= 0), the
    "in-sample" selection does not generalize — this is backtest
    overfitting. PBO = proportion of combinations in this case."""
    perf_matrix = finite_trials(perf_matrix)
    n_trials, n_blocks = perf_matrix.shape
    if n_blocks % 2 != 0:
        perf_matrix = perf_matrix[:, 1:]
        n_blocks -= 1
    if n_blocks < 2 or n_trials < 2:
        return {"pbo": np.nan, "n_combinations": 0, "n_trials": n_trials, "n_blocks": n_blocks,
                "mean_logit": np.nan}

    logits = _partition_logits(perf_matrix, n_blocks)
    logits_arr = np.asarray(logits)
    pbo = float(np.mean(logits_arr <= 0))
    return {
        "pbo": round(pbo, 4),
        "n_combinations": len(logits_arr),
        "n_trials": n_trials,
        "n_blocks": n_blocks,
        "mean_logit": round(float(np.mean(logits_arr)), 4),
    }
