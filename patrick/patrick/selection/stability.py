"""Phase 6.3 (P6.3) -- feature selection stability across folds
(walk-forward today, CPCV paths tomorrow -- P6.1): a selection that changes
almost entirely from one fold to the next does not signal a model adapting
to the regime, but an unstable selection procedure -- the identified signal
is only as reproducible as the retained features are.

`MIN_MEAN_JACCARD_WARNING = 0.40` -- MEASURED, not chosen by convention (see
`tests/models/test_feature_stability.py::test_warning_threshold_is_measured_not_arbitrary`
for the reproducible measurement): on synthetic data with NO real link
between X and y (pure-noise target, features correlated with each other the
way the real pipeline's technical/interactions families are), the REAL SHAP
selection (`patrick/selection/shap_select.py`, not a naive combinatorial
formula) already produces a mean Jaccard of UP TO ~0.40 between folds from
feature correlation structure alone -- not from a genuine recurring signal.
Below this threshold, observed stability is indistinguishable from that
artifact; it is NOT proof that the identified signal is reproducible. A
naive combinatorial formula (two independent random subsets of a pool of
size P) would give a chance Jaccard ~100x lower (~0.01 for N=8/P=450) --
grossly underestimated because it ignores that correlated features are
chosen TOGETHER, not independently, by an importance-based selector."""
from __future__ import annotations

import math
from itertools import combinations
from itertools import pairwise as pairwise_folds

MIN_MEAN_JACCARD_WARNING = 0.40


def jaccard(a: set, b: set) -> float:
    union = a | b
    if not union:
        return 1.0
    return len(a & b) / len(union)


def rank_correlation(a: list[str], b: list[str]) -> float:
    """I45 (200 idées, 2026-12-11) : corrélation de Spearman des RANGS d'importance de deux plis (l'ordre de sélection : SHAP, RFE ou
    lasso classent du plus au moins important), sur l'union des variables ; une variable absente d'un pli prend le rang moyen des
    places restantes (ex-aequo derrière la dernière retenue). 1 = même ordre, 0 = aucun lien, < 0 = ordre inversé."""
    union = list(dict.fromkeys([*a, *b]))
    if len(union) < 2:
        return float("nan")

    def ranks(order: list[str]) -> list[float]:
        pos = {f: i + 1 for i, f in enumerate(order)}
        missing = len(union) - len(order)
        tied = len(order) + (missing + 1) / 2
        return [float(pos.get(f, tied)) for f in union]

    ra, rb = ranks(a), ranks(b)
    n = len(union)
    ma, mb = sum(ra) / n, sum(rb) / n
    cov = sum((x - ma) * (y - mb) for x, y in zip(ra, rb, strict=True))
    va = sum((x - ma) ** 2 for x in ra)
    vb = sum((y - mb) ** 2 for y in rb)
    return cov / (va * vb) ** 0.5 if va > 0 and vb > 0 else float("nan")


def feature_selection_stability(fold_feature_sets: dict[int, list[str]]) -> dict:
    """`fold_feature_sets`: {fold_index: [names of retained features]}, a
    fold can be a walk-forward fold or (P6.1, upcoming) a CPCV path.

    Returns: `mean_jaccard` (average of pairwise fold Jaccards -- NaN if
    fewer than 2 folds, stability isn't definable on a single fold),
    `pairwise_jaccard` (list, for audit), `selection_freq` ({feature:
    fraction of folds where it is retained}), `n_folds`, `warning` (explicit
    message if `mean_jaccard < MIN_MEAN_JACCARD_WARNING`, else `None`)."""
    n_folds = len(fold_feature_sets)
    sets = {k: set(v) for k, v in fold_feature_sets.items()}

    if n_folds < 2:
        return {"mean_jaccard": float("nan"), "pairwise_jaccard": [], "selection_freq": {},
                "n_folds": n_folds, "warning": None}

    pairwise = [jaccard(sets[i], sets[j]) for i, j in combinations(sets.keys(), 2)]
    mean_jaccard = sum(pairwise) / len(pairwise)

    freq_count: dict[str, int] = {}
    for feats in sets.values():
        for f in feats:
            freq_count[f] = freq_count.get(f, 0) + 1
    selection_freq = {f: c / n_folds for f, c in freq_count.items()}

    warning = None
    if mean_jaccard < MIN_MEAN_JACCARD_WARNING:
        warning = (
            f"Mean Jaccard ({mean_jaccard:.3f}) below the threshold ({MIN_MEAN_JACCARD_WARNING}) -- "
            "feature selection changes substantially from one fold to the next, indistinguishable "
            "from the correlation artifact measured on data with no real signal (see the P6.3 "
            "correction report). The signal identified by this run is not shown to be reproducible."
        )

    # D9 (200 idées, 2026-12-08) : la matrice pli × pli, pour la carte de chaleur de la page d'un run
    folds = sorted(sets)
    matrix = [[round(jaccard(sets[a], sets[b]), 4) for b in folds] for a in folds]
    # I45 : l'ordre d'importance dérive-t-il d'un pli à l'autre ? Le Jaccard ne voit que les ensembles ; les plis consécutifs disent
    # si la dérive est progressive (changement de régime) ou erratique (sélection instable).
    rank_pairs = [rank_correlation(list(fold_feature_sets[i]), list(fold_feature_sets[j])) for i, j in combinations(folds, 2)]
    rank_pairs = [r for r in rank_pairs if not math.isnan(r)]
    consecutive = [rank_correlation(list(fold_feature_sets[i]), list(fold_feature_sets[j])) for i, j in pairwise_folds(folds)]
    rank_info = {"mean_rank_spearman": round(sum(rank_pairs) / len(rank_pairs), 4) if rank_pairs else None,
                 "consecutive_rank_spearman": [None if math.isnan(r) else round(r, 4) for r in consecutive]}
    # VI9 (2026-12-19) : la liste de chaque pli, dans l'ordre du sélecteur (la plus importante d'abord), alignée sur `folds` : la page
    # d'un run en tire le poids de chaque famille de variables au fil des plis (`analysis.sec_meta.families_by_fold`).
    fold_features = [[str(f) for f in fold_feature_sets[k]] for k in folds]
    return {"mean_jaccard": mean_jaccard, "pairwise_jaccard": pairwise,
            "selection_freq": selection_freq, "n_folds": n_folds, "warning": warning,
            "pairwise_matrix": {"folds": [int(f) for f in folds], "matrix": matrix, **rank_info, "fold_features": fold_features},
            **rank_info}
