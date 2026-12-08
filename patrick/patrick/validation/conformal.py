"""Conformal prediction on the predicted direction (roadmap bloc 3).

Input: a time-ordered sequence of OUT-OF-SAMPLE P(up) (walk-forward test
folds, holdout, live -- `prediction.p_up`) and the realised direction.
Output: for each prediction, a prediction SET over {down, up} at
miscoverage alpha:
- {up} or {down}: the model's call is conformally supported;
- {down, up}: "no call" -- the model cannot tell the direction at that
  confidence level;
- {} : both directions rejected (possible with ACI when alpha_t > 1 -- read
  as no call too).

Nonconformity score of an observation: 1 - p(realised direction)
(p(up) = P(up), p(down) = 1 - P(up)). The threshold for prediction t is the
conformal quantile of the scores of the predictions BEFORE t only
(`window` most recent) -- they are genuinely out-of-sample for their own
models, so no data is reused.

Validity: split conformal guarantees marginal coverage >= 1 - alpha under
exchangeability, which a financial time series does not satisfy. Adaptive
Conformal Inference (Gibbs & Candes 2021, `method="aci"`) updates the level
online, alpha_{t+1} = alpha_t + gamma (alpha - err_t), and guarantees the
LONG-RUN coverage error goes to 0 for any sequence (|mean err - alpha| <=
(max(alpha_1, 1 - alpha_1) + gamma) / (gamma T)). Empirical coverage is
always reported next to the nominal one -- never assumed.
"""
from __future__ import annotations

import math

import numpy as np


def _scores(p_up: np.ndarray, y_up: np.ndarray) -> np.ndarray:
    return np.where(y_up == 1, 1.0 - p_up, p_up)


def _conformal_quantile(scores: np.ndarray, alpha: float) -> float:
    """ceil((n + 1)(1 - alpha)) / n empirical quantile; +inf when the level
    exceeds 1 (not enough calibration scores: the set is everything)."""
    n = len(scores)
    if n == 0 or alpha <= 0:
        return math.inf
    if alpha >= 1:
        return -math.inf
    k = math.ceil((n + 1) * (1 - alpha))
    if k > n:
        return math.inf
    return float(np.sort(scores)[k - 1])


def direction_sets(p_up, y_up, alpha: float = 0.2, method: str = "split", gamma: float = 0.01,
                   window: int | None = 500, min_calibration: int = 30) -> dict:
    """Sequential conformal sets. Predictions before `min_calibration` past
    scores exist get the full set (no call). Returns per-step arrays and a
    summary (empirical coverage, no-call rate, accuracy when a single
    direction is called)."""
    if method not in ("split", "aci"):
        raise ValueError(f"unknown method {method!r} (split | aci)")
    p = np.clip(np.asarray(p_up, dtype=float), 0.0, 1.0)
    y = np.asarray(y_up, dtype=int)
    n = len(p)
    contains_up = np.ones(n, dtype=bool)
    contains_down = np.ones(n, dtype=bool)
    alpha_t = np.full(n, float(alpha))
    scores = _scores(p, y)
    a = float(alpha)
    for t in range(n):
        past = scores[max(0, t - window):t] if window else scores[:t]
        alpha_t[t] = a
        if len(past) >= min_calibration:
            q = _conformal_quantile(past, a)
            contains_up[t] = (1.0 - p[t]) <= q
            contains_down[t] = p[t] <= q
        covered = contains_up[t] if y[t] == 1 else contains_down[t]
        if method == "aci" and len(past) >= min_calibration:
            a = a + gamma * (alpha - (0.0 if covered else 1.0))
    covered = np.where(y == 1, contains_up, contains_down)
    single = contains_up ^ contains_down
    call_up = contains_up & ~contains_down
    n_single = int(single.sum())
    return {
        "contains_up": contains_up, "contains_down": contains_down, "alpha_t": alpha_t,
        "coverage": float(covered.mean()) if n else math.nan,
        "nominal": 1.0 - alpha,
        "no_call_rate": float((~single).mean()) if n else math.nan,
        "n": n, "n_called": n_single,
        "called_accuracy": float((call_up[single] == (y[single] == 1)).mean()) if n_single else math.nan,
        "method": method,
    }


