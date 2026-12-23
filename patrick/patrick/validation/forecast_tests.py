"""Deux tests de prévision de direction, en complément du Diebold-Mariano (idées 5 et 7 du 2026-12-04).

- **DeLong** (DeLong, DeLong & Clarke-Pearson 1988 ; algorithme rapide de Sun & Xu 2014) : deux AUC calculées sur les MÊMES lignes
  diffèrent-elles plus que le bruit ? Le duel champion / challenger (`pipeline/champion_duel.py`) remplace le champion dès que
  l'AUC de direction du challenger est strictement plus haute ; ce test dit si l'écart est distinguable du hasard.
- **Pesaran-Timmermann** (1992) : la direction prédite coïncide-t-elle avec la direction réalisée plus souvent que ne le voudrait
  l'indépendance des deux, compte tenu de leurs taux de base ? Robuste au déséquilibre (81 % de hausses à 252 jours sur le S&P 500).

Recouvrement des labels : à l'horizon h > 1, deux lignes voisines partagent h - 1 barres, et n lignes valent environ n / h observations
indépendantes. Les deux tests supposent l'indépendance ; `h` multiplie ici leur variance par h (approximation prudente, la même idée
que les blocs de `diebold_mariano.MIN_BLOCKS_PER_HORIZON`), et en dessous de `MIN_BLOCKS` blocs indépendants le test n'est pas
rendu (NaN), jamais optimiste.
"""
from __future__ import annotations

import numpy as np

from patrick.core.lazy import lazy_module

# A48 (200 idées, 2026-12-09) : scipy chargé au premier calcul, pas à l'import (démarrage de l'application).
stats = lazy_module("scipy.stats")

MIN_BLOCKS = 15

_NAN = float("nan")


def _midrank(x: np.ndarray) -> np.ndarray:
    order = np.argsort(x, kind="mergesort")
    xs = x[order]
    n = len(x)
    ranks = np.empty(n, dtype=float)
    i = 0
    while i < n:
        j = i
        while j < n and xs[j] == xs[i]:
            j += 1
        ranks[i:j] = 0.5 * (i + j - 1) + 1
        i = j
    out = np.empty(n, dtype=float)
    out[order] = ranks
    return out


