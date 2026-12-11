"""Filtre de Kalman des runs neufs (C9, C10, A6 des 200 idées) : `kalman_mm` (covariances par la méthode des moments) et `kalman_em`
(covariances par maximum de vraisemblance, algorithme EM ; lent, sur demande).

Ce que corrige ce module par rapport à `vol_models.kalman_filtered_level` (gardé tel quel : les runs enregistrés le rejouent) :
- C10 : l'ancien filtre fixe la variance du bruit d'observation à 10 % de la variance du NIVEAU sur le train. Sur un cours en tendance,
  cette variance croît avec la longueur du train (mesure sur une marche aléatoire : r = 15,8 à 1 500 lignes, 1 370 à 6 000, pour un vrai
  bruit de 0,25) : la même variable change d'échelle de lissage d'un pli à l'autre et lisse bien plus que le modèle ne le dit.
  Ici, modèle de niveau local y_t = m_t + e_t (variance r), m_t = m_{t-1} + u_t (variance q) : les différences d_t = u_t + e_t - e_{t-1}
  ont Var(d) = q + 2r et Cov(d_t, d_{t-1}) = -r. D'où r = -autocovariance d'ordre 1 des différences, q = Var(d) - 2r, sur le train du pli :
  deux moments des DIFFÉRENCES, qui ne dépendent pas de la longueur du train (même marche aléatoire : r = 0,22 puis 0,27, q = 1,00 puis 0,99).
- A6 : `kalman_em` estime r et q par EM (pykalman) sur le train, à partir des moments. Mesure : 4,5 s par série à 1 500 lignes, 18 s à
  6 000, contre un temps négligeable pour les moments ; d'où les moments pour les runs neufs, l'EM sur demande seulement.
- C9 : l'ancien filtre comblait les premières valeurs manquantes par la première valeur connue (`bfill`, une valeur FUTURE). Ici le filtre
  part de la première valeur finie ; avant elle, la variable est absente (NaN).

Module à part pour la même raison que `vol_models_extra` : `vol_models.py` fait partie de l'empreinte du cache de variables ; son empreinte
(`CODE_HASH`) n'entre dans la clé du cache que pour un run qui choisit l'un de ses modèles (`pipeline/identity.py::_features_payload`).
"""
from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np
import pandas as pd

from patrick.features import vol_models

MODELS = ("kalman_mm", "kalman_em")
# Les runs neufs remplacent l'ancien filtre par celui-ci (`pipeline/engine.py::run_pipeline`).
NEW_RUN_REPLACEMENT = {"kalman": "kalman_mm"}
EM_ITERATIONS = 10
_FLOOR = 1e-12
CODE_HASH = hashlib.sha256(Path(__file__).read_bytes().replace(b"\r\n", b"\n")).hexdigest()[:16]


def moment_covariances(fit_values: np.ndarray) -> tuple[float, float]:
    """(r, q) du modèle de niveau local par la méthode des moments des différences (voir le module). r est borné à 0 (une autocorrélation
    positive des différences n'a pas de bruit d'observation à attribuer) ; q garde un plancher relatif pour rester défini."""
    d = np.diff(np.asarray(fit_values, dtype=float))
    if len(d) < 3:
        return 1.0, 1.0
    dc = d - d.mean()
    var_d = float(np.mean(dc * dc))
    r = max(-float(np.mean(dc[1:] * dc[:-1])), 0.0)
    q = max(var_d - 2.0 * r, var_d * 1e-3, _FLOOR)
    return max(r, _FLOOR), q


def _filtered(series: pd.Series, fit_end_idx: int | None, name: str, em: bool) -> pd.Series:
    from pykalman import KalmanFilter

    values = series.replace([np.inf, -np.inf], np.nan).to_numpy(dtype=float)
    out = pd.Series(np.nan, index=series.index, name=name)
    finite = np.flatnonzero(np.isfinite(values))
    if len(finite) < 5:
        return out
    start = int(finite[0])
    filled = pd.Series(values[start:]).ffill().to_numpy()            # trous intérieurs : dernière valeur connue (rien du futur)
    fit_end = len(values) if fit_end_idx is None else min(int(fit_end_idx), len(values))
    fit_values = filled[:max(fit_end - start, 0)]
    if len(fit_values) < 5:
        return out
    r, q = moment_covariances(fit_values)
    kf = KalmanFilter(transition_matrices=[1], observation_matrices=[1], initial_state_mean=filled[0],
                      observation_covariance=r, transition_covariance=q)
    if em:
        kf = kf.em(fit_values, n_iter=EM_ITERATIONS, em_vars=["observation_covariance", "transition_covariance"])
    state_means, _ = kf.filter(filled)
    out.iloc[start:] = state_means.ravel()
    return out


def kalman_moments_level(series: pd.Series, fit_end_idx: int | None = None) -> pd.Series:
    """Niveau filtré (passe causale `.filter()`), covariances par les moments sur `series[:fit_end_idx]` (le train du pli)."""
    return _filtered(series, fit_end_idx, "kalman_mm_filtered", em=False)


def kalman_em_level(series: pd.Series, fit_end_idx: int | None = None) -> pd.Series:
    """Idem, covariances par EM sur le train du pli (point de départ : les moments)."""
    return _filtered(series, fit_end_idx, "kalman_em_filtered", em=True)


_OUTPUT_COLUMN = {"kalman_mm": "kalman_mm_filtered", "kalman_em": "kalman_em_filtered"}


def register() -> None:
    """Ajoute les deux filtres au registre de `vol_models` (idempotent)."""
    vol_models._PARAMETRIC_MODELS.update({
        "kalman_mm": lambda s, fit_end_idx, test_end_idx: kalman_moments_level(s, fit_end_idx=fit_end_idx).to_frame(),
        "kalman_em": lambda s, fit_end_idx, test_end_idx: kalman_em_level(s, fit_end_idx=fit_end_idx).to_frame(),
    })
    vol_models._MODEL_OUTPUT_COLUMN.update(_OUTPUT_COLUMN)
    vol_models.PARAMETRIC_VOL_MODELS = frozenset(vol_models._PARAMETRIC_MODELS)


def form_models(models: list[str]) -> list[str]:
    """Cases du formulaire pour une configuration enregistrée : `kalman_mm` (posé par un run neuf) se relit « Filtre de Kalman »."""
    back = {new: old for old, new in NEW_RUN_REPLACEMENT.items()}
    out: list[str] = []
    for m in models:
        m = back.get(m, m)
        if m not in out:
            out.append(m)
    return out


def new_run_models(models: list[str]) -> list[str]:
    """Liste de modèles d'un run neuf : l'ancien filtre de Kalman remplacé par `kalman_mm`, sans doublon, ordre gardé."""
    out: list[str] = []
    for m in models:
        m = NEW_RUN_REPLACEMENT.get(m, m)
        if m not in out:
            out.append(m)
    return out


register()
