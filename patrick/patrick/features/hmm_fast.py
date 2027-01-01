"""Filtre causal du HMM compilé avec numba : remplace `vol_models.hmm_filtered_states` et `regime_detection._causal_forward_filtered_probs`.

Pourquoi : la récursion d'origine appelle `scipy.special.logsumexp` et `scipy.stats.norm.logpdf` pour chaque jour et chaque état. C'est
presque tout le temps d'un HMM (mesures dans `docs/audits/hmm-compile-2026-12-28.md`). Seule cette boucle est compilée : l'estimation du
modèle reste celle de hmmlearn. La compiler aussi ne gagnait rien de mesurable et changeait des scores.

Pourquoi un module à part : `vol_models.py` fait partie de l'empreinte du code des variables (`pool_cache.FEATURE_CODE_HASH`) et
`regime_detection.py` de celle des analyses gardées (`result_store.code_fingerprint`) ; les modifier invaliderait ces caches. Ce module remplace
les deux fonctions à l'import du paquet `patrick.features` (même principe que `kalman_fast`) ; leurs appelants lisent ces noms à chaque appel.

Écart avec l'original : mêmes formules, dans le même ordre, mais PAS au bit près, contrairement à `kalman_fast`. numpy et numba
n'emploient pas la même exponentielle ni le même logarithme, d'où des arrondis différents (`tests/features/test_hmm_fast.py` borne l'écart à 1e-9). L'original n'est
d'ailleurs pas reproductible au bit près : son k-means de départ, sur plusieurs fils, change au dernier chiffre d'un appel à l'autre.

Cas laissés au calcul d'origine : numba absent ou compilation impossible, résultat non fini.

Garde-fou : chaque version rapide ne s'installe que si le code source de l'original est celui contre lequel elle a été vérifiée
(`_STATES_SHA256`, `_PROBS_SHA256`). Sinon le calcul d'origine reprend la main et les tests échouent jusqu'à une nouvelle vérification.
"""
from __future__ import annotations

import functools
import logging
import math
from collections.abc import Callable
from typing import TYPE_CHECKING

import numpy as np
import pandas as pd

from patrick.features import regime_detection, vol_models
from patrick.features.kalman_fast import source_sha256

if TYPE_CHECKING:
    from hmmlearn.hmm import GaussianHMM

logger = logging.getLogger("patrick.hmm_fast")

_STATES_SHA256 = "3aac495524d1ac79d934074cd06ca16a221b35c18ca2f3c48a59bf8dabb002ff"
_PROBS_SHA256 = "9df52e8571d5b9225f76c981f12e0a0c82cfc48ad6ad3dfc2db03c177a975d4b"

_reference_states = vol_models.hmm_filtered_states                             # les calculs d'origine
_reference_probs = regime_detection._causal_forward_filtered_probs


def _forward(x: np.ndarray, log_start: np.ndarray, log_trans: np.ndarray, means: np.ndarray, sds: np.ndarray) -> np.ndarray:
    """Récursion avant en log. Somme des exponentielles écrite comme dans scipy : le maximum est sorti de la somme, puis `log1p`."""
    n, k_states = len(x), len(means)
    out = np.empty((n, k_states))
    terms = np.empty(k_states)
    log_c = math.log(math.sqrt(2 * math.pi))
    for t in range(n):
        for k in range(k_states):
            z = (x[t] - means[k]) / sds[k]
            emission = -(z * z) / 2.0 - log_c - math.log(sds[k])
            if t == 0:
                out[t, k] = log_start[k] + emission
                continue
            top = -np.inf
            for j in range(k_states):
                terms[j] = out[t - 1, j] + log_trans[j, k]
                top = max(top, terms[j])
            ties, rest = 0.0, 0.0
            for j in range(k_states):
                if terms[j] == top:
                    ties += 1.0
                else:
                    rest += math.exp(terms[j] - top)
            out[t, k] = math.log1p(rest / ties) + math.log(ties) + top + emission if ties else np.nan
    return out


