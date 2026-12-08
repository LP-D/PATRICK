"""Verdict du placebo de décalage (ADR 0008) : module léger, partagé par le moteur et la page d'un run."""
from __future__ import annotations

import math

PLACEBO_MIN_AUC = 0.58
PLACEBO_MIN_DROP = 0.08


def placebo_verdict(real: dict | None, lagged: dict | None) -> str | None:
    """`"same_day"` si un signal net du holdout (AUC >= `PLACEBO_MIN_AUC`) perd au moins `PLACEBO_MIN_DROP` d'AUC quand les variables sont
    retardées d'un jour : il repose sur l'information du jour même (souvent une fuite de date). `"stable"` sinon, `None` sans données."""
    a = (real or {}).get("AUC_ovr_4cls")
    b = (lagged or {}).get("AUC_ovr_4cls")
    if a is None or b is None or math.isnan(a) or math.isnan(b):
        return None
    return "same_day" if a >= PLACEBO_MIN_AUC and a - b >= PLACEBO_MIN_DROP else "stable"


# ---------------------------------------------------------------------------------- I38 : placebo par permutation des étiquettes
PERMUTATIONS = 500
PERMUTATION_MIN_ROWS = 30


def block_permutation(y_true, y_pred, p_up=None, horizon: int = 1, n_perm: int = PERMUTATIONS, seed: int = 0) -> dict:
    """I38 (200 idées, 2026-12-08) : distribution nulle de l'AUC et du F1 de direction d'un holdout quand le lien entre prédictions et
    réalité est rompu, en déplaçant les ÉTIQUETTES par blocs de `max(horizon, 5)` lignes (permutation des blocs) : la persistance des
    rendements (et le chevauchement des fenêtres à h jours) reste, seule la correspondance jour par jour disparaît. Une permutation ligne
    à ligne ferait une loi nulle trop étroite et des p-values trop belles. Complète le placebo de décalage (ADR 0008), qui ne teste que
    l'information du jour même.

    `{"AUC_dir" | "F1_dir": {"value", "null_mean", "null_q95", "p_value", "n_perm"}, "block", "n"}` ; p-value unilatérale
    `(1 + #{nul >= observé}) / (1 + n_perm)`. `{}` sous `PERMUTATION_MIN_ROWS` lignes."""
    import numpy as np
    from scipy.stats import rankdata

    yt = np.asarray(y_true, dtype=float).ravel()
    yp = np.asarray(y_pred, dtype=float).ravel()
    ok = np.isfinite(yt) & np.isfinite(yp)
    p = None if p_up is None else np.asarray(p_up, dtype=float).ravel()
    if p is not None and len(p) == len(yt):
        ok &= np.isfinite(p)
    else:
        p = None
    yt, yp = yt[ok], yp[ok]
    p = None if p is None else p[ok]
    T = len(yt)
    if T < PERMUTATION_MIN_ROWS:
        return {}
    up = (yt >= 2).astype(float)
    pred_up = (yp >= 2).astype(float)
    block = max(int(horizon), 5)
    n_blocks = int(np.ceil(T / block))
    rng = np.random.default_rng(seed)
    # chaque permutation : ordre aléatoire des blocs, étiquettes recollées puis tronquées à T (le dernier bloc peut être court)
    starts = np.arange(n_blocks) * block
    perms = np.empty((int(n_perm), T), dtype=np.int64)
    for i in range(int(n_perm)):
        order = rng.permutation(n_blocks)
        idx = np.concatenate([np.arange(s, min(s + block, T)) for s in starts[order]])
        perms[i] = idx[:T]
    U = up[perms]
    out: dict = {"block": block, "n": T}

    def summary(observed, null):
        null = null[np.isfinite(null)]
        if not len(null) or observed is None or not np.isfinite(observed):
            return None
        return {"value": round(float(observed), 4), "null_mean": round(float(null.mean()), 4),
                "null_q95": round(float(np.quantile(null, 0.95)), 4),
                "p_value": round(float((1 + (null >= observed - 1e-12).sum()) / (1 + len(null))), 4), "n_perm": len(null)}

    if p is not None and 0 < up.sum() < T:
        r = rankdata(p)
        n1 = U.sum(axis=1)
        with np.errstate(invalid="ignore", divide="ignore"):
            null_auc = ((r[None, :] * U).sum(axis=1) - n1 * (n1 + 1) / 2) / (n1 * (T - n1))
        null_auc[(n1 == 0) | (n1 == T)] = np.nan
        n1o = up.sum()
        observed = ((r * up).sum() - n1o * (n1o + 1) / 2) / (n1o * (T - n1o))
        out["AUC_dir"] = summary(observed, null_auc)

    def f1(y, q, axis=None):
        s = 0.0
        for cls in (1.0, 0.0):
            tp = ((q == cls) & (y == cls)).sum(axis=axis)
            denom = 2 * tp + ((q == cls) & (y != cls)).sum(axis=axis) + ((q != cls) & (y == cls)).sum(axis=axis)
            s = s + np.where(denom > 0, 2 * tp / np.where(denom > 0, denom, 1), 0.0)
        return s / 2

    out["F1_dir"] = summary(float(f1(up, pred_up)), f1(U, pred_up[None, :], axis=1))
    return {k: v for k, v in out.items() if v is not None}
