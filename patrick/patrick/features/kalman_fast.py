"""Ancien filtre de Kalman (`kalman`) calculé sur de simples nombres : mêmes valeurs au bit près que `vol_models.kalman_filtered_level`,
sans pykalman.

Pourquoi : le modèle a un seul état et une seule observation. `pykalman.KalmanFilter.filter` traite pourtant chaque jour comme un calcul
de matrices 1 x 1 (tableaux masqués de numpy, pseudo-inverse par décomposition en valeurs singulières), soit ~0,2 ms par jour et ~1 s par
série. C'était le plus gros reste de la mise en place du champion d'un duel (338 s pour 226 appels, 20/12/2026).

Pourquoi un module à part : `vol_models.py` fait partie de l'empreinte du code des variables (`pool_cache.FEATURE_CODE_HASH`) ; le
modifier invaliderait tout le cache de variables. Ce module remplace `vol_models.kalman_filtered_level` à l'import du paquet
`patrick.features` (même principe que `hurst_fast`) ; le registre `_PARAMETRIC_MODELS` lit ce nom à chaque appel. Les valeurs étant
identiques au bit près, le cache disque et le cache SQLite `vol_model_cache` gardent leurs clés et leur contenu.

Pourquoi le résultat est identique au bit près : ce sont les mêmes opérations sur des float64, dans le même ordre. En dimension 1, chaque
produit de matrices de pykalman est un seul produit, et `scipy.linalg.pinv([[s]])` vaut exactement `1.0 / s`. D'où `p * (1.0 / s)` et non
`p / s` (deux arrondis, comme l'original), et les `+ 0.0` des décalages nuls de pykalman, qui changent -0.0 en 0.0. Python calcule chaque
opération séparément : aucune fusion multiplication-addition possible.

Cas laissés au calcul d'origine : covariance ou résultat non fini, ou hors de `_MIN_MAGNITUDE`-`_MAX_MAGNITUDE` (pykalman lève une erreur sur un
infini, et LAPACK change d'échelle sur les nombres extrêmes).

Garde-fou : la version rapide ne s'installe que si le code source de `vol_models.kalman_filtered_level` est celui contre lequel elle a été
vérifiée (`_REFERENCE_SOURCE_SHA256`). Sinon le calcul d'origine reprend la main et `tests/features/test_kalman_fast.py` échoue jusqu'à une
nouvelle vérification. Ces tests comparent aussi au pykalman installé : une version qui calculerait autrement les ferait échouer.
"""
from __future__ import annotations

import hashlib
import inspect
import math
from collections.abc import Callable

import numpy as np
import pandas as pd

from patrick.features import vol_models

_REFERENCE_SOURCE_SHA256 = "81abea2f981a4f622a9a6b3a776292a5df03ed5d65c78612fe428a47ee8e4e0e"
# Hors de ces bornes, LAPACK met la matrice à l'échelle avant de la décomposer (seuils ~1e-138 et ~1e138) et `pinv([[s]])` n'est plus toujours
# `1.0 / s` : calcul d'origine. La borne basse ne concerne que `kalman_em` (planchers : 1e-6 pour `kalman`, 1e-12 pour `kalman_mm`).
_MIN_MAGNITUDE = 1e-100
_MAX_MAGNITUDE = 1e100
_INITIAL_COVARIANCE = 1.0       # valeur par défaut de pykalman (`np.eye(1)`), que `kalman_filtered_level` ne change pas

_reference = vol_models.kalman_filtered_level    # le calcul d'origine


def local_level_filter(values: np.ndarray, initial_mean: float, observation_cov: float, transition_cov: float) -> np.ndarray | None:
    """Moyennes filtrées du modèle de niveau local (y = m + e, m = m précédent + u) : les `state_means` de
    `KalmanFilter(transition_matrices=[1], observation_matrices=[1], ...).filter(values)`, au bit près. None si le calcul sort du domaine
    vérifié (voir le module) ; `values` : float64 finis, un par jour."""
    r, q = float(observation_cov), float(transition_cov)
    if not (_MIN_MAGNITUDE < r < _MAX_MAGNITUDE and 0.0 <= q < _MAX_MAGNITUDE):
        return None
    out = []
    mean_pred, cov_pred = float(initial_mean), _INITIAL_COVARIANCE
    for z in values.tolist():
        gain = cov_pred * (1.0 / (cov_pred + r))
        mean = mean_pred + gain * (z - (mean_pred + 0.0))
        cov = cov_pred - gain * cov_pred
        out.append(mean)
        mean_pred, cov_pred = mean + 0.0, cov + q
    # La covariance reste entre 0 et max(1, r) + q, bornés à l'entrée ; une moyenne non finie se propage jusqu'au dernier jour.
    if out and not math.isfinite(out[-1]):
        return None
    return np.array(out, dtype=np.float64)


def kalman_filtered_level(series: pd.Series, fit_end_idx: int | None = None) -> pd.Series:
    """Remplace `vol_models.kalman_filtered_level` : même signature, mêmes valeurs au bit près (voir la docstring du module). La
    préparation (valeurs manquantes, coupe, covariances estimées sur le train) est celle de l'original, ligne pour ligne."""
    values = series.replace([np.inf, -np.inf], np.nan).ffill().bfill().values.astype(float)
    if len(values) < 5 or not np.isfinite(values).all():
        return pd.Series(np.nan, index=series.index, name="kalman_filtered")
    fit_end = min(fit_end_idx, len(values)) if fit_end_idx is not None else len(values)
    fit_end = max(fit_end, 5)
    fit_values = values[:fit_end]
    diffs = np.diff(fit_values)
    state_means = local_level_filter(
        values, initial_mean=values[0],
        observation_cov=max(np.var(fit_values) * 0.1, 1e-6),
        transition_cov=max(np.var(diffs) * 0.1, 1e-6) if len(diffs) else 1.0,
    )
    if state_means is None:
        return _reference(series, fit_end_idx)
    return pd.Series(state_means, index=series.index, name="kalman_filtered")


def source_sha256(function: Callable) -> str | None:
    """Empreinte du code source d'une fonction, sans tenir compte des fins de ligne ; None si la source est illisible."""
    try:
        source = inspect.getsource(function)
    except (OSError, TypeError):
        return None
    return hashlib.sha256(source.replace("\r\n", "\n").encode()).hexdigest()


INSTALLED = source_sha256(_reference) == _REFERENCE_SOURCE_SHA256
if INSTALLED:
    vol_models.kalman_filtered_level = kalman_filtered_level
