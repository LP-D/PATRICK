"""Lot 4 du 26/12/2026, étiquettes et poids d'exemple, autour d'un classifieur quelconque : ML13 lissage près des seuils, ML14 poids selon
l'ampleur, ML15 mouvements ambigus écartés, ML22 apprentissage confiant, ML23 mixup temporel. Mesures :
`docs/research/quant-4-modeles-2026-12-26.md`.

Une étiquette partagée entre plusieurs classes devient plusieurs lignes identiques de poids différents : tout classifieur qui accepte
`sample_weight` convient."""
from __future__ import annotations

from collections.abc import Callable

import numpy as np

from patrick.models.ml_linear import sigmoid


def fit_soft(factory: Callable, X, soft: np.ndarray, sample_weight=None, floor: float = 1e-3):
    """Ajuste `factory()` sur des étiquettes partagées `soft (lignes, classes)`. Une part sous `floor` est oubliée."""
    X, w = np.asarray(X, dtype=float), np.ones(len(X)) if sample_weight is None else np.asarray(sample_weight, dtype=float)
    rows, classes = np.nonzero(soft > floor)
    return factory().fit(X[rows], classes, sample_weight=soft[rows, classes] * w[rows])


def smooth_labels(ret, low: float, high: float, width: float) -> np.ndarray:
    """ML13 : part de chaque classe pour un rendement `ret`, seuils `low < 0 < high` ; à un seuil la ligne compte pour moitié de chaque
    côté, à plusieurs `width` elle n'a qu'une classe. `width` est l'échelle de la logistique, dans l'unité de `ret`."""
    ret = np.asarray(ret, dtype=float)
    edges = np.sort([min(low, 0.0), 0.0, max(high, 0.0)])
    above = np.column_stack([np.ones(len(ret)), *(sigmoid((ret - e) / width) for e in edges), np.zeros(len(ret))])
    return above[:, :-1] - above[:, 1:]


def magnitude_weights(z, low: float = 0.25, high: float = 4.0) -> np.ndarray:
    """ML14 : poids proportionnel à l'ampleur `|z|` du rendement (en volatilités), borné autour de sa médiane, moyenne 1."""
    size = np.abs(np.asarray(z, dtype=float))
    w = np.clip(size / max(float(np.median(size)), 1e-12), low, high)
    return w / w.mean()


def clear_moves(z, share: float = 0.3) -> np.ndarray:
    """ML15 : vrai pour les lignes gardées ; la part `share` des plus petits mouvements, dont le signe est surtout du bruit, est écartée."""
    size = np.abs(np.asarray(z, dtype=float))
    return size >= np.quantile(size, share)


def out_of_fold(factory: Callable, X, y, gap: int, n_splits: int = 4) -> np.ndarray:
    """Probabilités de chaque ligne par un modèle qui ne l'a pas vue : blocs consécutifs, `gap` lignes retirées de chaque côté."""
    X, y = np.asarray(X, dtype=float), np.asarray(y)
    classes, out = np.unique(y), np.zeros((len(y), len(np.unique(y))))
    for block in np.array_split(np.arange(len(y)), n_splits):
        rows = np.r_[0:max(block[0] - gap, 0), min(block[-1] + 1 + gap, len(y)):len(y)]
        model = factory().fit(X[rows], y[rows])
        out[np.ix_(block, np.searchsorted(classes, model.classes_))] = model.predict_proba(X[block])
    return out


def confident_mask(proba: np.ndarray, y) -> np.ndarray:
    """ML22 : faux pour les lignes dont l'étiquette est jugée erronée (Northcutt et al., 2021). Le seuil d'une classe est la probabilité
    moyenne que le modèle lui donne sur ses propres lignes ; une ligne est suspecte quand une AUTRE classe dépasse son seuil et domine."""
    classes, codes = np.unique(np.asarray(y), return_inverse=True)
    thresholds = np.array([proba[codes == k, k].mean() for k in range(len(classes))])
    eligible = np.where(proba >= thresholds, proba, -1.0)
    best = eligible.argmax(axis=1)
    return ~((eligible.max(axis=1) > 0) & (best != codes))


def temporal_mixup(X, y, n_classes: int, reach: int = 20, alpha: float = 0.4, seed: int = 42) -> tuple[np.ndarray, np.ndarray]:
    """ML23 : (lignes d'origine puis mélanges, étiquettes partagées). Chaque ligne est mélangée à une autre, au plus `reach` lignes plus loin,
    avec un poids tiré d'une loi bêta (Zhang et al., 2018)."""
    X, codes = np.asarray(X, dtype=float), np.asarray(y).astype(int)
    rng, n = np.random.default_rng(seed), len(codes)
    other = np.clip(np.arange(n) + rng.integers(1, reach + 1, n) * rng.choice([-1, 1], n), 0, n - 1)
    lam, hits = rng.beta(alpha, alpha, n)[:, None], np.eye(n_classes)[codes]
    return np.vstack([X, lam * X + (1 - lam) * X[other]]), np.vstack([hits, lam * hits + (1 - lam) * hits[other]])
