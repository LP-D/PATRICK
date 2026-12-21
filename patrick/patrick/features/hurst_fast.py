"""Exposant de Hurst glissant calculé d'un bloc : mêmes valeurs au bit près que `spike.rolling_hurst`, beaucoup plus vite.

Pourquoi : la passe de prédictions reconstruit les pools de variables série par série, et `spike.rolling_hurst`
(`rolling(w).apply(_hurst_of_window)`) appelle numpy jour par jour : six écarts-types et un `np.polyfit` par fenêtre, ~190 µs,
soit ~1,1 s par colonne sur 6 000 jours et quatre colonnes par série (fenêtres 100, 66, 252 et 504).

Pourquoi un module à part : `spike.py` fait partie de l'empreinte du code des variables (`pool_cache.FEATURE_CODE_HASH`) ; le modifier
invaliderait tout le cache de variables. Ce module remplace `spike.rolling_hurst` à l'import du paquet `patrick.features` (même
principe que `vol_models_extra`). Les valeurs étant identiques au bit près, le cache disque garde sa clé et son contenu.

Pourquoi le résultat est identique au bit près : ce sont les mêmes opérations numpy, sur les mêmes nombres, dans le même ordre.
- Écarts-types : `np.std` sur des lignes contiguës, une fenêtre par ligne. numpy somme chaque ligne par paires, exactement comme
  la fenêtre seule ; d'où la copie contiguë, car une vue glissante pourrait être sommée dans un autre ordre.
- Différences : les `x[lag:] - x[:-lag]` d'une fenêtre sont une tranche des différences de toute la série (même soustraction).
- Pente : `np.polyfit` prépare une matrice qui ne dépend que des retards, puis appelle `lstsq` (LAPACK `gelsd`). Ici la matrice est
  préparée une fois comme dans `polyfit`, puis `gelsd` est appelé une fois par fenêtre, avec un seul second membre, par la fonction
  interne de numpy qu'appelle `np.linalg.lstsq` (repli sur `np.linalg.lstsq` si elle manque).
- Cas hors du calcul d'un bloc (fenêtre < 20 ou très longue, fenêtre en durée, DataFrame, type non flottant) : calcul d'origine.

Garde-fou : la version rapide ne s'installe que si le code source de `spike.rolling_hurst` et de `spike._hurst_of_window` est celui
contre lequel elle a été vérifiée (`_REFERENCE_SOURCE_SHA256`). Si `spike.py` change, le calcul d'origine reprend la main et
`tests/features/test_hurst_fast.py` échoue jusqu'à une nouvelle vérification.
"""
from __future__ import annotations

import hashlib
import inspect
import warnings

import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view

from patrick.features import spike

try:
    from numpy.linalg import _umath_linalg
    _GELSD = getattr(_umath_linalg, "lstsq", None)    # ce qu'appelle `np.linalg.lstsq` (numpy >= 2)
except ImportError:                                    # pragma: no cover
    _GELSD = None

_REFERENCE_SOURCE_SHA256 = "0064cef39df3ac276250bf44d530b9d5da66d5e7c0dc8d6e2e65b1fcffd63948"
_LAGS = (2, 4, 8, 16, 32)       # = `spike._hurst_of_window`
_MIN_WINDOW = 20                # en dessous, `_hurst_of_window` rend toujours NaN : le calcul d'origine suffit
_MAX_WINDOW = 4096              # au-delà, numpy pourrait découper ses sommes autrement (tampon de 8 192 éléments) : calcul d'origine
_BLOCK_ELEMS = 1 << 20          # fenêtres copiées par bloc d'environ 8 Mo

_reference = spike.rolling_hurst    # le calcul d'origine


