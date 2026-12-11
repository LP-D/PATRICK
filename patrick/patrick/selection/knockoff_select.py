"""Sélection par « knockoffs » (Barber et Candès 2015, Candès et al. 2018) : contrôle du taux de fausses découvertes (I20 des 200 idées, 2026-12-11).

Chaque variable reçoit une copie « leurre » (knockoff) qui a la même structure de corrélation avec les autres mais aucun lien avec la
cible, par construction. Une régression logistique pénalisée (L1) voit variables et leurres ensemble ; W_j = |coef_j| − |coef_leurre_j| :
une vraie variable bat son leurre, une variable inutile ne le bat qu'au hasard (W symétrique autour de 0). Le seuil « knockoff+ » garde
les W ≥ T avec FDR estimé ≤ `FDR_Q`.

- Leurres gaussiens équicorrélés (modèle X gaussien, covariance estimée sur l'entraînement), après le préfiltre commun ;
- cible binaire hausse / baisse (classes 2 et 3 contre 0 et 1) ;
- si moins de `top_n` variables passent le seuil, la sélection est complétée par les W suivants (le pipeline attend `top_n` variables) ;
  la part sous contrôle du FDR est donc celle qui passe le seuil, pas toute la liste.

[S] L'échangeabilité exigée par la méthode suppose des lignes indépendantes : en séries temporelles (autocorrélation, étiquettes qui se
chevauchent), le contrôle du FDR n'est pas garanti. À lire comme un sélecteur de plus, pas comme une preuve."""
from __future__ import annotations

import numpy as np

from patrick.selection._common import prefilter_pool, rank_top

FDR_Q = 0.10


def gaussian_knockoffs(X: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Leurres équicorrélés de `X` standardisé (même moyenne conditionnelle, covariance jointe valide)."""
    p = X.shape[1]
    sigma = np.cov(X, rowvar=False) + 1e-6 * np.eye(p)
    lam_min = float(np.linalg.eigvalsh(sigma).min())
    s = np.full(p, min(1.0, 2.0 * lam_min) * 0.999)
    diag_s = np.diag(s)
    sigma_inv_s = np.linalg.solve(sigma, diag_s)
    mean = X - X @ sigma_inv_s
    cov = 2.0 * diag_s - diag_s @ sigma_inv_s
    cov = (cov + cov.T) / 2.0 + 1e-8 * np.eye(p)
    w, v = np.linalg.eigh(cov)
    root = v * np.sqrt(np.clip(w, 0.0, None))
    return mean + rng.standard_normal(X.shape) @ root.T


def knockoff_threshold(w: np.ndarray, q: float = FDR_Q) -> float:
    """Seuil knockoff+ : le plus petit t > 0 avec (1 + #{W ≤ −t}) / max(1, #{W ≥ t}) ≤ q ; +inf s'il n'existe pas."""
    for t in np.sort(np.abs(w[w != 0])):
        if (1 + np.sum(w <= -t)) / max(1, np.sum(w >= t)) <= q:
            return float(t)
    return float("inf")


def knockoff_rank(X_tr: np.ndarray, y_tr: np.ndarray, top_n: int, prefilter: int, seed: int = 42, q: float = FDR_Q) -> list[int]:
    from sklearn.linear_model import LogisticRegression

    from patrick.models.linear import (
        _PENALTY,  # filet élastique à l1_ratio = 1 : la pénalité L1, quelle que soit la version
    )

    keep = prefilter_pool(X_tr, y_tr, prefilter, seed)
    Xk = np.asarray(X_tr[:, keep], dtype=float)
    sd = Xk.std(axis=0)
    Xs = (Xk - Xk.mean(axis=0)) / np.where(sd > 0, sd, 1.0)
    y_up = (np.asarray(y_tr) >= 2).astype(int)
    if len(np.unique(y_up)) < 2 or Xs.shape[1] < 2:
        return [int(i) for i in keep[:top_n]]
    rng = np.random.default_rng(seed)
    knock = gaussian_knockoffs(Xs, rng)
    model = LogisticRegression(l1_ratio=1.0, solver="saga", C=0.1, max_iter=2000, random_state=seed, **_PENALTY)
    model.fit(np.hstack([Xs, knock]), y_up)
    coef = np.abs(model.coef_.ravel())
    p = Xs.shape[1]
    w = coef[:p] - coef[p:]
    t = knockoff_threshold(w, q)
    order = rank_top(w, p)
    passed = [int(j) for j in order if w[j] >= t]
    rest = [int(j) for j in order if j not in passed]
    return [int(keep[j]) for j in (passed + rest)[:top_n]]
