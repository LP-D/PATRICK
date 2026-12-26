"""Poids de combinaison mis à jour en ligne (lot quant 2) : Hedge et AdaHedge (PC12), experts dormants (PC13), oubli exponentiel (PC15).

`losses` : (n dates, k modèles), NaN quand un modèle n'a pas prédit ce jour. La perte de la ligne i n'est connue qu'à i + h : les poids de
la ligne t n'utilisent que les lignes i ≤ t - h. Chaque fonction rend les poids (n, k) à appliquer ligne par ligne : nuls pour un modèle
absent, de somme 1 dès qu'un modèle est présent. Pertes attendues dans [0, 1] (Brier)."""
from __future__ import annotations

import numpy as np


def _present(weights: np.ndarray, awake: np.ndarray) -> np.ndarray:
    w = np.where(awake, weights, 0.0)
    total = w.sum()
    if total > 0:
        return w / total
    return awake / max(int(awake.sum()), 1)


def _softmin(cum: np.ndarray, eta: float) -> np.ndarray:
    if not np.isfinite(eta):
        w = (cum <= cum.min() + 1e-12).astype(float)
    else:
        w = np.exp(-eta * (cum - cum.min()))
    return w / w.sum()


def hedge_weights(losses, horizon: int = 1, eta: float | None = None) -> np.ndarray:
    """PC12, Hedge (Freund et Schapire 1997), et PC13 quand il y a des NaN (« spécialistes », Freund et al. 1997).

    Un modèle absent garde exactement son poids : la masse des présents est conservée par la mise à jour. `eta` : par défaut
    sqrt(8 ln k / n), le réglage qui borne le regret par sqrt(n ln k / 2)."""
    L = np.asarray(losses, dtype=float)
    n, k = L.shape
    rate = float(np.sqrt(8 * np.log(max(k, 2)) / max(n, 1))) if eta is None else float(eta)
    w, out = np.full(k, 1 / k), np.zeros((n, k))
    awake = np.isfinite(L)
    for t in range(n):
        i = t - horizon
        if i >= 0 and awake[i].any():
            a = awake[i]
            new = w[a] * np.exp(-rate * L[i, a])
            w[a] = new * w[a].sum() / new.sum()
        out[t] = _present(w, awake[t])
    return out


def adahedge_weights(losses, horizon: int = 1) -> np.ndarray:
    """PC12, AdaHedge (de Rooij et al. 2014) : le pas s'apprend des écarts passés, aucun réglage. Sans trou dans `losses`."""
    L = np.asarray(losses, dtype=float)
    n, k = L.shape
    cum, delta, out = np.zeros(k), 0.0, np.zeros((n, k))
    for t in range(n):
        i = t - horizon
        if i >= 0:
            eta = np.log(k) / delta if delta > 0 else np.inf
            w = _softmin(cum, eta)
            mean = float(w @ L[i])
            if np.isfinite(eta):
                low = float(L[i].min())
                mix = low - float(np.log(w @ np.exp(-eta * (L[i] - low)))) / eta
            else:
                mix = float(L[i][w > 0].min())
            delta += max(mean - mix, 0.0)
            cum = cum + L[i]
        out[t] = _softmin(cum, np.log(k) / delta if delta > 0 else np.inf)
    return out


def discounted_weights(losses, horizon: int = 1, forget: float = 0.99, power: float = 1.0) -> np.ndarray:
    """PC15 : poids ∝ (perte moyenne à oubli exponentiel)^(-power) ; `forget` = 1 : toute l'histoire compte autant."""
    L = np.asarray(losses, dtype=float)
    n, k = L.shape
    awake = np.isfinite(L)
    num, den, out = np.zeros(k), np.zeros(k), np.zeros((n, k))
    for t in range(n):
        i = t - horizon
        if i >= 0:
            num = forget * num + np.where(awake[i], L[i], 0.0)
            den = forget * den + awake[i]
        seen = den > 0
        base = float(num[seen].sum() / den[seen].sum()) if seen.any() else 1.0
        mean = np.where(seen, num / np.maximum(den, 1e-12), base)      # un modèle sans passé reçoit la perte moyenne des autres
        out[t] = _present(np.maximum(mean, 1e-9) ** -power, awake[t])
    return out


def choose_forget(P, y, horizon: int = 1, *, start: int = 0, grid: tuple[float, ...] = (0.9, 0.97, 0.99, 0.997, 1.0),
                  power: float = 1.0) -> float:
    """PC15 : facteur d'oubli au meilleur Brier sur les lignes reçues, à partir de `start`. L'appelant n'y met que du passé."""
    P, y = np.asarray(P, dtype=float), np.asarray(y, dtype=float)
    L = (P - y[:, None]) ** 2
    scores = []
    for f in grid:
        w = discounted_weights(L, horizon, f, power)
        scores.append(float(np.mean(((w * np.nan_to_num(P)).sum(axis=1) - y)[start:] ** 2)))
    return grid[int(np.argmin(scores))]
