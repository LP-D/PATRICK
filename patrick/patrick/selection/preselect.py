"""Avant la sélection de variables, deux options désactivées :

- CO31 `drop_constant` : une variable constante sur l'entraînement d'un pli est retirée de ce pli (elle ne peut rien apprendre, et ne doit pas
  compléter une sélection trop courte). Sans l'option, elle est seulement signalée (`constant_note`).
- OP33 `correlation` : le premier tri du pool se fait par corrélation de rang avec la direction, au lieu d'un modèle XGBoost de 60 arbres.
  Bien plus rapide, mais aveugle à une variable qui n'agit que par interaction ou par son amplitude.

Tout est lu sur le seul entraînement du pli."""
from __future__ import annotations

import numpy as np

from patrick.selection._common import rank_top


def constant_columns(X: np.ndarray) -> np.ndarray:
    """Masque des colonnes dont toutes les valeurs sont égales."""
    X = np.asarray(X)
    return (X == X[:1]).all(axis=0) if len(X) else np.zeros(X.shape[1], dtype=bool)


def _ranks(X: np.ndarray) -> np.ndarray:
    from scipy.stats import rankdata
    return rankdata(X, axis=0)


def correlation_strength(X: np.ndarray, y: np.ndarray, block: int = 1000) -> np.ndarray:
    """|corrélation de rang| de chaque colonne avec la direction (classes 2 et 3 = hausse) ; 0 pour une colonne constante."""
    up = (np.asarray(y) >= 2).astype(float)
    up -= up.mean()
    out = np.zeros(X.shape[1])
    for start in range(0, X.shape[1], block):
        r = _ranks(X[:, start:start + block])
        r -= r.mean(axis=0)
        scale = np.sqrt((r ** 2).sum(axis=0) * (up ** 2).sum())
        out[start:start + block] = np.abs(np.divide(up @ r, scale, out=np.zeros(r.shape[1]), where=scale > 0))
    return out


def options_of(selection) -> dict:
    """Arguments `pre` de la sélection ; `{}` pour un run qui n'utilise aucune des deux options."""
    return {**({"drop_constant": True} if selection.drop_constant else {}), **({"correlation": True} if selection.correlation_prefilter else {})}


def kept_columns(X: np.ndarray, y: np.ndarray, prefilter: int, *, drop_constant: bool = False, correlation: bool = False) -> np.ndarray:
    """Indices gardés avant la sélection, dans l'ordre des colonnes. Un pli où tout serait constant garde tout."""
    keep = np.arange(X.shape[1])
    if drop_constant and (~constant_columns(X)).any():
        keep = keep[~constant_columns(X)]
    if correlation and len(keep) > prefilter:
        keep = np.sort(keep[rank_top(correlation_strength(X[:, keep], y), prefilter)])
    return keep


def constant_note(X: np.ndarray, names: list[str] | None, dropped: bool) -> str:
    mask = constant_columns(X)
    if not mask.any():
        return ""
    where = np.flatnonzero(mask)
    shown = ", ".join(names[i] for i in where[:3]) + ("..." if len(where) > 3 else "") if names is not None else ""
    return (f"  [WARN] {len(where)} variable(s) constante(s) sur l'entraînement de ce pli{f' ({shown})' if shown else ''} : "
            f"{'retirées de ce pli' if dropped else 'gardées, sans effet'}")