@functools.lru_cache(maxsize=1)
def _compiled() -> Callable | None:
    """`_forward` compilée, au premier usage : importer numba coûte trop cher pour le faire à chaque démarrage de l'application."""
    try:
        import numba

        loop = numba.njit(cache=True)(_forward)
        loop(np.zeros(2), np.zeros(1), np.zeros((1, 1)), np.zeros(1), np.ones(1))
    except Exception as e:  # noqa: BLE001 -- numba absent, dossier de cache interdit, version incompatible : l'original suffit
        logger.warning("Filtre HMM non compilé, calcul d'origine : %s", e)
        return None
    return loop


def forward_filter(x: np.ndarray, model: GaussianHMM) -> np.ndarray | None:
    """Probabilité filtrée de chaque état, un jour par ligne ; None si le calcul d'origine doit reprendre la main."""
    from scipy.special import logsumexp

    loop = _compiled()
    if loop is None:
        return None
    means = np.array(model.means_, dtype=np.float64).ravel()
    log_alpha = loop(np.array(x[:, 0], dtype=np.float64), np.log(model.startprob_ + 1e-300),
                     np.ascontiguousarray(np.log(model.transmat_ + 1e-300)), means, np.sqrt(_variances(model)))
    if not np.isfinite(log_alpha).all():
        return None
    return np.exp(log_alpha - logsumexp(log_alpha, axis=1, keepdims=True))


def _variances(model: GaussianHMM) -> np.ndarray:
    return np.clip(model.covars_.reshape(model.n_components, -1)[:, 0], 1e-12, None)


def hmm_filtered_states(series: pd.Series, n_states: int = 2, seed: int = 42, fit_end_idx: int | None = None) -> pd.DataFrame | None:
    """Remplace `vol_models.hmm_filtered_states` : même signature. La préparation et l'estimation sont celles de l'original, ligne pour ligne."""
    from hmmlearn.hmm import GaussianHMM

    if _compiled() is None:
        return _reference_states(series, n_states, seed, fit_end_idx)
    ret = vol_models.safe_pct_change(series).dropna()
    x = ret.values.reshape(-1, 1)
    if len(x) < 100:
        return None
    x_fit = x
    cutoff = vol_models._fit_cutoff_date(series, fit_end_idx)
    if cutoff is not None:
        fit_mask = np.asarray(ret.index < cutoff)
        x_fit = x[fit_mask] if fit_mask.sum() >= 100 else x
    model = GaussianHMM(n_components=n_states, covariance_type="diag", random_state=seed, n_iter=100)
    try:
        model.fit(x_fit)
    except vol_models.NUMERICAL_ERRORS as e:
        print(f"  [WARN] HMM: {str(e)[:100]}")
        return None
    filtered = forward_filter(x, model)
    if filtered is None:
        return _reference_states(series, n_states, seed, fit_end_idx)
    order = np.argsort(_variances(model), kind="stable")
    return pd.DataFrame(filtered[:, order], index=ret.index, columns=list(range(n_states)))


def causal_forward_filtered_probs(x: np.ndarray, n_states: int, seed: int, fit_end_idx: int | None) -> tuple[np.ndarray, GaussianHMM]:
    """Remplace `regime_detection._causal_forward_filtered_probs` : même signature, même estimation."""
    from hmmlearn.hmm import GaussianHMM

    if _compiled() is None:
        return _reference_probs(x, n_states, seed, fit_end_idx)
    cutoff = regime_detection._fit_cutoff_index(len(x), fit_end_idx)
    model = GaussianHMM(n_components=n_states, covariance_type="diag", random_state=seed, n_iter=100)
    model.fit(x[:cutoff] if cutoff >= 100 else x)
    filtered = forward_filter(x, model)
    if filtered is None:
        return _reference_probs(x, n_states, seed, fit_end_idx)
    return filtered, model


STATES_INSTALLED = source_sha256(_reference_states) == _STATES_SHA256
if STATES_INSTALLED:
    vol_models.hmm_filtered_states = hmm_filtered_states
PROBS_INSTALLED = source_sha256(_reference_probs) == _PROBS_SHA256
if PROBS_INSTALLED:
    regime_detection._causal_forward_filtered_probs = causal_forward_filtered_probs
