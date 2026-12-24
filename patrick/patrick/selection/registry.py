"""Unified registry of feature selection methods -- SHAP is the default
(lesson from the project: it beats RFE and LASSO in a direct test on the
reference config)."""
from __future__ import annotations

import numpy as np

from patrick.selection.lasso_select import lasso_rank
from patrick.selection.rfe_select import rfe_rank
from patrick.selection.shap_select import shap_rank

SELECTION_METHODS = ("shap", "rfe", "lasso", "mda_cluster", "knockoff")      # I19 : MDA par groupes ; I20 : knockoffs (FDR)


def select_features(method: str, X_tr: np.ndarray, y_tr: np.ndarray, top_n: int,
                     prefilter: int, seed: int = 42, shap_sample: int = 500,
                     shap_recent: bool = False, pre: dict | None = None) -> list[int]:
    if pre:
        from patrick.selection.preselect import kept_columns
        first = kept_columns(X_tr, y_tr, prefilter, **pre)
        chosen = select_features(method, X_tr[:, first], y_tr, top_n, prefilter, seed=seed, shap_sample=shap_sample, shap_recent=shap_recent)
        return [int(first[c]) for c in chosen]
    if method == "shap":
        return shap_rank(X_tr, y_tr, [], top_n, prefilter, shap_sample=shap_sample, seed=seed, recent=shap_recent)
    if method == "rfe":
        return list(rfe_rank(X_tr, y_tr, top_n, prefilter, seed=seed))
    if method == "lasso":
        return list(lasso_rank(X_tr, y_tr, top_n, prefilter, seed=seed))
    if method == "mda_cluster":
        from patrick.selection.mda_cluster import mda_cluster_rank
        return mda_cluster_rank(X_tr, y_tr, top_n, prefilter, seed=seed)
    if method == "knockoff":
        from patrick.selection.knockoff_select import knockoff_rank
        return knockoff_rank(X_tr, y_tr, top_n, prefilter, seed=seed)
    raise ValueError(f"Unknown selection method: '{method}' (expected: {SELECTION_METHODS})")
