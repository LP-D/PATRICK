"""LASSO (embedded) selection -- tested in VIX_FEATURE_SELECTION, the weakest
of the three on the reference config (F1_dir 0.572)."""
from __future__ import annotations

from typing import Any

import numpy as np
from sklearn.linear_model import LogisticRegression

from patrick.models.linear import _SKLEARN
from patrick.selection._common import SELECTION_N_JOBS, prefilter_pool, rank_top

# scikit-learn 1.8 déprécie `penalty`, retiré en 1.10 : `l1_ratio=1` demande la même pénalité L1. La 1.10 retire aussi `n_jobs`.
_L1: dict[str, Any] = {"l1_ratio": 1.0} if _SKLEARN >= (1, 8) else {"penalty": "l1"}
_THREADS: dict[str, Any] = {} if _SKLEARN >= (1, 10) else {"n_jobs": SELECTION_N_JOBS}


def lasso_rank(X_tr: np.ndarray, y_tr: np.ndarray, top_n: int, prefilter: int,
               C: float = 0.5, seed: int = 42) -> np.ndarray:
    keep = prefilter_pool(X_tr, y_tr, prefilter, seed)
    Xk = X_tr[:, keep]
    est = LogisticRegression(**_L1, **_THREADS, solver="saga", C=C, max_iter=1000, random_state=seed)
    est.fit(Xk, y_tr)
    importance = np.abs(est.coef_).mean(axis=0)
    order = rank_top(importance, top_n)
    return keep[order]
