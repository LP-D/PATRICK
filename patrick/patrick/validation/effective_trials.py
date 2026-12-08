"""Nombre effectif d'essais (I40, A7 des 200 idées, 2026-12-08).

Le DSR et la correction de Sidak comptent chaque essai comme indépendant. Or les essais d'un run (mêmes données, mêmes plis, variables
voisines) prédisent presque la même chose, et les runs d'une même cible aussi : le nombre BRUT d'essais surestime le nombre de paris
réellement distincts, et les deux corrections deviennent très conservatrices (le DM a déjà peu de puissance). Deux estimations, à partir
de la matrice de corrélation des prédictions :

- `onc` : nombre de grappes à la manière de l'algorithme ONC (López de Prado et Lewis, 2019, « Detection of false investment
  strategies using unsupervised learning methods ») : grappes sur la distance sqrt((1 - rho) / 2), le k retenu maximise la qualité des
  silhouettes (moyenne / écart-type). Variante : classification hiérarchique (lien moyen) coupée à chaque k au lieu des k-moyennes
  répétées, et sans la seconde passe récursive de l'article -- une seule classification, rapide pour quelques centaines d'essais. C'est
  le N du DSR que propose l'article ;
- `li_ji` : nombre effectif de tests de Li et Ji (2005, Heredity) à partir des valeurs propres de la matrice de corrélation,
  sum f(|lambda|) avec f(x) = 1(x >= 1) + (x - floor(x)). Fait pour les tests corrélés : c'est le k de Sidak.

Les deux valent n quand les prédictions sont indépendantes et tendent vers 1 quand elles sont identiques. Une paire sans assez de dates
communes compte comme indépendante (corrélation nulle) : à défaut de mesure, l'estimation reste du côté prudent.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

MIN_OVERLAP = 30            # dates communes minimales pour mesurer la corrélation de deux séries de prédictions
IDENTICAL = 0.999           # au-delà, deux essais sont le même pari
# Silhouette moyenne sous laquelle les grappes ne décrivent aucune structure (Kaufman et Rousseeuw, 1990) : chaque essai compte alors
# pour un pari distinct. Sans ce seuil, des essais indépendants se feraient regrouper au hasard.
MIN_SILHOUETTE = 0.25
# Sans structure en grappes, des essais dont la corrélation moyenne dépasse ce seuil forment UNE seule grappe (les silhouettes ne savent
# pas juger k = 1) ; en dessous, chacun compte pour un.
ONE_CLUSTER_MEAN_CORR = 0.5


def correlation(frame: pd.DataFrame, min_overlap: int = MIN_OVERLAP) -> np.ndarray:
    """Corrélation de Pearson par paires des colonnes de `frame` (une colonne par essai, une ligne par date) ; 0 sans assez de dates
    communes ou pour une série constante, 1 sur la diagonale."""
    corr = frame.astype(float).corr(min_periods=max(int(min_overlap), 2)).to_numpy(dtype=float, copy=True)
    corr = np.where(np.isfinite(corr), corr, 0.0)
    np.fill_diagonal(corr, 1.0)
    return np.clip((corr + corr.T) / 2.0, -1.0, 1.0)


def li_ji(corr: np.ndarray) -> float:
    """Nombre effectif de tests (Li et Ji 2005) ; n pour n séries indépendantes, 1 pour n séries identiques."""
    corr = np.asarray(corr, dtype=float)
    if corr.size == 0:
        return 0.0
    if corr.shape[0] == 1:
        return 1.0
    # arrondi : une valeur propre 2,9999999 au lieu de 3 compterait pour presque 2 au lieu de 1 (partie fractionnaire)
    eig = np.round(np.abs(np.linalg.eigvalsh((corr + corr.T) / 2.0)), 9)
    return float(max(1.0, np.sum((eig >= 1.0).astype(float) + (eig - np.floor(eig)))))


def onc(corr: np.ndarray, max_k: int | None = None) -> dict:
    """`{"n_clusters", "labels", "quality"}` : grappes d'essais (variante hiérarchique de l'algorithme ONC, voir l'en-tête)."""
    from scipy.cluster.hierarchy import fcluster, linkage
    from scipy.spatial.distance import squareform
    from sklearn.metrics import silhouette_samples

    corr = np.asarray(corr, dtype=float)
    n = corr.shape[0]
    off = corr[~np.eye(n, dtype=bool)]
    if n == 1 or (n > 1 and np.all(off >= IDENTICAL)):
        return {"n_clusters": 1, "labels": [0] * n, "quality": None}
    if n == 2:
        return {"n_clusters": 2, "labels": [0, 1], "quality": None}
    dist = np.sqrt(np.clip((1.0 - corr) / 2.0, 0.0, 1.0))
    np.fill_diagonal(dist, 0.0)
    tree = linkage(squareform(dist, checks=False), method="average")
    best = {"n_clusters": n, "labels": list(range(n)), "quality": None}
    for k in range(2, min(n - 1, max_k or n - 1) + 1):
        labels = fcluster(tree, t=k, criterion="maxclust")
        found = len(set(labels))
        if found < 2 or found >= n:
            continue
        sil = np.asarray(silhouette_samples(dist, labels, metric="precomputed"), dtype=float)
        sd = float(np.std(sil))
        quality = float(np.mean(sil)) / sd if sd > 0 else float("inf")
        if best["quality"] is None or quality > best["quality"]:
            best = {"n_clusters": int(found), "labels": [int(x) - 1 for x in labels], "quality": quality,
                    "silhouette": float(np.mean(sil))}
    if best.get("silhouette") is not None and best["silhouette"] < MIN_SILHOUETTE:
        one = float(np.mean(off)) >= ONE_CLUSTER_MEAN_CORR
        return {"n_clusters": 1 if one else n, "labels": [0] * n if one else list(range(n)), "quality": best["quality"],
                "silhouette": best["silhouette"]}
    return best


def effective_trials(frame: pd.DataFrame, min_overlap: int = MIN_OVERLAP, max_trials: int = 200, seed: int = 0) -> dict | None:
    """`{"n", "onc", "li_ji"}` pour une table de prédictions (une colonne par essai). Au-delà de `max_trials` colonnes, un
    échantillon fixe (graine `seed`) est mesuré et le résultat ramené à n par la même proportion -- une borne prudente : le nombre de
    grappes croît moins vite que le nombre d'essais. `None` sans au moins 2 essais."""
    frame = frame.loc[:, frame.notna().sum() >= min_overlap]
    n = frame.shape[1]
    if n < 2:
        return None
    scale = 1.0
    if n > max_trials:
        keep = np.sort(np.random.default_rng(seed).choice(n, size=max_trials, replace=False))
        frame, scale = frame.iloc[:, keep], n / max_trials
    corr = correlation(frame, min_overlap)
    clusters = onc(corr)["n_clusters"]
    return {"n": int(n), "onc": int(min(n, max(1, round(clusters * scale)))), "li_ji": float(min(n, li_ji(corr) * scale))}
