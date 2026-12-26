"""Allocations par grappes : NCO (AL1 ; López de Prado, 2019) et HERC (AL2 ; Raffinot, 2018).

Les supports sont d'abord groupés par corrélation (dendrogramme de Ward, nombre de groupes choisi par la silhouette moyenne) ; aucune des deux
méthodes n'inverse donc une matrice de covariance entière et mal conditionnée.
- NCO : portefeuille optimal DANS chaque grappe, puis optimal ENTRE les grappes réduites à une ligne chacune ;
- HERC : inverse de la volatilité dans chaque grappe, puis, à chaque embranchement du dendrogramme, les deux branches apportent la même part
  du risque. Pour deux blocs, l'égalité des contributions donne exactement des poids en 1/volatilité, quelle que soit leur corrélation.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.placements.convex import min_variance, tangent
from patrick.placements.optimize import shrunk_cov
from patrick.placements.stats import FREQ
from patrick.tracking.covariance import correlation_from_covariance


def _tree(cov: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    from scipy.cluster.hierarchy import linkage
    from scipy.spatial.distance import squareform

    dist = np.sqrt(np.clip((1 - correlation_from_covariance(cov).to_numpy()) / 2, 0, None))
    np.fill_diagonal(dist, 0.0)
    dist = (dist + dist.T) / 2
    return linkage(squareform(dist, checks=False), method="ward"), dist


def cluster_labels(cov: pd.DataFrame, max_k: int | None = None) -> np.ndarray:
    """Grappe de chaque support (1, 2...). Le nombre maximise la silhouette moyenne, entre 2 et `n - 1` ; 1 seule grappe sous trois supports."""
    from scipy.cluster.hierarchy import fcluster
    from sklearn.metrics import silhouette_score

    n = len(cov)
    if n < 3:
        return np.ones(n, dtype=int)
    link, dist = _tree(cov)
    best, labels = -np.inf, np.ones(n, dtype=int)
    for k in range(2, min(max_k or n - 1, n - 1) + 1):
        got = fcluster(link, k, criterion="maxclust")
        if not 2 <= len(np.unique(got)) <= n - 1:
            continue
        score = silhouette_score(dist, got, metric="precomputed")
        if score > best + 1e-12:
            best, labels = score, got
    return labels


def nco_weights(cov: pd.DataFrame, mean: pd.Series | None = None, labels: np.ndarray | None = None) -> pd.Series:
    """Optimisation par grappes imbriquées, sans vente à découvert. Variance minimale par défaut, Sharpe maximal si `mean` (excédents) est donné."""
    C = cov.to_numpy(dtype=float)
    m = None if mean is None else mean.reindex(cov.index).to_numpy(dtype=float)
    labels = cluster_labels(cov) if labels is None else np.asarray(labels)
    groups = np.unique(labels)
    inner = np.zeros((len(C), len(groups)))
    for j, g in enumerate(groups):
        ix = np.flatnonzero(labels == g)
        sub = C[np.ix_(ix, ix)]
        inner[ix, j] = min_variance(sub) if m is None else tangent(sub, m[ix])
    small = inner.T @ C @ inner
    outer = min_variance(small) if m is None else tangent(small, inner.T @ m)
    return pd.Series(inner @ outer, index=cov.index)


def herc_weights(cov: pd.DataFrame, labels: np.ndarray | None = None) -> pd.Series:
    """Parité de risque hiérarchique à contributions égales (volatilité comme mesure de risque)."""
    n, C = len(cov), cov.to_numpy(dtype=float)
    sd = np.sqrt(np.diag(C))
    if n < 3:
        return pd.Series(1 / sd / (1 / sd).sum(), index=cov.index)
    labels = cluster_labels(cov) if labels is None else np.asarray(labels)
    link, _ = _tree(cov)
    leaves: dict[int, list[int]] = {i: [i] for i in range(n)}
    port: dict[int, np.ndarray] = {i: np.eye(n)[i] for i in range(n)}
    for k, (a, b, _d, _size) in enumerate(link):
        left, right, node = int(a), int(b), n + k
        leaves[node] = leaves[left] + leaves[right]
        ix = leaves[node]
        w = np.zeros(n)
        if len(np.unique(labels[ix])) == 1:                              # à l'intérieur d'une grappe : inverse de la volatilité
            w[ix] = 1 / sd[ix] / (1 / sd[ix]).sum()
        else:
            va, vb = (np.sqrt(port[c] @ C @ port[c]) for c in (left, right))
            w = (port[left] * vb + port[right] * va) / (va + vb)
        port[node] = w
    return pd.Series(port[n + len(link) - 1], index=cov.index)


def _cov(train: pd.DataFrame, cash: str) -> pd.DataFrame:
    risky = train.drop(columns=cash)
    return pd.DataFrame(shrunk_cov(risky), index=risky.columns, columns=risky.columns)


def nco(train: pd.DataFrame, cash: str, held: pd.Series | None = None) -> pd.Series:
    return nco_weights(_cov(train, cash))


def nco_sharpe(train: pd.DataFrame, cash: str, held: pd.Series | None = None) -> pd.Series:
    return nco_weights(_cov(train, cash), train.drop(columns=cash).sub(train[cash], axis=0).mean() * FREQ)


def herc(train: pd.DataFrame, cash: str, held: pd.Series | None = None) -> pd.Series:
    return herc_weights(_cov(train, cash))
