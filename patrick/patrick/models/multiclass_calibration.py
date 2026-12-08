"""Calibrations des 4 classes en plus de l'isotone et de Platt un-contre-tous (I16, I17 des 200 idées, 2026-12-08).

`CalibratedClassifierCV` ajuste une carte par classe (un contre tous) puis renormalise : sur les ~7,5 % de l'historique réservés à la
calibration, une classe rare (« forte hausse » à long horizon) n'a que quelques lignes, et sa carte isotone est un escalier. Deux options :

- `temperature` (I17) : une seule température T divise les log-probabilités du modèle avant le softmax (Guo et al. 2017). Un paramètre
  pour les 4 classes : stable sur peu de lignes, l'ordre des classes de chaque ligne est conservé (la classe prédite ne change pas) ;
- `venn_abers` (I16, [S]) : prédicteur de Venn-Abers inductif (Vovk et Petej 2014) par classe, un contre tous, renormalisé. Garantie
  de validité des probabilités sous échangeabilité (qu'une série financière ne tient pas) ; chaque classe reçoit un intervalle
  [p0, p1], ramené à p1 / (1 - p0 + p1) (Vovk et al. 2015).

Les deux enveloppent un classifieur déjà ajusté (comme `FrozenEstimator`) et exposent `classes_`, `predict_proba`, `predict`.
"""
from __future__ import annotations

from typing import Any

import numpy as np

_EPS = 1e-12


class _Calibrated:
    """Classifieur déjà ajusté + carte de calibration : mêmes classes, probabilités calibrées."""

    def __init__(self, clf):
        self.clf = clf
        self.classes_ = np.asarray(clf.classes_)

    def _raw(self, X) -> np.ndarray:
        return np.clip(np.asarray(self.clf.predict_proba(X), dtype=float), _EPS, 1.0)

    def predict_proba(self, X) -> np.ndarray:  # pragma: no cover -- défini par les sous-classes
        raise NotImplementedError

    def predict(self, X) -> np.ndarray:
        return self.classes_[np.argmax(self.predict_proba(X), axis=1)]


class TemperatureCalibrated(_Calibrated):
    """Mise à l'échelle par la température (I17) : softmax(log p / T), T choisi par log-vraisemblance sur les lignes de calibration."""

    T_BOUNDS = (0.05, 20.0)

    def fit(self, X_cal, y_cal) -> TemperatureCalibrated:
        from scipy.optimize import minimize_scalar

        logp = np.log(self._raw(X_cal))
        index = {c: i for i, c in enumerate(self.classes_.tolist())}
        rows = np.array([index.get(c, -1) for c in np.asarray(y_cal).tolist()])
        keep = rows >= 0
        if keep.sum() < 2:
            self.temperature_ = 1.0
            return self
        logp, rows = logp[keep], rows[keep]

        def nll(t: float) -> float:
            z = logp / t
            z -= z.max(axis=1, keepdims=True)
            log_soft = z - np.log(np.exp(z).sum(axis=1, keepdims=True))
            return float(-log_soft[np.arange(len(rows)), rows].mean())

        result: Any = minimize_scalar(nll, bounds=self.T_BOUNDS, method="bounded")
        self.temperature_ = float(result.x)
        return self

    def predict_proba(self, X) -> np.ndarray:
        z = np.log(self._raw(X)) / self.temperature_
        z -= z.max(axis=1, keepdims=True)
        e = np.exp(z)
        return e / e.sum(axis=1, keepdims=True)


def _pav_value(ysum: list[float], weight: list[float], index: int) -> float:
    """Régression isotone croissante (pool adjacent violators) de groupes déjà triés (somme des étiquettes, effectif) ; renvoie la
    valeur ajustée du groupe `index`."""
    sums: list[float] = []
    weights: list[float] = []
    ends: list[int] = []
    for i, (s, w) in enumerate(zip(ysum, weight, strict=True)):
        while sums and sums[-1] / weights[-1] > s / w:
            s += sums.pop()
            w += weights.pop()
            ends.pop()
        sums.append(s)
        weights.append(w)
        ends.append(i)
    for s, w, e in zip(sums, weights, ends, strict=True):
        if index <= e:
            return s / w
    return sums[-1] / weights[-1]  # pragma: no cover -- index toujours dans la plage


def _ivap(scores_cal: np.ndarray, y_cal: np.ndarray, scores: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Venn-Abers inductif binaire : pour chaque score, (p0, p1) = régression isotone des étiquettes de calibration augmentées du point
    (score, 0) puis (score, 1), lue en ce point.

    La régression isotone ne dépend que de l'ORDRE des scores : (p0, p1) ne dépend que de la place du score parmi les scores de
    calibration distincts (égal à l'un d'eux, ou strictement entre deux). Un calcul par place occupée, pas par ligne : exact, et
    rapide sur les scores à paliers des forêts."""
    xs, inverse = np.unique(np.asarray(scores_cal, dtype=float), return_inverse=True)
    count = np.bincount(inverse, minlength=len(xs)).astype(float)
    ysum = np.bincount(inverse, weights=np.asarray(y_cal, dtype=float), minlength=len(xs))
    scores = np.asarray(scores, dtype=float)
    pos = np.searchsorted(xs, scores, side="left")
    exact = (pos < len(xs)) & (xs[np.minimum(pos, len(xs) - 1)] == scores)
    key = 2 * pos + (~exact).astype(int)                  # 2k : égal à xs[k] ; 2k + 1 : strictement entre xs[k-1] et xs[k]
    p0 = np.empty(len(scores))
    p1 = np.empty(len(scores))
    base_sum, base_count = ysum.tolist(), count.tolist()
    for k in np.unique(key).tolist():
        at = int(k) // 2
        rows = key == k
        for label, out in ((0.0, p0), (1.0, p1)):
            if k % 2 == 0:                                 # le score rejoint le groupe des scores égaux
                sums, weights = list(base_sum), list(base_count)
                sums[at] += label
                weights[at] += 1.0
            else:                                          # nouveau groupe inséré à la place `at`
                sums = [*base_sum[:at], label, *base_sum[at:]]
                weights = [*base_count[:at], 1.0, *base_count[at:]]
            out[rows] = _pav_value(sums, weights, at)
    return p0, p1


class VennAbersCalibrated(_Calibrated):
    """Venn-Abers inductif un contre tous (I16, [S]) ; chaque classe : p1 / (1 - p0 + p1), puis renormalisation."""

    MAX_CAL_ROWS = 400       # au-delà, les lignes de calibration les plus récentes (coût en places x lignes de calibration)

    def fit(self, X_cal, y_cal) -> VennAbersCalibrated:
        raw = self._raw(X_cal)
        y = np.asarray(y_cal)
        if len(y) > self.MAX_CAL_ROWS:
            raw, y = raw[-self.MAX_CAL_ROWS:], y[-self.MAX_CAL_ROWS:]
        self.cal_scores_ = raw
        self.cal_labels_ = y
        return self

    def predict_proba(self, X) -> np.ndarray:
        raw = self._raw(X)
        out = np.empty_like(raw)
        for k, c in enumerate(self.classes_.tolist()):
            y_bin = (self.cal_labels_ == c).astype(float)
            if y_bin.min() == y_bin.max():
                out[:, k] = raw[:, k]
                continue
            p0, p1 = _ivap(self.cal_scores_[:, k], y_bin, raw[:, k])
            out[:, k] = p1 / np.maximum(1.0 - p0 + p1, _EPS)
        out = np.clip(out, _EPS, None)
        return out / out.sum(axis=1, keepdims=True)
