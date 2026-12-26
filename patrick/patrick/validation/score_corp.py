"""Fiabilité CORP (PC1) et décomposition des scores (PC2) : Dimitriadis, Gneiting et Jordan (2021).

L'ECE dépend du découpage en tranches. Ici la courbe de fiabilité est la régression isotone des hausses réalisées sur P(hausse) : aucune
tranche à choisir. La même courbe décompose exactement un score propre S (Brier ou log-loss) :

    S = MCB - DSC + UNC

- MCB, mauvaise calibration : ce qu'une recalibration croissante idéale enlèverait ;
- DSC, discrimination : ce que le modèle recalibré gagne sur la fréquence de base ;
- UNC, incertitude : le score de la fréquence de base, le même pour tous les modèles sur les mêmes lignes.

Un modèle n'apporte quelque chose que si DSC > MCB. LIMITE : la courbe est ajustée sur les lignes jugées, MCB et DSC sont donc tous deux
positifs même pour un modèle sans talent. `mcb_null` donne le MCB moyen attendu d'un modèle parfaitement calibré sur autant de lignes."""
from __future__ import annotations

import numpy as np

EPS = 1e-15
SCORES = ("brier", "log")


def _clean(p, y) -> tuple[np.ndarray, np.ndarray]:
    p, y = np.asarray(p, dtype=float).ravel(), np.asarray(y, dtype=float).ravel()
    ok = np.isfinite(p) & np.isfinite(y)
    return np.clip(p[ok], 0.0, 1.0), y[ok]


def recalibrated(p, y) -> np.ndarray:
    """Valeur isotone de chaque ligne ; les probabilités égales sont d'abord regroupées (même P, même valeur)."""
    from sklearn.isotonic import isotonic_regression

    p, y = np.asarray(p, dtype=float), np.asarray(y, dtype=float)
    _, inverse, count = np.unique(p, return_inverse=True, return_counts=True)
    mean = np.bincount(inverse, weights=y) / count
    return np.asarray(isotonic_regression(mean, sample_weight=count.astype(float)))[inverse]


def _score(p: np.ndarray, y: np.ndarray, kind: str) -> float:
    if kind == "brier":
        return float(np.mean((p - y) ** 2))
    if kind == "log":
        q = np.clip(p, EPS, 1 - EPS)
        return float(-np.mean(np.where(y >= 0.5, np.log(q), np.log(1 - q))))
    raise ValueError(f"score inconnu {kind!r} ({SCORES})")


def _draw(p: np.ndarray, horizon: int, rng: np.random.Generator) -> np.ndarray:
    """Hausses tirées sous H0 « calibré » ; un même tirage uniforme par bloc de `horizon` lignes imite les labels qui se chevauchent."""
    h = max(int(horizon), 1)
    return (np.repeat(rng.random(len(p) // h + 1), h)[:len(p)] < p).astype(float)


def decomposition(p, y, kind: str = "brier", *, horizon: int = 1, n_null: int = 0, seed: int = 0) -> dict:
    """`{score, mcb, dsc, unc, skill, n}` ; `skill` = (DSC - MCB) / UNC = 1 - S / UNC. `n_null` > 0 ajoute `mcb_null` et `mcb_p_value`
    (part des tirages calibrés dont le MCB atteint celui observé). Lignes dans l'ordre du temps quand `horizon` > 1."""
    p, y = _clean(p, y)
    if len(p) == 0:
        return {"score": np.nan, "mcb": np.nan, "dsc": np.nan, "unc": np.nan, "skill": np.nan, "n": 0}
    s, s_cal = _score(p, y, kind), _score(recalibrated(p, y), y, kind)
    s_base = _score(np.full(len(y), y.mean()), y, kind)
    out = {"score": s, "mcb": s - s_cal, "dsc": s_base - s_cal, "unc": s_base,
           "skill": 1 - s / s_base if s_base > 1e-12 else np.nan, "n": len(p)}
    if n_null > 0:
        rng = np.random.default_rng(seed)
        null = np.empty(n_null)
        for b in range(n_null):
            yb = _draw(p, horizon, rng)
            null[b] = _score(p, yb, kind) - _score(recalibrated(p, yb), yb, kind)
        out["mcb_null"] = float(null.mean())
        out["mcb_p_value"] = float((1 + (null >= out["mcb"]).sum()) / (n_null + 1))
    return out


def reliability_curve(p, y, *, horizon: int = 1, level: float = 0.9, n_draws: int = 200, seed: int = 0) -> dict:
    """PC1 : points de la courbe CORP et bande de cohérence (où la courbe tomberait si le modèle était calibré).

    `x` : P(hausse) distinctes, `curve` : fréquence isotone, `low` / `high` : bande au niveau `level`, `outside` : part des lignes dont la
    courbe sort de la bande."""
    p, y = _clean(p, y)
    if len(p) == 0:
        return {"x": [], "curve": [], "low": [], "high": [], "outside": np.nan, "n": 0}
    x, first, count = np.unique(p, return_index=True, return_counts=True)
    curve = recalibrated(p, y)[first]
    rng = np.random.default_rng(seed)
    sims = np.array([recalibrated(p, _draw(p, horizon, rng))[first] for _ in range(n_draws)])
    low, high = np.quantile(sims, [(1 - level) / 2, (1 + level) / 2], axis=0)
    out = (curve < low - 1e-12) | (curve > high + 1e-12)
    return {"x": x.tolist(), "curve": curve.tolist(), "low": low.tolist(), "high": high.tolist(),
            "outside": float((out * count).sum() / count.sum()), "n": len(p)}