def _delong_components(y: np.ndarray, scores: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """AUC de chaque score (lignes de `scores`) et composantes structurelles V10 (positifs) / V01 (négatifs), Sun & Xu (2014)."""
    pos, neg = scores[:, y == 1], scores[:, y == 0]
    m, n = pos.shape[1], neg.shape[1]
    k = scores.shape[0]
    tx, ty, tz = np.empty((k, m)), np.empty((k, n)), np.empty((k, m + n))
    for r in range(k):
        tx[r], ty[r] = _midrank(pos[r]), _midrank(neg[r])
        tz[r] = _midrank(np.concatenate([pos[r], neg[r]]))
    auc = tz[:, :m].sum(axis=1) / (m * n) - (m + 1.0) / (2.0 * n)
    v10 = (tz[:, :m] - tx) / n
    v01 = 1.0 - (tz[:, m:] - ty) / m
    return auc, v10, v01


def _blocks(n: int, h: int) -> float:
    return n / max(int(h), 1)


def delong_test(y_up, p_a, p_b, h: int = 1) -> dict:
    """Test bilatéral de H0 : AUC(p_a) = AUC(p_b), sur les mêmes lignes. `y_up` : 1 = hausse réalisée.

    Rend `auc_a`, `auc_b`, `z`, `p_value` (bilatérale), `n`. NaN quand une seule direction est présente, que moins de
    `MIN_BLOCKS` blocs indépendants sont disponibles (n / h), ou que la variance de l'écart est nulle (scores identiques)."""
    y = np.asarray(y_up, dtype=float).ravel()
    a, b = np.asarray(p_a, dtype=float).ravel(), np.asarray(p_b, dtype=float).ravel()
    out = {"auc_a": _NAN, "auc_b": _NAN, "z": _NAN, "p_value": _NAN, "n": 0}
    if not (len(y) == len(a) == len(b)):
        return out
    keep = np.isfinite(y) & np.isfinite(a) & np.isfinite(b)
    y, a, b = y[keep].astype(int), a[keep], b[keep]
    out["n"] = len(y)
    if len(np.unique(y)) < 2 or _blocks(len(y), h) < MIN_BLOCKS:
        return out
    auc, v10, v01 = _delong_components(y, np.vstack([a, b]))
    m, n = v10.shape[1], v01.shape[1]
    cov = np.atleast_2d(np.cov(v10)) / m + np.atleast_2d(np.cov(v01)) / n
    var = float(cov[0, 0] + cov[1, 1] - 2 * cov[0, 1]) * max(int(h), 1)
    out["auc_a"], out["auc_b"] = round(float(auc[0]), 4), round(float(auc[1]), 4)
    if var <= 0:
        return out
    z = float((auc[0] - auc[1]) / np.sqrt(var))
    out["z"], out["p_value"] = round(z, 4), round(float(2 * stats.norm.sf(abs(z))), 6)
    return out


def pesaran_timmermann(y_up, pred_up, h: int = 1) -> dict:
    """Test de Pesaran-Timmermann (1992) : H0 = direction prédite et réalisée indépendantes ; unilatéral (le prédicteur fait MIEUX).

    Rend `hit_rate`, `expected_hit_rate` (sous l'indépendance), `stat`, `p_value`, `n`. NaN sous `MIN_BLOCKS` blocs indépendants ou
    quand l'une des deux séries est constante (le test n'a alors pas de variance)."""
    y = np.asarray(y_up, dtype=float).ravel()
    x = np.asarray(pred_up, dtype=float).ravel()
    out = {"hit_rate": _NAN, "expected_hit_rate": _NAN, "stat": _NAN, "p_value": _NAN, "n": 0}
    if len(y) != len(x):
        return out
    keep = np.isfinite(y) & np.isfinite(x)
    y, x = (y[keep] > 0.5).astype(float), (x[keep] > 0.5).astype(float)
    n = len(y)
    out["n"] = n
    if n == 0:
        return out
    p_hat = float((y == x).mean())
    py, px = float(y.mean()), float(x.mean())
    p_star = py * px + (1 - py) * (1 - px)
    out["hit_rate"], out["expected_hit_rate"] = round(p_hat, 4), round(p_star, 4)
    if _blocks(n, h) < MIN_BLOCKS:
        return out
    var_hat = p_star * (1 - p_star) / n
    var_star = ((2 * py - 1) ** 2 * px * (1 - px) / n + (2 * px - 1) ** 2 * py * (1 - py) / n
                + 4 * py * px * (1 - py) * (1 - px) / n ** 2)
    var = (var_hat - var_star) * max(int(h), 1)
    if var <= 0:
        return out
    stat = (p_hat - p_star) / np.sqrt(var)
    out["stat"], out["p_value"] = round(float(stat), 4), round(float(stats.norm.sf(stat)), 6)
    return out


def _aligned(*arrays) -> list[np.ndarray] | None:
    cols = [np.asarray(a, dtype=float).ravel() for a in arrays]
    if len({len(c) for c in cols}) != 1:
        return None
    keep = np.logical_and.reduce([np.isfinite(c) for c in cols])
    return [c[keep] for c in cols]


def encompassing_test(y_up, p_champion, p_challenger, h: int = 1) -> dict:
    """Test d'englobement (Harvey, Leybourne et Newbold 1998 ; QT18, lot J) : H0 = le champion contient déjà toute l'information du
    challenger, aucun mélange des deux ne fait mieux que lui. Unilatéral : un rejet dit que le challenger sait quelque chose de plus.

    Écart testé : `e1 · (e1 - e2) = (y - p1) · (p2 - p1)`, de moyenne nulle sous H0, avec la variance et la correction du Diebold-Mariano
    (ADR 0042). Rend `stat`, `p_value`, `weight` (poids du challenger dans le meilleur mélange au sens du Brier, borné à [0, 1]), `n`.
    Limite : un champion mal calibré est aussi rejeté, car un mélange corrige alors son excès de confiance."""
    from patrick.validation.diebold_mariano import diebold_mariano

    out = {"stat": _NAN, "p_value": _NAN, "weight": _NAN, "n": 0}
    cols = _aligned(y_up, p_champion, p_challenger)
    if cols is None:
        return {**out, "untestable_reason": "misaligned"}
    y, p1, p2 = cols
    d = (y - p1) * (p2 - p1)
    out["n"] = len(d)
    spread = float(((p2 - p1) ** 2).sum())
    if spread > 0:
        out["weight"] = round(float(np.clip(d.sum() / spread, 0.0, 1.0)), 4)
    res = diebold_mariano(d, np.zeros(len(d)), h)
    if res.get("untestable_reason"):
        return {**out, "untestable_reason": res["untestable_reason"]}
    stat, p = float(res["dm_stat"]), float(res["p_value"])
    one_sided = 1.0 if spread == 0 else (p / 2 if stat > 0 else 1 - p / 2)
    return {**out, "stat": stat, "p_value": round(one_sided, 4)}


def murphy_diagram(y_up, p_a, p_b, n_theta: int = 99) -> dict:
    """Diagramme de Murphy (Ehm, Gneiting, Jordan et Krüger 2016 ; QT17, lot J) de deux probabilités de hausse.

    Toute fonction de perte cohérente est un mélange de pertes élémentaires, une par seuil θ : agir quand P(hausse) dépasse θ coûte θ si le
    cours baisse, ne pas agir coûte 1 - θ s'il monte. Un modèle dont la courbe est partout la plus basse gagne donc quelle que soit la
    perte retenue ; deux courbes qui se croisent disent que le gagnant dépend du seuil. Deux fois l'aire sous la courbe = le Brier.

    LECTURE DESCRIPTIVE : aucune p-value, un écart entre les courbes peut être du bruit. `verdict` : `a_never_worse`, `b_never_worse`,
    `crossing` ou `same`."""
    theta = (np.arange(n_theta) + 0.5) / n_theta
    cols = _aligned(y_up, p_a, p_b)
    empty = {"theta": theta.tolist(), "score_a": [], "score_b": [], "share_a_better": None, "share_b_better": None, "verdict": None, "n": 0}
    if cols is None or len(cols[0]) == 0:
        return empty
    y, a, b = cols

    def curve(p: np.ndarray) -> np.ndarray:
        n = len(p)
        down, up = np.sort(p[y < 0.5]), np.sort(p[y >= 0.5])
        return (theta * (len(down) - np.searchsorted(down, theta, side="right")) + (1 - theta) * np.searchsorted(up, theta, side="right")) / n

    sa, sb = curve(a), curve(b)
    better_a, better_b = float((sa < sb - 1e-12).mean()), float((sb < sa - 1e-12).mean())
    verdict = ("same" if better_a == better_b == 0 else "a_never_worse" if better_b == 0 else "b_never_worse" if better_a == 0 else "crossing")
    return {"theta": theta.tolist(), "score_a": sa.tolist(), "score_b": sb.tolist(), "share_a_better": better_a, "share_b_better": better_b,
            "verdict": verdict, "n": len(y)}
