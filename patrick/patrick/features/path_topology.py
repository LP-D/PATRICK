"""Homologie persistante d'un nuage de rendements (FE23, lot 3 des 200 idées quant, 26/12/2026). NON BRANCHÉ.

Gidea et Katz (2018) : les rendements de quatre indices sur 50 séances forment un nuage de points ; la norme du paysage de persistance de ses
boucles (homologie de degré 1, complexe de Vietoris-Rips) monterait avant les krachs. Aucune bibliothèque de topologie n'est une dépendance
de PATRICK : la réduction de matrice sur Z/2 est écrite ici, en `numba`. Calculée le vendredi seulement, puis reportée dix séances au plus."""
from __future__ import annotations

import numpy as np
import pandas as pd
from numba import njit

CLOUD_WINDOW = 50
CARRY = 10
Z_WINDOW = 252
WINDOWS = {"persistence": CLOUD_WINDOW + CARRY + Z_WINDOW}


@njit(cache=False)
def _loops(dist: np.ndarray) -> np.ndarray:
    """Couples (naissance, mort) des boucles de durée non nulle."""
    n = dist.shape[0]
    n_edges = n * (n - 1) // 2
    length, a, b = np.empty(n_edges), np.empty(n_edges, np.int64), np.empty(n_edges, np.int64)
    k = 0
    for i in range(n):
        for j in range(i + 1, n):
            length[k], a[k], b[k] = dist[i, j], i, j
            k += 1
    order = np.argsort(length, kind="mergesort")
    rank = np.empty((n, n), np.int64)
    for place in range(n_edges):
        e = order[place]
        rank[a[e], b[e]] = place
        rank[b[e], a[e]] = place
    words = n_edges // 64 + 1
    columns = np.zeros((n_edges, words), np.uint64)
    used = np.zeros(n_edges, np.bool_)
    found = np.empty((n_edges, 2))
    n_found, paired, work = 0, 0, np.zeros(words, np.uint64)
    one = np.uint64(1)
    for place in range(n_edges):                                            # triangles dans l'ordre de leur plus longue arête
        i, j = a[order[place]], b[order[place]]
        for v in range(n):
            if v == i or v == j or rank[i, v] >= place or rank[j, v] >= place:
                continue
            work[:] = 0
            for e in (place, rank[i, v], rank[j, v]):
                work[e >> 6] ^= one << np.uint64(e & 63)
            low = place
            while low >= 0 and used[low]:
                for q in range((low >> 6) + 1):
                    work[q] ^= columns[low, q]
                while low >= 0 and not (work[low >> 6] >> np.uint64(low & 63)) & one:
                    low -= 1
            if low >= 0:
                used[low] = True
                columns[low] = work
                paired += 1
                birth, death = length[order[low]], length[order[place]]
                if death > birth:
                    found[n_found, 0], found[n_found, 1] = birth, death
                    n_found += 1
                if paired == n_edges - (n - 1):                             # toutes les boucles sont refermées
                    return found[:n_found]
    return found[:n_found]


def loops(points: np.ndarray) -> np.ndarray:
    gap = points[:, None, :] - points[None, :, :]
    return _loops(np.sqrt((gap ** 2).sum(axis=2)))


def landscape_norms(pairs: np.ndarray) -> tuple[float, float]:
    """Normes L1 et L2 du paysage. À chaque abscisse, ses étages sont les mêmes hauteurs que les tentes, triées : les normes se somment donc
    tente par tente, d²/4 et d³/12 pour une durée d."""
    life = pairs[:, 1] - pairs[:, 0]
    return float((life ** 2).sum() / 4), float(np.sqrt((life ** 3).sum() / 12))


def persistence(returns: pd.DataFrame) -> dict[str, pd.Series]:
    """`returns` : quelques indices (quatre dans l'article), un par colonne, en rendements logarithmiques alignés sur la cible."""
    values, idx = returns.to_numpy(dtype=float), pd.DatetimeIndex(returns.index)
    norms = np.full((len(values), 2), np.nan)
    for t in range(CLOUD_WINDOW - 1, len(values)):
        cloud = values[t - CLOUD_WINDOW + 1:t + 1]
        if idx[t].dayofweek == 4 and np.isfinite(cloud).all():
            norms[t] = landscape_norms(loops(cloud))
    frame = pd.DataFrame(np.log(np.maximum(norms, 1e-12)), index=returns.index, columns=["l1", "l2"]).ffill(limit=CARRY)
    level = frame["l1"]
    sd = level.rolling(Z_WINDOW).std()
    return {"landscape_l1": level, "landscape_l2": frame["l2"], "landscape_z": (level - level.rolling(Z_WINDOW).mean()) / sd.where(sd > 1e-12)}