def _window_std(values: np.ndarray, length: int) -> np.ndarray:
    """`np.std(values[i:i + length])` pour chaque i, une ligne contiguë par fenêtre (même sommation que la fenêtre seule)."""
    windows = sliding_window_view(values, length)
    out = np.empty(len(windows))
    step = max(1, _BLOCK_ELEMS // length)
    for start in range(0, len(windows), step):
        out[start:start + step] = np.std(np.ascontiguousarray(windows[start:start + step]), axis=1)
    return out


def _raise_lstsq(err, flag):
    raise np.linalg.LinAlgError("SVD did not converge in Linear Least Squares")


def _polyfit_slopes(log_tau: np.ndarray, lags: list[int]) -> np.ndarray:
    """Pente de `np.polyfit(np.log(lags), ligne, 1)` pour chaque ligne de `log_tau`, au bit près."""
    # Préparation de `np.polyfit`, à l'identique : x + 0.0, rcond, matrice de Vandermonde mise à l'échelle.
    x = np.asarray(np.log(lags)) + 0.0
    rcond = len(x) * np.finfo(x.dtype).eps
    lhs = np.vander(x, 2)
    scale = np.sqrt((lhs * lhs).sum(axis=0))
    lhs /= scale
    y = log_tau + 0.0
    if _GELSD is not None:
        # Un appel de `gelsd` par fenêtre, chacun avec un seul second membre, comme `np.linalg.lstsq(lhs, y_fenêtre, rcond)`.
        with np.errstate(call=_raise_lstsq, invalid="call", over="ignore", divide="ignore", under="ignore"):
            coef, _resids, rank, _sv = _GELSD(lhs, y[:, :, np.newaxis], rcond, signature="ddd->ddid")
        coef = coef[:, :, 0]
    else:
        coef, rank = np.empty((len(y), 2)), np.empty(len(y), dtype=np.int64)
        for i, row in enumerate(y):
            coef[i], _resids, rank[i], _sv = np.linalg.lstsq(lhs, row, rcond)
    if np.any(rank != 2):
        warnings.warn("Polyfit may be poorly conditioned", np.exceptions.RankWarning, stacklevel=3)
    return coef[:, 0] / scale[0]


def rolling_hurst(series: pd.Series, window: int = 100) -> pd.Series:
    """Remplace `spike.rolling_hurst` : même signature, mêmes valeurs au bit près (voir la docstring du module)."""
    if (not isinstance(series, pd.Series) or isinstance(window, bool) or not isinstance(window, (int, np.integer))
            or not _MIN_WINDOW <= window <= _MAX_WINDOW):
        return _reference(series, window)
    log_s = np.log(series.clip(lower=1e-8))
    if not (isinstance(log_s.dtype, np.dtype) and log_s.dtype.kind == "f" and log_s.dtype.itemsize <= 8):
        return _reference(series, window)
    window = int(window)
    # Ce que pandas passe à la fonction : des float64, ±inf devenus NaN ; une fenêtre qui contient un NaN donne NaN sans appel.
    values = log_s.to_numpy(dtype=np.float64)
    values = np.where(np.isinf(values), np.nan, values)
    out = np.full(len(values), np.nan)
    lags = [lag for lag in _LAGS if lag < window]
    n_windows = len(values) - window + 1
    if n_windows > 0 and len(lags) >= 2:
        bad = np.concatenate(([0], np.cumsum(~np.isfinite(values))))
        complete = (bad[window:] - bad[:-window]) == 0
        std_x = _window_std(values, window)
        tau = np.empty((n_windows, len(lags)))
        for j, lag in enumerate(lags):
            tau[:, j] = _window_std(values[lag:] - values[:-lag], window - lag)
        # Mêmes portes que `_hurst_of_window` : np.std(x) == 0, puis chaque tau fini et > 0.
        ok = complete & ~(std_x == 0) & np.all((tau > 0) & np.isfinite(tau), axis=1)
        if ok.any():
            # `np.log` ligne par ligne (une boucle de len(lags) éléments contigus par fenêtre, comme `np.log(tau)` d'origine) :
            # les lignes d'un tableau plus large ne peuvent pas être fusionnées en une seule boucle.
            padded = np.empty((int(ok.sum()), len(lags) + 1))
            padded[:, :-1] = tau[ok]
            out[np.flatnonzero(ok) + window - 1] = _polyfit_slopes(np.log(padded[:, :-1]), lags)
    return pd.Series(out, index=log_s.index, name=log_s.name)


def _reference_source_sha256() -> str | None:
    try:
        source = inspect.getsource(spike._hurst_of_window) + inspect.getsource(_reference)
    except (OSError, TypeError):
        return None
    return hashlib.sha256(source.replace("\r\n", "\n").encode()).hexdigest()


INSTALLED = _reference_source_sha256() == _REFERENCE_SOURCE_SHA256
if INSTALLED:
    spike.rolling_hurst = rolling_hurst
