"""Sélection par importance de permutation PAR GROUPES de variables corrélées (I19 des 200 idées, 2026-12-11 ; AFML ch. 6, « clustered MDA »).

SHAP répartit l'importance entre variables corrélées : dix variantes d'un même momentum se partagent son importance et chacune paraît
faible, alors que le groupe compte. Ici :

1. préfiltre commun aux sélecteurs (`_common.prefilter_pool`) ;
2. groupes de variables par classification hiérarchique (lien moyen) sur la distance 1 − |corrélation| ; deux variables plus corrélées
   que `CLUSTER_CORR` (en valeur absolue) finissent dans le même groupe ;
3. un LightGBM ajusté sur le début de l'entraînement, la log-loss mesurée sur la fin (`VAL_FRAC`) ; l'importance d'un groupe est la
   hausse de log-loss quand on permute ENSEMBLE toutes ses colonnes (mêmes lignes mélangées), moyenne de `N_REPEATS` tirages ;
4. classement des groupes par importance, puis variables prises tour à tour dans les groupes (la meilleure de chaque groupe d'abord,
   par gain du modèle) : la sélection couvre plus de groupes au lieu de dix copies du même.

Limite : la validation est la fin de l'entraînement, sans trou de l'horizon (les étiquettes qui chevauchent la coupure rendent la
log-loss un peu optimiste ; c'est un classement, pas une mesure de performance)."""
from __future__ import annotations

import numpy as np

from patrick.selection._common import SELECTION_N_JOBS, prefilter_pool, rank_top

CLUSTER_CORR = 0.7
VAL_FRAC = 0.25
N_REPEATS = 3


def cluster_labels(X: np.ndarray, corr_threshold: float = CLUSTER_CORR) -> np.ndarray:
    """Numéro de groupe de chaque colonne (classification hiérarchique, lien moyen, distance 1 − |corrélation|)."""
    from scipy.cluster.hierarchy import fcluster, linkage
    from scipy.spatial.distance import squareform

    n = X.shape[1]
    if n < 2:
        return np.ones(n, dtype=int)
    with np.errstate(invalid="ignore", divide="ignore"):
        corr = np.nan_to_num(np.corrcoef(X, rowvar=False), nan=0.0)
    dist = np.clip(1.0 - np.abs(corr), 0.0, None)
    dist = (dist + dist.T) / 2.0
    np.fill_diagonal(dist, 0.0)
    tree = linkage(squareform(dist, checks=False), method="average")
    return fcluster(tree, t=1.0 - corr_threshold, criterion="distance")


def mda_cluster_rank(X_tr: np.ndarray, y_tr: np.ndarray, top_n: int, prefilter: int, seed: int = 42,
                     corr_threshold: float = CLUSTER_CORR) -> list[int]:
    from lightgbm import LGBMClassifier
    from sklearn.metrics import log_loss

    keep = prefilter_pool(X_tr, y_tr, prefilter, seed)
    Xk = np.asarray(X_tr[:, keep], dtype=float)
    y = np.asarray(y_tr)
    labels = cluster_labels(Xk, corr_threshold)
    split = int(len(Xk) * (1 - VAL_FRAC))
    if split < 50 or len(Xk) - split < 20 or len(np.unique(y[:split])) < 2:
        return [int(i) for i in keep[:top_n]]
    model = LGBMClassifier(n_estimators=150, learning_rate=0.05, num_leaves=15, min_child_samples=20, subsample=0.8,
                           subsample_freq=1, random_state=seed, n_jobs=SELECTION_N_JOBS, verbose=-1)
    model.fit(Xk[:split], y[:split])
    x_val, y_val = Xk[split:], y[split:]
    classes = model.classes_
    base = log_loss(y_val, model.predict_proba(x_val), labels=classes)
    rng = np.random.default_rng(seed)
    clusters = sorted(set(labels.tolist()))
    importance = np.zeros(len(clusters))
    for k, c in enumerate(clusters):
        cols = np.where(labels == c)[0]
        losses = []
        for _ in range(N_REPEATS):
            shuffled = x_val.copy()
            perm = rng.permutation(len(x_val))
            shuffled[:, cols] = x_val[perm][:, cols]
            losses.append(log_loss(y_val, model.predict_proba(shuffled), labels=classes))
        importance[k] = float(np.mean(losses)) - base
    gain = np.asarray(model.booster_.feature_importance(importance_type="gain"), dtype=float)
    cluster_order = [clusters[i] for i in rank_top(importance, len(clusters))]
    members = {c: [int(j) for j in np.where(labels == c)[0][rank_top(gain[labels == c], int((labels == c).sum()))]]
               for c in cluster_order}
    picked: list[int] = []
    depth = 0
    while len(picked) < min(top_n, Xk.shape[1]):
        added = False
        for c in cluster_order:
            if depth < len(members[c]):
                picked.append(members[c][depth])
                added = True
                if len(picked) >= top_n:
                    break
        if not added:
            break
        depth += 1
    return [int(keep[j]) for j in picked]
