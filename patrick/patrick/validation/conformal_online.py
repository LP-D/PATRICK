"""Conforme en ligne sur une suite de scores : adaptatif (PC19) et contrôleur PID (PC21).

`validation/conformal.direction_sets(method="aci")` contient déjà l'algorithme de Gibbs et Candès (2021) pour la direction. Ce module
l'écrit sur des scores quelconques et ajoute deux choses : le DÉLAI (le score d'un signal à l'horizon h n'est connu que h barres plus tard ;
`direction_sets` lit tous les scores précédents, donc h - 1 qui ne le sont pas encore) et le contrôleur PID.

Chaque fonction rend le seuil q_t, calculé avant de voir le score s_t ; la ligne est couverte quand s_t ≤ q_t."""
from __future__ import annotations

import math

import numpy as np

from patrick.validation.conformal import _conformal_quantile


def _known(t: int, horizon: int) -> int:
    """Nombre de scores dénoués au moment du signal t : lignes 0 .. t - h."""
    return max(t - max(int(horizon), 1) + 1, 0)


def split_thresholds(scores, alpha: float = 0.2, *, horizon: int = 1, window: int = 500, min_calibration: int = 30) -> np.ndarray:
    """Conforme ordinaire à fenêtre glissante : le niveau visé ne bouge pas."""
    return adaptive_thresholds(scores, alpha, gamma=0.0, horizon=horizon, window=window, min_calibration=min_calibration)


def adaptive_thresholds(scores, alpha: float = 0.2, *, gamma: float = 0.01, horizon: int = 1, window: int = 500,
                        min_calibration: int = 30) -> np.ndarray:
    """PC19 : alpha_{t+1} = alpha_t + gamma (alpha - err), l'erreur n'étant lue qu'une fois le signal dénoué."""
    s = np.asarray(scores, dtype=float)
    q, a = np.full(len(s), math.inf), float(alpha)
    for t in range(len(s)):
        known = _known(t, horizon)
        judged = known - 1
        if judged >= 0 and _known(judged, horizon) >= min_calibration:
            a += gamma * (alpha - float(s[judged] > q[judged]))
        if known >= min_calibration:
            q[t] = _conformal_quantile(s[max(0, known - window):known], a)
    return q


def pid_thresholds(scores, alpha: float = 0.2, *, rate: float = 0.05, integral: float = 0.1, saturation: float = 5.0, horizon: int = 1,
                   window: int = 500, min_calibration: int = 30) -> np.ndarray:
    """PC21 (Angelopoulos, Candès et Tibshirani 2023) : le seuil lui-même est piloté, sans quantile à recalculer.

    - P : q += rate · échelle · (err - alpha), l'échelle étant l'étendue des derniers scores connus ;
    - I : terme intégral tan(x), qui explose quand les erreurs s'accumulent et ramène la couverture ; `integral` = 0 le coupe ;
    - pas de terme D (« scorecaster ») : un modèle de plus à régler, hors sujet ici."""
    s = np.asarray(scores, dtype=float)
    out = np.full(len(s), math.inf)
    q, total, judged_n, scale = math.nan, 0.0, 0, 1.0
    for t in range(len(s)):
        known = _known(t, horizon)
        if known < min_calibration:
            continue
        past = s[max(0, known - window):known]
        if math.isnan(q):
            q = float(np.quantile(past, 1 - alpha))
        scale = float(past.max() - past.min()) or 1.0
        judged = known - 1
        if _known(judged, horizon) >= min_calibration:
            err = float(s[judged] > out[judged])
            q += rate * scale * (err - alpha)
            total += err - alpha
            judged_n += 1
        x = total * math.log(judged_n + 1) / (saturation * (judged_n + 1)) if judged_n else 0.0
        out[t] = q + integral * scale * math.tan(max(min(x, 1.5), -1.5))
    return out


def summary(scores, thresholds, *, block: int = 50) -> dict:
    """Couverture, écart entre blocs successifs (`worst_block` : la pire couverture sur `block` lignes) et nombre de lignes jugées."""
    s, q = np.asarray(scores, dtype=float), np.asarray(thresholds, dtype=float)
    ok = np.isfinite(s) & ~np.isposinf(q)
    c = (s[ok] <= q[ok]).astype(float)
    if len(c) == 0:
        return {"coverage": np.nan, "worst_block": np.nan, "n": 0}
    blocks = [c[i:i + block].mean() for i in range(0, len(c) - block + 1, block)] or [c.mean()]
    return {"coverage": float(c.mean()), "worst_block": float(min(blocks)), "n": len(c)}