def class_sets(proba, y_class, alpha: float = 0.2, window: int | None = 500, min_calibration: int = 20) -> dict:
    """I18 (200 idées, 2026-12-08) : ensembles conformes Mondrian sur les 4 classes, un seuil PAR CLASSE.

    `proba` : (n, 4) probabilités hors échantillon dans l'ordre des classes 0..3 (`prediction.p_cls0`..`p_cls3`, migration 0066) ;
    `y_class` : classe réalisée. Score de non-conformité d'une observation : 1 - p(classe réalisée). Mondrian : la classe k entre dans
    l'ensemble de la prédiction t quand 1 - p_t(k) ne dépasse pas le quantile conforme des scores PASSÉS des seules observations de classe
    k (`window` dernières) -- la couverture vaut alors 1 - alpha classe par classe, y compris pour les classes fortes, rares, qu'un seuil
    commun sacrifierait. Une classe sans `min_calibration` observations passées entre toujours (pas d'appel). Même hypothèse
    d'échangeabilité que `direction_sets` : la couverture empirique est rapportée, jamais supposée."""
    p = np.clip(np.asarray(proba, dtype=float), 0.0, 1.0)
    y = np.asarray(y_class, dtype=int)
    n, k_classes = p.shape if p.ndim == 2 else (0, 4)
    member = np.ones((n, k_classes), dtype=bool)
    scores = 1.0 - p[np.arange(n), np.clip(y, 0, k_classes - 1)] if n else np.empty(0)
    for t in range(n):
        lo = max(0, t - window) if window else 0
        past_y, past_s = y[lo:t], scores[lo:t]
        for k in range(k_classes):
            s_k = past_s[past_y == k]
            if len(s_k) >= min_calibration:
                member[t, k] = (1.0 - p[t, k]) <= _conformal_quantile(s_k, alpha)
    covered = member[np.arange(n), np.clip(y, 0, k_classes - 1)] if n else np.empty(0, dtype=bool)
    size = member.sum(axis=1)
    by_class = {}
    for k in range(k_classes):
        m = y == k
        by_class[k] = {"n": int(m.sum()), "coverage": float(covered[m].mean()) if m.any() else math.nan}
    return {"member": member, "coverage": float(covered.mean()) if n else math.nan, "nominal": 1.0 - alpha,
            "mean_size": float(size.mean()) if n else math.nan, "singleton_rate": float((size == 1).mean()) if n else math.nan,
            "by_class": by_class, "n": int(n)}


def live_set(p_up: float | None, past_p_up, past_y_up, alpha: float = 0.2, window: int | None = 500,
             min_calibration: int = 30) -> str | None:
    """I48 (200 idées, 2026-12-08) : ensemble conforme de direction d'un signal du jour, calibré sur les P(hausse) hors échantillon
    PASSÉES du même modèle (plis de test, holdout, signaux réels déjà jugés ; les `window` plus récentes), même score que
    `direction_sets`. 'up' ou 'down' : la direction est soutenue ; 'both' : « pas d'avis » (le modèle ne sait pas trancher à ce niveau) ;
    'none' : les deux rejetées (lu aussi comme pas d'avis). None sans `min_calibration` passés ni P(hausse).

    Approximation documentée : les P(hausse) des plis et du holdout viennent de modèles ajustés sur moins d'historique que le modèle
    exporté, et une série financière n'est pas échangeable ; la couverture réelle est suivie, jamais supposée (`direction_sets`)."""
    if p_up is None or not np.isfinite(p_up):
        return None
    p_hist = np.clip(np.asarray(past_p_up, dtype=float), 0.0, 1.0)
    y_hist = np.asarray(past_y_up, dtype=int)
    if window:
        p_hist, y_hist = p_hist[-window:], y_hist[-window:]
    if len(p_hist) < min_calibration:
        return None
    q = _conformal_quantile(_scores(p_hist, y_hist), alpha)
    p = float(np.clip(p_up, 0.0, 1.0))
    up, down = (1.0 - p) <= q, p <= q
    return "both" if up and down else "up" if up else "down" if down else "none"
