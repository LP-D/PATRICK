"""Filtres de Kalman des runs neufs (`kalman_mm`, `kalman_em`) calculés sur de simples nombres : mêmes valeurs au bit près que
`kalman_variants._filtered`, sans la passe `KalmanFilter.filter` de pykalman.

Pourquoi : c'est le même modèle à un état et une observation que l'ancien `kalman` (voir `kalman_fast`), avec d'autres covariances. Tout run
neuf le calcule, comme le challenger de chaque duel. Pour `kalman_em`, l'estimation des covariances (EM) reste celle de pykalman : seule la
passe finale change.

Pourquoi un module à part : l'empreinte de `kalman_variants.py` (`CODE_HASH`) entre dans la clé du cache de variables des runs qui choisissent
ces modèles ; modifier ce fichier rendrait leurs pools illisibles. Ce module remplace `kalman_variants._filtered` à l'import du paquet
`patrick.features` ; `kalman_moments_level` et `kalman_em_level` lisent ce nom à chaque appel.

Les covariances viennent de `kalman_variants.moment_covariances`, appelée et non recopiée : si elle change, `CODE_HASH` change et ce module
suit. Cas laissés au calcul d'origine : ceux que `kalman_fast.local_level_filter` refuse.

Garde-fou : la version rapide ne s'installe que si le code source de `kalman_variants._filtered` est celui contre lequel elle a été vérifiée
(`_REFERENCE_SOURCE_SHA256`). Sinon le calcul d'origine reprend la main et `tests/features/test_kalman_variants_fast.py` échoue jusqu'à une
nouvelle vérification.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from patrick.features import kalman_fast, kalman_variants

_REFERENCE_SOURCE_SHA256 = "839da1e8c5b49cefbe1527cdebba980747406b88f7ddedafc2dbea2345f4a3a9"

_reference = kalman_variants._filtered    # le calcul d'origine


def _filtered(series: pd.Series, fit_end_idx: int | None, name: str, em: bool) -> pd.Series:
    """Remplace `kalman_variants._filtered` : même signature, mêmes valeurs au bit près (voir la docstring du module). La préparation (première
    valeur finie, trous, coupe, covariances estimées sur le train) est celle de l'original, ligne pour ligne."""
    values = series.replace([np.inf, -np.inf], np.nan).to_numpy(dtype=float)
    out = pd.Series(np.nan, index=series.index, name=name)
    finite = np.flatnonzero(np.isfinite(values))
    if len(finite) < 5:
        return out
    start = int(finite[0])
    filled = pd.Series(values[start:]).ffill().to_numpy()
    fit_end = len(values) if fit_end_idx is None else min(int(fit_end_idx), len(values))
    fit_values = filled[:max(fit_end - start, 0)]
    if len(fit_values) < 5:
        return out
    r, q = kalman_variants.moment_covariances(fit_values)
    kf = None
    if em:
        from pykalman import KalmanFilter

        kf = KalmanFilter(transition_matrices=[1], observation_matrices=[1], initial_state_mean=filled[0],
                          observation_covariance=r, transition_covariance=q)
        kf = kf.em(fit_values, n_iter=kalman_variants.EM_ITERATIONS, em_vars=["observation_covariance", "transition_covariance"])
        r, q = kf.observation_covariance.item(), kf.transition_covariance.item()
    state_means = kalman_fast.local_level_filter(filled, initial_mean=filled[0], observation_cov=r, transition_cov=q)
    if state_means is None:
        if kf is None:
            return _reference(series, fit_end_idx, name, em)
        state_means = kf.filter(filled)[0].ravel()       # covariances déjà estimées : l'EM n'est pas refait
    out.iloc[start:] = state_means
    return out


INSTALLED = kalman_fast.source_sha256(_reference) == _REFERENCE_SOURCE_SHA256
if INSTALLED:
    kalman_variants._filtered = _filtered
